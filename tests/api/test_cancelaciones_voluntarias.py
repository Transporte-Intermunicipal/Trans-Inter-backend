import threading
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import (
    Bus,
    Cancelacion,
    Compra,
    Conductor,
    DetalleReserva,
    DocumentoBus,
    Notificacion,
    Pago,
    PoliticaReembolso,
    Reembolso,
    ReprogramacionViaje,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Viaje,
)
from app.services import cancelacion_service
from app.utils.fechas import fijar_reloj
from tests.factories import (
    crear_bus_apto,
    crear_compra_pagada,
    crear_conductor,
    crear_politica_reembolso,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


def test_CA01_preview_y_cancelar_otro_pasajero_404(client, db, crear_usuario):
    dueno = crear_usuario()
    otro = crear_usuario()
    viaje, sillas = crear_viaje(db)
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    assert client.get(f"/api/v1/tiquetes/{tiq.id}/cancelacion/preview", headers=_headers(otro)).status_code == 404
    assert client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(otro)).status_code == 404


def test_CA02_preview_limites_exactos_politica(client, db, crear_usuario, politica_semilla):
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        dueno = crear_usuario()
        ruta = crear_ruta(db, precio=Decimal(100000))
        casos = [
            (1440, "estandar", 90.0, 90000, False),
            (1439, "estandar", 50.0, 50000, False),
            (120, "estandar", 50.0, 50000, False),
            (119, "estandar", 0.0, 0, True),
        ]
        for idx, (mins, regla, pct, val, adv) in enumerate(casos, start=1):
            viaje, sillas = crear_viaje(
                db,
                ruta=ruta,
                salida_programada=ahora + timedelta(minutes=mins),
            )
            _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno, precio=Decimal(100000))
            res = client.get(f"/api/v1/tiquetes/{tiq.id}/cancelacion/preview", headers=_headers(dueno))
            assert res.status_code == 200
            body = res.json()
            assert body["regla_aplicada"] == regla
            assert body["porcentaje_reembolso"] == pct
            assert body["valor_reembolso"] == val
            assert body["advertencia_sin_reembolso"] is adv
    finally:
        fijar_reloj(None)


def test_CA03_cancelar_con_mas_de_24h_crea_cancelacion_reembolso_y_libera_silla(client, db, crear_usuario, politica_semilla):
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        dueno = crear_usuario()
        ruta = crear_ruta(db, precio=Decimal(50000))
        viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=30))
        _compra, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno, precio=Decimal(50000))

        res = client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno))
        assert res.status_code == 200
        body = res.json()
        assert body["tiquete_estado"] == "cancelado"
        assert body["compra_estado"] == "cancelada"
        assert body["regla_aplicada"] == "estandar"
        assert body["porcentaje_reembolso"] == 90.0
        assert body["valor_reembolso"] == 45000
        assert body["reembolso_id"] is not None

        db.refresh(sillas[0])
        assert sillas[0].estado == "disponible"
        reemb = db.get(Reembolso, body["reembolso_id"])
        assert reemb is not None and reemb.estado == "pendiente" and reemb.motivo == "cancelacion_usuario"
        canc = db.get(Cancelacion, body["cancelacion_id"])
        assert canc is not None and canc.origen == "usuario"
        assert db.scalar(select(Notificacion.tipo).where(Notificacion.usuario_id == dueno.id, Notificacion.tipo == "cancelacion")) == "cancelacion"
    finally:
        fijar_reloj(None)


def test_CA04_cancelar_con_cero_por_ciento_no_crea_reembolso(client, db, crear_usuario, politica_semilla):
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        dueno = crear_usuario()
        viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(minutes=60))
        _, pago, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

        res = client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno), json={"confirmado": True})
        assert res.status_code == 200
        body = res.json()
        assert body["valor_reembolso"] == 0
        assert body["reembolso_id"] is None
        assert db.scalar(select(Reembolso.id).where(Reembolso.pago_id == pago.id)) is None
        db.refresh(sillas[0])
        assert sillas[0].estado == "disponible"
    finally:
        fijar_reloj(None)


