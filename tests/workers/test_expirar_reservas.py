import os
import subprocess
import sys
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.models import (
    Bus,
    Compra,
    Conductor,
    DetalleReserva,
    Pago,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Usuario,
    Viaje,
)
from app.services import reserva_service
from app.workers.jobs.expirar_reservas import ejecutar_expirar_reservas
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import (
    crear_bus_con_sillas,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _limpiar_entorno(clean_db: Session, ctx: dict) -> None:
    comp_ids = list(
        clean_db.scalars(select(Compra.id).where(Compra.viaje_id.in_(ctx["viajes"]))).all()
    )
    if comp_ids:
        res_ids = list(
            clean_db.scalars(select(Reserva.id).where(Reserva.compra_id.in_(comp_ids))).all()
        )
        clean_db.execute(delete(Pago).where(Pago.compra_id.in_(comp_ids)))
        if res_ids:
            clean_db.execute(
                delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(res_ids))
            )
            clean_db.execute(delete(Reserva).where(Reserva.id.in_(res_ids)))
        clean_db.execute(delete(Compra).where(Compra.id.in_(comp_ids)))

    if ctx["viajes"]:
        clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id.in_(ctx["viajes"])))
        clean_db.execute(delete(Viaje).where(Viaje.id.in_(ctx["viajes"])))
    if ctx["buses"]:
        clean_db.execute(delete(Silla).where(Silla.bus_id.in_(ctx["buses"])))
        clean_db.execute(delete(Bus).where(Bus.id.in_(ctx["buses"])))
    if ctx["conductores"]:
        clean_db.execute(delete(Conductor).where(Conductor.id.in_(ctx["conductores"])))
    if ctx["rutas"]:
        clean_db.execute(delete(Ruta).where(Ruta.id.in_(ctx["rutas"])))
    if ctx["terminales"]:
        clean_db.execute(delete(Terminal).where(Terminal.id.in_(ctx["terminales"])))
    if ctx["usuarios"]:
        clean_db.execute(delete(Usuario).where(Usuario.id.in_(ctx["usuarios"])))
    clean_db.commit()


def _crear_viaje_real(setup_db: Session, *, num_sillas: int = 4):
    t1 = crear_terminal(setup_db)
    t2 = crear_terminal(setup_db)
    ruta = crear_ruta(setup_db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1, cantidad_sillas=num_sillas)
    admin = crear_usuario_directo(setup_db, rol="administrador")
    viaje, sillas = crear_viaje(
        setup_db,
        ruta=ruta,
        bus=bus,
        creado_por=admin,
        salida_programada=datetime.now(UTC) + timedelta(days=1),
    )
    ctx = {
        "viajes": [viaje.id],
        "buses": [bus.id],
        "conductores": [viaje.conductor_id],
        "rutas": [ruta.id],
        "terminales": [t1.id, t2.id],
        "usuarios": [admin.id],
    }
    return viaje, sillas, ctx


