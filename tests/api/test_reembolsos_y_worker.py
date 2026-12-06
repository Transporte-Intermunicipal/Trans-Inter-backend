import os
import subprocess
import sys
import threading
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.gateways.base import ResultadoSolicitudReembolso
from app.models import (
    Bus,
    Cancelacion,
    Compra,
    Conductor,
    DetalleReserva,
    DocumentoBus,
    Notificacion,
    Pago,
    ParametroSistema,
    Reembolso,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Usuario,
    Viaje,
)
from app.services import (
    cancelacion_service,
    conciliacion_service,
    pago_service,
    viaje_service,
)
from app.workers.jobs.reintentar_reembolsos import ejecutar_reintentar_reembolsos
from tests.factories import (
    crear_bus_apto,
    crear_compra_pagada,
    crear_conductor,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


class _PasarelaReembolsoMock:
    def __init__(self, resultados: list[str | Exception], al_llamar=None):
        self._resultados = list(resultados)
        self._al_llamar = al_llamar
        self.llamadas = 0

    def solicitar_reembolso(self, *, referencia_pago: str, valor: Decimal | int, motivo: str):
        self.llamadas += 1
        if self._al_llamar is not None:
            self._al_llamar()
        decision = self._resultados.pop(0) if self._resultados else "aprobado"
        if isinstance(decision, Exception):
            raise decision
        return ResultadoSolicitudReembolso(
            referencia_externa=f"MOCK-REM-{self.llamadas}-{uuid.uuid4().hex[:6]}",
            estado=decision,
            respuesta_pasarela={"estado": decision},
        )


def test_RB01_listar_reembolsos_permisos_y_filtros(client, db, crear_usuario):
    assert client.get("/api/v1/admin/reembolsos").status_code == 401
    assert client.get("/api/v1/admin/reembolsos", headers=_headers(crear_usuario(rol="pasajero"))).status_code == 403
    assert client.get("/api/v1/admin/reembolsos", headers=_headers(crear_usuario(rol="operador"))).status_code == 403

    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    compra, pago, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(50000))
    r1 = Reembolso(pago_id=pago.id, motivo="monto_inconsistente", valor=Decimal(20000), estado="pendiente")
    r2 = Reembolso(
        pago_id=pago.id, motivo="pago_tardio", valor=Decimal(10000),
        estado="en_revision", fecha_solicitud=datetime.now(UTC),
    )
    db.add_all([r1, r2])
    db.flush()

    res = client.get(
        "/api/v1/admin/reembolsos",
        headers=_headers(admin),
        params={"estado": "en_revision", "motivo": "pago_tardio", "pago_id": pago.id, "compra_id": compra.id},
    )
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["id"] == r2.id


def _crear_escenario_reembolso(engine, *, motivo: str = "monto_inconsistente", pago_estado: str = "aprobado", estado_reemb: str = "pendiente"):
    ahora = datetime.now(UTC)
    with Session(engine) as ses:
        dueno = crear_usuario_directo(ses, rol="pasajero")
        t1 = crear_terminal(ses)
        t2 = crear_terminal(ses)
        ruta = crear_ruta(ses, origen=t1, destino=t2, precio=Decimal(60000))
        bus, _ = crear_bus_apto(ses, terminal_actual=t1)
        cond = crear_conductor(ses)
        viaje, sillas = crear_viaje(ses, ruta=ruta, bus=bus, conductor=cond, creado_por=dueno, salida_programada=ahora + timedelta(days=2))
        compra, pago, tiq = crear_compra_pagada(ses, viaje=viaje, silla_viaje=sillas[0], usuario=dueno, precio=Decimal(60000))

        pago_objetivo = pago
        if motivo == "pago_duplicado":
            pago_objetivo = Pago(
                compra_id=compra.id,
                referencia_externa=f"DUPW-{uuid.uuid4().hex[:6]}",
                metodo="pse",
                valor=Decimal(60000),
                monto_pasarela=Decimal(60000),
                estado=pago_estado,
                numero_intento=2,
                creado_en=ahora,
                fecha_expiracion=ahora + timedelta(minutes=15),
                fecha_pago=ahora,
            )
            ses.add(pago_objetivo)
            ses.flush()

        reemb = Reembolso(
            pago_id=pago_objetivo.id,
            motivo=motivo,
            valor=Decimal(25000) if motivo != "pago_duplicado" else Decimal(60000),
            estado=estado_reemb,
            fecha_solicitud=ahora if estado_reemb != "pendiente" else None,
        )
        ses.add(reemb)
        ses.commit()
        return {
            "dueno": dueno.id,
            "viaje": viaje.id,
            "compra": compra.id,
            "pago_ok": pago.id,
            "pago_obj": pago_objetivo.id,
            "reemb": reemb.id,
            "tiq": tiq.id,
            "bus": bus.id,
            "cond": cond.id,
            "ruta": ruta.id,
            "t1": t1.id,
            "t2": t2.id,
        }