def test_CA05_y_CA06_cancelacion_parcial_total_y_compra_total_congelado(client, db, crear_usuario, politica_semilla):
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        dueno = crear_usuario()
        viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(days=2))
        compra = Compra(usuario_id=dueno.id, viaje_id=viaje.id, total=Decimal(100000), estado="pagada", pagada_en=ahora)
        db.add(compra)
        db.flush()
        reserva = Reserva(compra_id=compra.id, fecha_expiracion=ahora + timedelta(minutes=10), estado="confirmada", cerrada_en=ahora)
        db.add(reserva)
        db.flush()
        pago = Pago(
            compra_id=compra.id,
            referencia_externa=f"P-{uuid.uuid4().hex[:8]}",
            metodo="pse",
            valor=Decimal(100000),
            monto_pasarela=Decimal(100000),
            estado="aprobado",
            numero_intento=1,
            creado_en=ahora,
            fecha_expiracion=ahora + timedelta(minutes=10),
            fecha_pago=ahora,
        )
        db.add(pago)
        sillas[0].estado = "reservada"
        sillas[1].estado = "reservada"
        db.flush()
        sillas[0].estado = "ocupada"
        sillas[1].estado = "ocupada"
        t1 = Tiquete(
            compra_id=compra.id, viaje_id=viaje.id, silla_viaje_id=sillas[0].id,
            codigo=f"T1-{uuid.uuid4().hex[:6]}", pasajero_nombre="Pas 1",
            pasajero_tipo_documento="CC", pasajero_numero_documento="111", precio=Decimal(50000), estado="emitido",
        )
        t2 = Tiquete(
            compra_id=compra.id, viaje_id=viaje.id, silla_viaje_id=sillas[1].id,
            codigo=f"T2-{uuid.uuid4().hex[:6]}", pasajero_nombre="Pas 2",
            pasajero_tipo_documento="CC", pasajero_numero_documento="222", precio=Decimal(50000), estado="emitido",
        )
        db.add_all([t1, t2])
        db.flush()

        r1 = client.post(f"/api/v1/tiquetes/{t1.id}/cancelar", headers=_headers(dueno))
        assert r1.status_code == 200
        assert r1.json()["compra_estado"] == "parcialmente_cancelada"
        db.refresh(compra)
        assert int(compra.total) == 100000

        r2 = client.post(f"/api/v1/tiquetes/{t2.id}/cancelar", headers=_headers(dueno))
        assert r2.status_code == 200
        assert r2.json()["compra_estado"] == "cancelada"
        db.refresh(compra)
        assert int(compra.total) == 100000
    finally:
        fijar_reloj(None)


def test_CA07_cancelar_ya_cancelado_409(client, db, crear_usuario, politica_semilla):
    dueno = crear_usuario()
    viaje, sillas = crear_viaje(db, salida_programada=datetime.now(UTC) + timedelta(days=2))
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    assert client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno)).status_code == 200
    res_dup = client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno))
    assert res_dup.status_code == 409
    assert res_dup.json()["codigo"] == "TIQUETE_NO_CANCELABLE"


def test_CA08_y_CA09_cancelar_abordado_no_presentado_o_despues_salida_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        dueno = crear_usuario()
        v1, s1 = crear_viaje(db, salida_programada=ahora + timedelta(minutes=30))
        _, _, t_ab = crear_compra_pagada(db, viaje=v1, silla_viaje=s1[0], usuario=dueno)
        t_ab.estado = "abordado"
        t_ab.abordado_en = ahora
        t_ab.abordado_por_id = dueno.id

        v2, s2 = crear_viaje(db, salida_programada=ahora)
        _, _, t_tarde = crear_compra_pagada(db, viaje=v2, silla_viaje=s2[0], usuario=dueno)
        db.flush()

        for tiq in (t_ab, t_tarde):
            r = client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno))
            assert r.status_code == 409
            assert r.json()["codigo"] == "TIQUETE_NO_CANCELABLE"
    finally:
        fijar_reloj(None)


def test_CA10_y_CA11_reprogramacion_cien_por_ciento_segun_orden_emision(client, db, crear_usuario, politica_semilla):
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        dueno = crear_usuario()
        admin = crear_usuario(rol="administrador")
        ruta = crear_ruta(db, precio=Decimal(80000))
        salida_orig = ahora + timedelta(minutes=60)
        viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=salida_orig)

        # Ticket emitido ANTES de reprogramación mayor -> aplica 100% reprogramacion
        _, _, t_antes = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno, precio=Decimal(80000))
        t_antes.creado_en = ahora - timedelta(minutes=20)

        # Reprogramación >= PAR-18 (30 min) en ahora - 10 min
        salida_nueva = salida_orig + timedelta(minutes=45)
        viaje.salida_programada = salida_nueva
        viaje.llegada_estimada = salida_nueva + timedelta(minutes=180)
        viaje.bloqueo_hasta = salida_nueva + timedelta(minutes=210)
        db.add(
            ReprogramacionViaje(
                viaje_id=viaje.id,
                salida_anterior=salida_orig,
                salida_nueva=salida_nueva,
                motivo="Ajuste de itinerario",
                usuario_id=admin.id,
                creado_en=ahora - timedelta(minutes=10),
            )
        )

        # Ticket emitido DESPUÉS de la reprogramación -> aplica política estándar (< 2h = 0%)
        _, _, t_despues = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1], usuario=dueno, precio=Decimal(80000))
        t_despues.creado_en = ahora - timedelta(minutes=5)
        db.flush()

        p_antes = client.get(f"/api/v1/tiquetes/{t_antes.id}/cancelacion/preview", headers=_headers(dueno))
        assert p_antes.status_code == 200
        assert p_antes.json()["regla_aplicada"] == "reprogramacion"
        assert p_antes.json()["porcentaje_reembolso"] == 100.0
        assert p_antes.json()["valor_reembolso"] == 80000

        c_antes = client.post(f"/api/v1/tiquetes/{t_antes.id}/cancelar", headers=_headers(dueno))
        assert c_antes.status_code == 200
        assert c_antes.json()["regla_aplicada"] == "reprogramacion"

        p_despues = client.get(f"/api/v1/tiquetes/{t_despues.id}/cancelacion/preview", headers=_headers(dueno))
        assert p_despues.status_code == 200
        assert p_despues.json()["regla_aplicada"] == "estandar"
        assert p_despues.json()["valor_reembolso"] == 0
    finally:
        fijar_reloj(None)