def test_EX01_expira_reserva_vencida_sin_pagos(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        compra, res, det = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        setup_db.commit()
        res_id, comp_id, det_id, sv_id = res.id, compra.id, det.id, sillas[0].id

    try:
        resumen = ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        assert resumen["expiradas"] >= 1

        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_id).estado == "expirada"
            assert check_db.get(Reserva, res_id).cerrada_en is not None
            assert check_db.get(DetalleReserva, det_id).activo is False
            assert check_db.get(Compra, comp_id).estado == "expirada"
            assert check_db.get(SillaViaje, sv_id).estado == "disponible"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX02_no_expira_reserva_aun_vigente(engine, app_engine):
    ahora = datetime.now(UTC)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        compra, res, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora + timedelta(minutes=8),
        )
        setup_db.commit()
        res_id, comp_id, sv_id = res.id, compra.id, sillas[0].id

    try:
        ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_id).estado == "activa"
            assert check_db.get(Compra, comp_id).estado == "pendiente"
            assert check_db.get(SillaViaje, sv_id).estado == "reservada"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX03_no_expira_reserva_con_pago_pendiente_en_gracia_par02(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        compra, res, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        setup_db.add(
            Pago(
                compra_id=compra.id,
                referencia_externa=f"REF-EX03-{uuid.uuid4().hex[:6]}",
                metodo="pse",
                valor=compra.total,
                estado="pendiente",
                numero_intento=1,
                fecha_expiracion=ahora + timedelta(minutes=5),
            )
        )
        setup_db.commit()
        res_id = res.id

    try:
        ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_id).estado == "activa"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX04_expira_cuando_gracia_pago_agotada_y_deja_pago_pendiente(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=10)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        compra, res, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        pago = Pago(
            compra_id=compra.id,
            referencia_externa=f"REF-EX04-{uuid.uuid4().hex[:6]}",
            metodo="tarjeta",
            valor=compra.total,
            estado="pendiente",
            numero_intento=1,
            fecha_expiracion=ahora_creacion + timedelta(minutes=6),
        )
        setup_db.add(pago)
        setup_db.commit()
        res_id, pago_id = res.id, pago.id

    try:
        ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_id).estado == "expirada"
            # RN-PAG-13: nunca marca pago como expirado
            assert check_db.get(Pago, pago_id).estado == "pendiente"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX05_expira_cuando_unico_pago_esta_rechazado(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        compra, res, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        setup_db.add(
            Pago(
                compra_id=compra.id,
                referencia_externa=f"REF-EX05-{uuid.uuid4().hex[:6]}",
                metodo="pse",
                valor=compra.total,
                estado="rechazado",
                numero_intento=1,
                fecha_expiracion=ahora + timedelta(minutes=5),
            )
        )
        setup_db.commit()
        res_id = res.id

    try:
        ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_id).estado == "expirada"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX06_idempotencia_segunda_corrida_cero_expiradas(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        setup_db.commit()

    try:
        r1 = ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        assert r1["expiradas"] == 1
        r2 = ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        assert r2["expiradas"] == 0
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX07_lote_de_100_deja_5_para_segunda_corrida(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db, num_sillas=105)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        for i in range(105):
            crear_reserva_activa(
                setup_db,
                viaje=viaje,
                silla_viaje=sillas[i],
                usuario=u,
                fecha_expiracion=ahora_creacion + timedelta(minutes=1, seconds=i % 30),
            )
        setup_db.commit()

    try:
        r1 = ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        assert r1["expiradas"] == 100
        r2 = ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        assert r2["expiradas"] == 5
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX08_cli_runner_once_expirar_reservas(engine):
    ahora_pasado = datetime.now(UTC) - timedelta(minutes=10)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        _, res, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_pasado,
        )
        setup_db.commit()
        res_id = res.id

    backend_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    if TEST_DATABASE_URL_APP is not None:
        env["DATABASE_URL"] = TEST_DATABASE_URL_APP.render_as_string(hide_password=False)

    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.workers.runner", "--once", "expirar_reservas"],
            cwd=backend_root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr

        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_id).estado == "expirada"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX09_tras_expirar_silla_reservable_por_otro_usuario(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u1 = crear_usuario_directo(setup_db, rol="pasajero")
        u2 = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].extend([u1.id, u2.id])
        crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u1,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        setup_db.commit()
        viaje_id, sv_id, u2_id = viaje.id, sillas[0].id, u2.id

    try:
        ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        from app.schemas.reservas import PasajeroReservaIn, ReservaIn

        nueva = reserva_service.crear_reserva(
            None,
            usuario_id=u2_id,
            datos=ReservaIn(
                viaje_id=viaje_id,
                pasajeros=[
                    PasajeroReservaIn(
                        silla_viaje_id=sv_id,
                        pasajero_nombre="Otro Comprador",
                        pasajero_tipo_documento="CC",
                        pasajero_numero_documento="88776655",
                    )
                ],
            ),
            session_factory=lambda: Session(app_engine),
            ahora=ahora,
        )
        assert nueva.estado == "activa"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX10_candidata_liberada_antes_de_bloquear_se_omite_limpiamente(
    engine,
    app_engine,
    monkeypatch,
):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        _, res_lib, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        _, res_ok, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[1],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        setup_db.commit()
        setup_db.refresh(u)
        setup_db.expunge(u)
        res_lib_id, res_ok_id, usuario_obj = res_lib.id, res_ok.id, u

    try:
        reserva_service.liberar_reserva(
            None,
            res_lib_id,
            usuario_obj,
            session_factory=lambda: Session(app_engine),
            ahora=ahora,
        )
        assert (
            reserva_service.expirar_reserva_por_id(
                None,
                res_lib_id,
                session_factory=lambda: Session(app_engine),
                ahora=ahora,
            )
            is False
        )
        assert ejecutar_expirar_reservas(lambda: None) == {
            "candidatas": 0,
            "expiradas": 0,
            "omitidas": 0,
        }
        # Simula que res_lib aún estaba activa al seleccionar el lote pero ya fue liberada al bloquear
        monkeypatch.setattr(
            "app.workers.jobs.expirar_reservas.seleccionar_reservas_expirables",
            lambda _ses, _ahora, *, limite=100: [res_lib_id, res_ok_id],
        )
        resumen = ejecutar_expirar_reservas(lambda: Session(app_engine), ahora=ahora)
        assert resumen == {"candidatas": 2, "expiradas": 1, "omitidas": 1}
        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_lib_id).estado == "liberada"
            assert check_db.get(Reserva, res_ok_id).estado == "expirada"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