def _limpiar_escenario_reemb(engine, ids: dict):
    with Session(engine) as clean_db:
        clean_db.execute(delete(Notificacion).where(Notificacion.usuario_id == ids["dueno"]))
        pagos_ids = list({ids["pago_ok"], ids["pago_obj"]})
        clean_db.execute(delete(Reembolso).where(Reembolso.pago_id.in_(pagos_ids)))
        clean_db.execute(delete(Tiquete).where(Tiquete.id == ids["tiq"]))
        clean_db.execute(delete(Pago).where(Pago.id.in_(pagos_ids)))
        res_ids = list(clean_db.scalars(select(Reserva.id).where(Reserva.compra_id == ids["compra"])).all())
        if res_ids:
            clean_db.execute(delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(res_ids)))
            clean_db.execute(delete(Reserva).where(Reserva.id.in_(res_ids)))
        clean_db.execute(delete(Compra).where(Compra.id == ids["compra"]))
        clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == ids["viaje"]))
        clean_db.execute(delete(Viaje).where(Viaje.id == ids["viaje"]))
        clean_db.execute(delete(DocumentoBus).where(DocumentoBus.bus_id == ids["bus"]))
        clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus"]))
        clean_db.execute(delete(Bus).where(Bus.id == ids["bus"]))
        clean_db.execute(delete(Conductor).where(Conductor.id == ids["cond"]))
        clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
        clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
        clean_db.commit()


def test_RB02_worker_procesa_pendiente_solicitado_a_aprobado(engine, app_engine):
    ids = _crear_escenario_reembolso(engine)
    estado_intermedio: list[str] = []

    def verificar_solicitado():
        with Session(engine) as check_db:
            estado_intermedio.append(check_db.get(Reembolso, ids["reemb"]).estado)

    try:
        pasarela = _PasarelaReembolsoMock(["aprobado"], al_llamar=verificar_solicitado)
        resumen = ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=pasarela)
        assert resumen["aprobados"] == 1
        assert estado_intermedio == ["solicitado"]
        with Session(engine) as check_db:
            r = check_db.get(Reembolso, ids["reemb"])
            assert r.estado == "aprobado"
            assert r.referencia_externa is not None
            assert r.fecha_solicitud is not None and r.fecha_resolucion is not None
            assert check_db.scalar(select(Notificacion.tipo).where(Notificacion.usuario_id == ids["dueno"], Notificacion.tipo == "reembolso")) == "reembolso"
    finally:
        _limpiar_escenario_reemb(engine, ids)


def test_RB03_y_RB04_worker_reintenta_fallos_y_escala_en_par11(engine, app_engine):
    ids = _crear_escenario_reembolso(engine)
    try:
        pasarela = _PasarelaReembolsoMock(["fallido", RuntimeError("timeout"), "fallido"])
        r1 = ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=pasarela)
        assert r1["fallidos"] == 1
        r2 = ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=pasarela)
        assert r2["fallidos"] == 1
        r3 = ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=pasarela)
        assert r3["en_revision"] == 1

        with Session(engine) as check_db:
            r = check_db.get(Reembolso, ids["reemb"])
            assert r.intentos == 3
            assert r.estado == "en_revision"
    finally:
        _limpiar_escenario_reemb(engine, ids)


def test_RB05_cierre_automatico_e10_al_aprobar_pago_duplicado(engine, app_engine):
    ids = _crear_escenario_reembolso(engine, motivo="pago_duplicado", pago_estado="en_revision")
    try:
        pasarela = _PasarelaReembolsoMock(["aprobado"])
        resumen = ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=pasarela)
        assert resumen["aprobados"] == 1
        with Session(engine) as check_db:
            assert check_db.get(Reembolso, ids["reemb"]).estado == "aprobado"
            assert check_db.get(Pago, ids["pago_obj"]).estado == "rechazado"
    finally:
        _limpiar_escenario_reemb(engine, ids)