def test_CA12_tras_cancelar_silla_vuelve_disponible_y_puede_reservarse(client, db, crear_usuario, politica_semilla):
    dueno = crear_usuario()
    otro = crear_usuario()
    viaje, sillas = crear_viaje(db, salida_programada=datetime.now(UTC) + timedelta(days=2))
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    assert client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno)).status_code == 200

    res_nueva = client.post(
        "/api/v1/reservas",
        headers=_headers(otro),
        json={
            "viaje_id": viaje.id,
            "pasajeros": [
                {
                    "silla_viaje_id": sillas[0].id,
                    "pasajero_nombre": "Nuevo Pasajero",
                    "pasajero_tipo_documento": "CC",
                    "pasajero_numero_documento": "77665544",
                }
            ],
        },
    )
    assert res_nueva.status_code == 201


def test_CA13_cambio_politica_no_altera_cancelacion_ya_guardada(client, db, crear_usuario, politica_semilla):
    dueno = crear_usuario()
    ruta = crear_ruta(db, precio=Decimal(50000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=2))
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno, precio=Decimal(50000))

    res = client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno))
    assert res.status_code == 200
    canc_id = res.json()["cancelacion_id"]

    db.execute(
        update(PoliticaReembolso)
        .where(PoliticaReembolso.vigente_hasta.is_(None))
        .values(vigente_hasta=datetime.now(UTC))
    )
    crear_politica_reembolso(db, [(0, 0)], vigente_desde=datetime.now(UTC) + timedelta(microseconds=1))
    canc = db.get(Cancelacion, canc_id)
    assert canc is not None and int(canc.valor_reembolso) == 45000


def test_CA14_set_constraints_all_immediate_tras_e5(client, db, crear_usuario, politica_semilla):
    dueno = crear_usuario()
    viaje, sillas = crear_viaje(db, salida_programada=datetime.now(UTC) + timedelta(days=2))
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    res = client.post(f"/api/v1/tiquetes/{tiq.id}/cancelar", headers=_headers(dueno))
    assert res.status_code == 200
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def _crear_escenario_compra_dos_tiquetes(engine):
    ahora = datetime.now(UTC)
    with Session(engine) as ses:
        dueno = crear_usuario_directo(ses, rol="pasajero")
        t1 = crear_terminal(ses)
        t2 = crear_terminal(ses)
        ruta = crear_ruta(ses, origen=t1, destino=t2, precio=Decimal(50000))
        bus, _ = crear_bus_apto(ses, terminal_actual=t1)
        cond = crear_conductor(ses)
        viaje, sillas = crear_viaje(
            ses,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            creado_por=dueno,
            salida_programada=ahora + timedelta(days=2),
        )
        compra = Compra(usuario_id=dueno.id, viaje_id=viaje.id, total=Decimal(100000), estado="pagada", pagada_en=ahora)
        ses.add(compra)
        ses.flush()
        reserva = Reserva(compra_id=compra.id, fecha_expiracion=ahora + timedelta(minutes=10), estado="confirmada", cerrada_en=ahora)
        ses.add(reserva)
        ses.flush()
        ses.add_all(
            [
                DetalleReserva(
                    reserva_id=reserva.id,
                    silla_viaje_id=sillas[0].id,
                    pasajero_nombre="P1",
                    pasajero_tipo_documento="CC",
                    pasajero_numero_documento=uuid.uuid4().hex[:8],
                    precio=Decimal(50000),
                    activo=False,
                ),
                DetalleReserva(
                    reserva_id=reserva.id,
                    silla_viaje_id=sillas[1].id,
                    pasajero_nombre="P2",
                    pasajero_tipo_documento="CC",
                    pasajero_numero_documento=uuid.uuid4().hex[:8],
                    precio=Decimal(50000),
                    activo=False,
                ),
            ]
        )
        pago = Pago(
            compra_id=compra.id,
            referencia_externa=f"C04-{uuid.uuid4().hex[:8]}",
            metodo="pse",
            valor=Decimal(100000),
            monto_pasarela=Decimal(100000),
            estado="aprobado",
            numero_intento=1,
            creado_en=ahora,
            fecha_expiracion=ahora + timedelta(minutes=10),
            fecha_pago=ahora,
        )
        ses.add(pago)
        sillas[0].estado = "reservada"
        sillas[1].estado = "reservada"
        ses.flush()
        sillas[0].estado = "ocupada"
        sillas[1].estado = "ocupada"
        tiq1 = Tiquete(
            compra_id=compra.id, viaje_id=viaje.id, silla_viaje_id=sillas[0].id,
            codigo=f"C04A-{uuid.uuid4().hex[:6]}", pasajero_nombre="P1",
            pasajero_tipo_documento="CC", pasajero_numero_documento=uuid.uuid4().hex[:8],
            precio=Decimal(50000), estado="emitido",
        )
        tiq2 = Tiquete(
            compra_id=compra.id, viaje_id=viaje.id, silla_viaje_id=sillas[1].id,
            codigo=f"C04B-{uuid.uuid4().hex[:6]}", pasajero_nombre="P2",
            pasajero_tipo_documento="CC", pasajero_numero_documento=uuid.uuid4().hex[:8],
            precio=Decimal(50000), estado="emitido",
        )
        ses.add_all([tiq1, tiq2])
        ses.commit()
        return {
            "dueno": dueno.id,
            "tiq1": tiq1.id,
            "tiq2": tiq2.id,
            "pago": pago.id,
            "compra": compra.id,
            "reserva": reserva.id,
            "viaje": viaje.id,
            "bus": bus.id,
            "cond": cond.id,
            "ruta": ruta.id,
            "t1": t1.id,
            "t2": t2.id,
        }