def test_EX11_conciliacion_c1_y_c7_devuelven_cero_filas(engine, app_engine):
    ahora_pasado = datetime.now(UTC) - timedelta(minutes=30)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_pasado,
        )
        setup_db.commit()

    try:
        ejecutar_expirar_reservas(
            lambda: Session(app_engine),
            ahora=datetime.now(UTC),
        )
        with Session(engine) as check_db:
            c1 = check_db.execute(
                text(
                    "SELECT id FROM reserva WHERE estado = 'activa' "
                    "AND fecha_expiracion < now() - interval '15 minutes'"
                )
            ).all()
            c7 = check_db.execute(
                text(
                    "SELECT sv.id FROM silla_viaje sv CROSS JOIN LATERAL ("
                    "SELECT CASE "
                    "WHEN EXISTS (SELECT 1 FROM tiquete t WHERE t.silla_viaje_id = sv.id "
                    "AND t.estado IN ('emitido','abordado','no_presentado')) THEN 'ocupada' "
                    "WHEN EXISTS (SELECT 1 FROM detalle_reserva d WHERE d.silla_viaje_id = sv.id "
                    "AND d.activo) THEN 'reservada' "
                    "ELSE 'disponible' END AS esperado) e WHERE sv.estado <> e.esperado"
                )
            ).all()
            assert c1 == []
            assert c7 == []
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)


@pytest.mark.concurrencia
def test_EX12_concurrencia_expirar_vs_liberar_en_paralelo(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)

    with Session(engine) as setup_db:
        viaje, sillas, ctx = _crear_viaje_real(setup_db)
        u = crear_usuario_directo(setup_db, rol="pasajero")
        ctx["usuarios"].append(u.id)
        _, res, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora_creacion + timedelta(minutes=2),
        )
        setup_db.commit()
        setup_db.refresh(u)
        setup_db.expunge(u)
        res_id, sv_id, usuario_obj = res.id, sillas[0].id, u

    barrera = threading.Barrier(2)
    resultados: list[str] = []
    lock = threading.Lock()

    def correr_expirar():
        barrera.wait()
        cerrada = reserva_service.expirar_reserva_por_id(
            None,
            res_id,
            session_factory=lambda: Session(app_engine),
            ahora=ahora,
        )
        with lock:
            resultados.append(f"expirar:{cerrada}")

    def correr_liberar():
        barrera.wait()
        try:
            reserva_service.liberar_reserva(
                None,
                res_id,
                usuario_obj,
                session_factory=lambda: Session(app_engine),
                ahora=ahora,
            )
            with lock:
                resultados.append("liberar:ok")
        except ErrorNegocio as exc:
            with lock:
                resultados.append(f"liberar:{exc.codigo}")

    try:
        h1 = threading.Thread(target=correr_expirar)
        h2 = threading.Thread(target=correr_liberar)
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert len(resultados) == 2
        assert (
            resultados.count("expirar:True") == 1 and "liberar:RESERVA_NO_ACTIVA" in resultados
        ) or (
            resultados.count("expirar:False") == 1 and "liberar:ok" in resultados
        )
        with Session(engine) as check_db:
            assert check_db.get(Reserva, res_id).estado in ("expirada", "liberada")
            assert check_db.get(SillaViaje, sv_id).estado == "disponible"
    finally:
        with Session(engine) as clean_db:
            _limpiar_entorno(clean_db, ctx)