def test_RB06_y_RB07_resolver_manual_aprobar_con_e10_y_anular(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    compra, pago_ok, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(50000))
    ahora = datetime.now(UTC)

    pago_dup = Pago(
        compra_id=compra.id,
        referencia_externa=f"DUPM-{uuid.uuid4().hex[:6]}",
        metodo="pse",
        valor=Decimal(50000),
        monto_pasarela=Decimal(50000),
        estado="en_revision",
        numero_intento=2,
        creado_en=ahora,
        fecha_expiracion=ahora + timedelta(minutes=15),
        fecha_pago=ahora,
    )
    db.add(pago_dup)
    db.flush()

    r_aprobar = Reembolso(
        pago_id=pago_dup.id, motivo="pago_duplicado", valor=Decimal(50000),
        estado="en_revision", intentos=3, fecha_solicitud=ahora,
    )
    r_anular = Reembolso(
        pago_id=pago_ok.id, motivo="monto_inconsistente", valor=Decimal(20000),
        estado="en_revision", intentos=3, fecha_solicitud=ahora,
    )
    db.add_all([r_aprobar, r_anular])
    db.flush()

    res_ok = client.post(
        f"/api/v1/admin/reembolsos/{r_aprobar.id}/resolver",
        headers=_headers(admin),
        json={"accion": "aprobar", "referencia_externa": "MAN-001", "observacion": "Aprobado en portal PSE"},
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["estado"] == "aprobado"
    db.refresh(pago_dup)
    assert pago_dup.estado == "rechazado"

    res_anu = client.post(
        f"/api/v1/admin/reembolsos/{r_anular.id}/resolver",
        headers=_headers(admin),
        json={"accion": "anular", "observacion": "Solicitud duplicada anulada"},
    )
    assert res_anu.status_code == 200
    assert res_anu.json()["estado"] == "anulado"


def test_RB08_resolver_manual_estado_distinto_en_revision_409(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    _, pago, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(50000))
    ahora = datetime.now(UTC)

    for est, fs, fr in [
        ("pendiente", None, None),
        ("solicitado", ahora, None),
        ("aprobado", ahora, ahora),
        ("anulado", ahora, ahora),
    ]:
        reemb = Reembolso(pago_id=pago.id, motivo="monto_inconsistente", valor=Decimal(1000), estado=est, fecha_solicitud=fs, fecha_resolucion=fr)
        db.add(reemb)
        db.flush()
        r = client.post(
            f"/api/v1/admin/reembolsos/{reemb.id}/resolver",
            headers=_headers(admin),
            json={"accion": "aprobar", "observacion": "Intento fuera de revisión"},
        )
        assert r.status_code == 409
        assert r.json()["codigo"] == "REEMBOLSO_NO_EN_REVISION"


def test_RB09_tras_anular_reembolso_monto_no_cuenta_contra_tope(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    _, pago, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(50000))
    ahora = datetime.now(UTC)

    r1 = Reembolso(pago_id=pago.id, motivo="monto_inconsistente", valor=Decimal(40000), estado="en_revision", fecha_solicitud=ahora)
    db.add(r1)
    db.flush()

    assert client.post(
        f"/api/v1/admin/reembolsos/{r1.id}/resolver",
        headers=_headers(admin),
        json={"accion": "anular", "observacion": "Anulado para liberar cupo"},
    ).status_code == 200

    r2 = Reembolso(pago_id=pago.id, motivo="monto_inconsistente", valor=Decimal(50000), estado="pendiente")
    db.add(r2)
    db.flush()
    assert int(r2.valor) == 50000


def test_RB10_ti014_traducido_a_409_reembolso_supera_cobrado(app_engine, db):
    viaje, sillas = crear_viaje(db)
    _, pago, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(40000))
    ahora = datetime.now(UTC)
    r1 = Reembolso(pago_id=pago.id, motivo="monto_inconsistente", valor=Decimal(30000), estado="aprobado", fecha_solicitud=ahora, fecha_resolucion=ahora)
    db.add(r1)
    db.flush()

    from app.db.transacciones import ejecutar_en_contexto

    def intentar():
        db.add(Reembolso(pago_id=pago.id, motivo="monto_inconsistente", valor=Decimal(20000), estado="pendiente"))
        db.flush()

    with pytest.raises(ErrorNegocio) as exc:
        ejecutar_en_contexto(db, None, lambda _s: intentar())
    assert exc.value.status == 409
    assert exc.value.codigo == "REEMBOLSO_SUPERA_COBRADO"