def _limpiar_escenario(engine, ids: dict):
    with Session(engine) as clean_db:
        clean_db.execute(delete(Notificacion).where(Notificacion.usuario_id == ids["dueno"]))
        clean_db.execute(delete(Reembolso).where(Reembolso.pago_id == ids["pago"]))
        clean_db.execute(delete(Cancelacion).where(Cancelacion.tiquete_id.in_([ids["tiq1"], ids["tiq2"]])))
        clean_db.execute(delete(Tiquete).where(Tiquete.id.in_([ids["tiq1"], ids["tiq2"]])))
        clean_db.execute(delete(Pago).where(Pago.id == ids["pago"]))
        clean_db.execute(delete(DetalleReserva).where(DetalleReserva.reserva_id == ids["reserva"]))
        clean_db.execute(delete(Reserva).where(Reserva.id == ids["reserva"]))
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


@pytest.mark.concurrencia
def test_CA15_concurrencia_dos_tiquetes_misma_compra(engine, app_engine):
    ids = _crear_escenario_compra_dos_tiquetes(engine)
    barrera = threading.Barrier(2)
    resultados: list[str] = []
    lock = threading.Lock()

    def cancelar(tiq_id: int):
        barrera.wait()
        out = cancelacion_service.cancelar_tiquete(
            None,
            tiq_id,
            usuario_id=ids["dueno"],
            session_factory=lambda: Session(app_engine),
        )
        with lock:
            resultados.append(out.compra_estado)

    try:
        h1 = threading.Thread(target=cancelar, args=(ids["tiq1"],))
        h2 = threading.Thread(target=cancelar, args=(ids["tiq2"],))
        h1.start()
        h2.start()
        h1.join()
        h2.join()
        assert len(resultados) == 2
        with Session(engine) as check_db:
            assert check_db.get(Compra, ids["compra"]).estado == "cancelada"
    finally:
        _limpiar_escenario(engine, ids)


@pytest.mark.concurrencia
def test_CA16_concurrencia_dos_cancelaciones_mismo_tiquete(engine, app_engine):
    ids = _crear_escenario_compra_dos_tiquetes(engine)
    barrera = threading.Barrier(2)
    resultados: list[str] = []
    lock = threading.Lock()

    def cancelar():
        barrera.wait()
        try:
            cancelacion_service.cancelar_tiquete(
                None,
                ids["tiq1"],
                usuario_id=ids["dueno"],
                session_factory=lambda: Session(app_engine),
            )
            with lock:
                resultados.append("ok:200")
        except ErrorNegocio as exc:
            with lock:
                resultados.append(f"err:{exc.status}:{exc.codigo}")

    try:
        h1 = threading.Thread(target=cancelar)
        h2 = threading.Thread(target=cancelar)
        h1.start()
        h2.start()
        h1.join()
        h2.join()
        assert sorted(resultados) == ["err:409:TIQUETE_NO_CANCELABLE", "ok:200"]
    finally:
        _limpiar_escenario(engine, ids)