def test_RB11_cambio_par11_en_parametro_sistema_aplica_al_worker(engine, app_engine):
    ids = _crear_escenario_reembolso(engine)
    with Session(engine) as ses:
        p = ses.get(ParametroSistema, "reembolso_reintentos_max")
        existia = p is not None
        prev = p.valor if p is not None else "3"
        if p is not None:
            p.valor = "1"
        else:
            ses.add(
                ParametroSistema(
                    clave="reembolso_reintentos_max",
                    valor="1",
                    tipo_dato="entero",
                    descripcion="PAR-11 test",
                )
            )
        ses.commit()
    try:
        pasarela = _PasarelaReembolsoMock(["fallido"])
        resumen = ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=pasarela)
        assert resumen["en_revision"] == 1
        with Session(engine) as check_db:
            assert check_db.get(Reembolso, ids["reemb"]).estado == "en_revision"
    finally:
        with Session(engine) as ses:
            p = ses.get(ParametroSistema, "reembolso_reintentos_max")
            if p is not None:
                if existia:
                    p.valor = prev
                else:
                    ses.delete(p)
            ses.commit()
        _limpiar_escenario_reemb(engine, ids)


def test_RB12_cli_runner_once_reintentar_reembolsos_codigo_cero(engine):
    backend_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["DATABASE_URL"] = str(engine.url.render_as_string(hide_password=False))
    proc = subprocess.run(
        [sys.executable, "-m", "app.workers.runner", "--once", "reintentar_reembolsos"],
        cwd=str(backend_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_RB13_conciliacion_c6_y_c8_limpias_tras_worker_y_resolucion(engine, app_engine):
    ids = _crear_escenario_reembolso(engine, motivo="pago_duplicado", pago_estado="en_revision")
    try:
        with Session(engine) as ses:
            ses.execute(update(Reembolso).where(Reembolso.id == ids["reemb"]).values(creado_en=datetime.now(UTC) - timedelta(hours=2)))
            ses.commit()

        ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=_PasarelaReembolsoMock(["aprobado"]))
        with Session(engine) as check_db:
            conc = conciliacion_service.ejecutar_conciliacion(check_db)
            por_codigo = {c.codigo: c.cantidad for c in conc.consultas}
            assert por_codigo["C6"] == 0
            assert por_codigo["C8"] == 0
    finally:
        _limpiar_escenario_reemb(engine, ids)


@pytest.mark.concurrencia
def test_RB14_concurrencia_lote_paralelo_e2_e5_e6_sin_hallazgos_conciliacion(engine, app_engine):
    ahora = datetime.now(UTC)
    with Session(engine) as ses:
        admin = crear_usuario_directo(ses, rol="administrador")
        u_e5 = crear_usuario_directo(ses, rol="pasajero")
        u_e6 = crear_usuario_directo(ses, rol="pasajero")
        u_e2 = crear_usuario_directo(ses, rol="pasajero")
        t1 = crear_terminal(ses)
        t2 = crear_terminal(ses)
        ruta = crear_ruta(ses, origen=t1, destino=t2, precio=Decimal(50000))
        bus1, _ = crear_bus_apto(ses, terminal_actual=t1)
        bus2, _ = crear_bus_apto(ses, terminal_actual=t1)
        cond1 = crear_conductor(ses)
        cond2 = crear_conductor(ses)
        v_e5, s_e5 = crear_viaje(ses, ruta=ruta, bus=bus1, conductor=cond1, creado_por=admin, salida_programada=ahora + timedelta(days=2))
        v_e6, s_e6 = crear_viaje(ses, ruta=ruta, bus=bus2, conductor=cond2, creado_por=admin, salida_programada=ahora + timedelta(days=2))

        _c_e5, _p_e5, t_e5 = crear_compra_pagada(ses, viaje=v_e5, silla_viaje=s_e5[0], usuario=u_e5, precio=Decimal(50000))
        _c_e6, _p_e6, t_e6 = crear_compra_pagada(ses, viaje=v_e6, silla_viaje=s_e6[0], usuario=u_e6, precio=Decimal(50000))

        c_e2 = Compra(usuario_id=u_e2.id, viaje_id=v_e5.id, total=Decimal(50000), estado="pendiente")
        ses.add(c_e2)
        ses.flush()
        r_e2 = Reserva(compra_id=c_e2.id, fecha_expiracion=ahora + timedelta(minutes=10), estado="activa")
        ses.add(r_e2)
        ses.flush()
        s_e5[1].estado = "reservada"
        ses.add(
            DetalleReserva(
                reserva_id=r_e2.id, silla_viaje_id=s_e5[1].id, pasajero_nombre="E2",
                pasajero_tipo_documento="CC", pasajero_numero_documento=uuid.uuid4().hex[:8],
                precio=Decimal(50000), activo=True,
            )
        )
        ref_e2 = f"C08E2-{uuid.uuid4().hex[:6]}"
        p_e2 = Pago(
            compra_id=c_e2.id, referencia_externa=ref_e2, metodo="pse",
            valor=Decimal(50000), estado="pendiente", numero_intento=1,
            creado_en=ahora, fecha_expiracion=ahora + timedelta(minutes=15),
        )
        ses.add(p_e2)
        ses.commit()
        ids = {
            "admin": admin.id, "u_e5": u_e5.id, "u_e6": u_e6.id, "u_e2": u_e2.id,
            "v_e5": v_e5.id, "v_e6": v_e6.id, "t_e5": t_e5.id, "t_e6": t_e6.id,
            "ref_e2": ref_e2, "bus1": bus1.id, "bus2": bus2.id, "cond1": cond1.id, "cond2": cond2.id,
            "ruta": ruta.id, "t1": t1.id, "t2": t2.id,
        }

    barrera = threading.Barrier(3)
    errores: list[Exception] = []

    def fn_e5():
        try:
            barrera.wait()
            cancelacion_service.cancelar_tiquete(None, ids["t_e5"], usuario_id=ids["u_e5"], session_factory=lambda: Session(app_engine))
        except Exception as e:  # noqa: BLE001
            errores.append(e)

    def fn_e6():
        try:
            barrera.wait()
            viaje_service.cancelar_viaje(None, ids["v_e6"], "Lote C08", actor_id=ids["admin"], session_factory=lambda: Session(app_engine))
        except Exception as e:  # noqa: BLE001
            errores.append(e)

    def fn_e2():
        try:
            barrera.wait()
            pago_service.procesar_confirmacion_pasarela(
                None,
                referencia_externa=ids["ref_e2"],
                estado_reportado="aprobado",
                monto_pasarela=Decimal(50000),
                payload_crudo={"status": "APPROVED"},
                session_factory=lambda: Session(app_engine),
            )
        except Exception as e:  # noqa: BLE001
            errores.append(e)

    try:
        hilos = [threading.Thread(target=f) for f in (fn_e5, fn_e6, fn_e2)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
        assert errores == []
        with Session(engine) as check_db:
            conc = conciliacion_service.ejecutar_conciliacion(check_db)
            por_codigo = {c.codigo: c.cantidad for c in conc.consultas}
            assert por_codigo["C3"] == 0
            assert por_codigo["C7"] == 0
            assert por_codigo["C8"] == 0
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Notificacion).where(Notificacion.usuario_id.in_([ids["u_e5"], ids["u_e6"], ids["u_e2"]])))
            for vid in (ids["v_e5"], ids["v_e6"]):
                c_ids = list(clean_db.scalars(select(Compra.id).where(Compra.viaje_id == vid)).all())
                if c_ids:
                    p_ids = list(clean_db.scalars(select(Pago.id).where(Pago.compra_id.in_(c_ids))).all())
                    if p_ids:
                        clean_db.execute(delete(Reembolso).where(Reembolso.pago_id.in_(p_ids)))
                    t_ids = list(clean_db.scalars(select(Tiquete.id).where(Tiquete.viaje_id == vid)).all())
                    if t_ids:
                        clean_db.execute(delete(Cancelacion).where(Cancelacion.tiquete_id.in_(t_ids)))
                        clean_db.execute(delete(Tiquete).where(Tiquete.id.in_(t_ids)))
                    clean_db.execute(delete(Pago).where(Pago.compra_id.in_(c_ids)))
                    r_ids = list(clean_db.scalars(select(Reserva.id).where(Reserva.compra_id.in_(c_ids))).all())
                    if r_ids:
                        clean_db.execute(delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(r_ids)))
                        clean_db.execute(delete(Reserva).where(Reserva.id.in_(r_ids)))
                    clean_db.execute(delete(Compra).where(Compra.id.in_(c_ids)))
                clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == vid))
                clean_db.execute(delete(Viaje).where(Viaje.id == vid))
            for bid in (ids["bus1"], ids["bus2"]):
                clean_db.execute(delete(DocumentoBus).where(DocumentoBus.bus_id == bid))
                clean_db.execute(delete(Silla).where(Silla.bus_id == bid))
                clean_db.execute(delete(Bus).where(Bus.id == bid))
            clean_db.execute(delete(Conductor).where(Conductor.id.in_([ids["cond1"], ids["cond2"]])))
            clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
            try:
                with clean_db.begin_nested():
                    clean_db.execute(delete(Usuario).where(Usuario.id == ids["admin"]))
            except IntegrityError:
                clean_db.execute(update(Usuario).where(Usuario.id == ids["admin"]).values(estado="inactivo"))
            clean_db.commit()
