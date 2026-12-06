import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.gateways import ResultadoConsultaPago
from app.models import (
    Bus,
    Compra,
    Conductor,
    DetalleReserva,
    Notificacion,
    Pago,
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
from app.services import pago_service
from app.workers.jobs.expirar_pagos import ejecutar_expirar_pagos
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_conductor,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


class _PasarelaFalsa:
    def __init__(self, respuestas: dict[str, ResultadoConsultaPago | Exception]) -> None:
        self._respuestas = respuestas
        self.consultadas: list[str] = []

    def iniciar_pago(self, *, compra_id: int, valor: int, metodo: str, referencia_externa=None):
        raise NotImplementedError

    def consultar_pago(self, referencia_externa: str) -> ResultadoConsultaPago:
        self.consultadas.append(referencia_externa)
        res = self._respuestas[referencia_externa]
        if isinstance(res, Exception):
            raise res
        return res

    def verificar_firma_webhook(self, payload_bytes: bytes, signature_header: str | None) -> bool:
        return True

    def solicitar_reembolso(self, *, referencia_pago: str, valor, motivo: str):
        raise NotImplementedError


def _crear_escenario(
    db: Session,
    *,
    creado_en: datetime,
    exp_pago: datetime,
    exp_reserva: datetime,
    precio: int = 50000,
    reserva_expirada: bool = False,
):
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, precio=precio)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    cond = crear_conductor(db)
    admin = crear_usuario_directo(db, rol="administrador")
    u = crear_usuario_directo(db, rol="pasajero")
    viaje, sillas = crear_viaje(
        db, ruta=ruta, bus=bus, conductor=cond, creado_por=admin,
        salida_programada=creado_en + timedelta(hours=4),
    )
    compra, reserva, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=exp_reserva,
    )
    if reserva_expirada:
        reserva.estado = "expirada"
        reserva.cerrada_en = creado_en + timedelta(minutes=1)
        compra.estado = "expirada"
        sillas[0].estado = "disponible"

    ref = f"EXP-{uuid.uuid4().hex[:8].upper()}"
    pago = Pago(
        compra_id=compra.id,
        referencia_externa=ref,
        metodo="pse",
        valor=compra.total,
        estado="pendiente",
        numero_intento=1,
        fecha_expiracion=exp_pago,
        creado_en=creado_en,
        actualizado_en=creado_en,
    )
    db.add(pago)
    db.flush()
    ctx = {
        "compra": compra.id,
        "pago": pago.id,
        "ref": ref,
        "reserva": reserva.id,
        "silla": sillas[0].id,
        "usuario": u.id,
        "admin": admin.id,
        "viaje": viaje.id,
        "bus": bus.id,
        "cond": cond.id,
        "ruta": ruta.id,
        "t1": t1.id,
        "t2": t2.id,
    }
    return ctx


def _limpiar(engine, ctx: dict) -> None:
    with Session(engine) as clean_db:
        clean_db.execute(
            delete(Reembolso).where(
                Reembolso.pago_id.in_(select(Pago.id).where(Pago.compra_id == ctx["compra"]))
            )
        )
        clean_db.execute(delete(Tiquete).where(Tiquete.compra_id == ctx["compra"]))
        clean_db.execute(delete(Pago).where(Pago.compra_id == ctx["compra"]))
        clean_db.execute(
            delete(DetalleReserva).where(
                DetalleReserva.reserva_id.in_(select(Reserva.id).where(Reserva.compra_id == ctx["compra"]))
            )
        )
        clean_db.execute(delete(Reserva).where(Reserva.compra_id == ctx["compra"]))
        clean_db.execute(delete(Compra).where(Compra.id == ctx["compra"]))
        clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == ctx["viaje"]))
        clean_db.execute(delete(Viaje).where(Viaje.id == ctx["viaje"]))
        clean_db.execute(delete(Silla).where(Silla.bus_id == ctx["bus"]))
        clean_db.execute(delete(Bus).where(Bus.id == ctx["bus"]))
        clean_db.execute(delete(Conductor).where(Conductor.id == ctx["cond"]))
        clean_db.execute(delete(Ruta).where(Ruta.id == ctx["ruta"]))
        clean_db.execute(delete(Terminal).where(Terminal.id.in_([ctx["t1"], ctx["t2"]])))
        clean_db.execute(
            delete(Notificacion).where(
                Notificacion.usuario_id.in_([ctx["usuario"], ctx["admin"]])
            )
        )
        clean_db.execute(delete(Usuario).where(Usuario.id.in_([ctx["usuario"], ctx["admin"]])))
        clean_db.commit()


def test_EP01_pago_vencido_con_no_aprobado_pasa_a_expirado(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
        )
        db.commit()

    gw = _PasarelaFalsa(
        {
            ctx["ref"]: ResultadoConsultaPago(
                referencia_externa=ctx["ref"],
                estado="no_aprobado",
                respuesta_pasarela={"provider": "simulador", "motivo": "timeout_pasarela"},
            )
        }
    )
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["expirados"] == 1
        assert ctx["ref"] in gw.consultadas
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "expirado"
    finally:
        _limpiar(engine, ctx)


def test_EP02_pago_no_vencido_no_se_consulta(engine, app_engine):
    creado = datetime.now(UTC)
    ahora = creado + timedelta(minutes=2)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=10),
            exp_reserva=creado + timedelta(minutes=10),
        )
        db.commit()

    gw = _PasarelaFalsa({})
    try:
        assert ejecutar_expirar_pagos(lambda: None)["candidatos"] == 0
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["candidatos"] == 0
        assert gw.consultadas == []
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "pendiente"
    finally:
        _limpiar(engine, ctx)


def test_EP03_si_pasarela_responde_pendiente_o_error_sigue_pendiente(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        c1 = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
        )
        c2 = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
        )
        db.commit()

    gw = _PasarelaFalsa(
        {
            c1["ref"]: ResultadoConsultaPago(referencia_externa=c1["ref"], estado="pendiente"),
            c2["ref"]: TimeoutError("Pasarela timeout"),
        }
    )
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["expirados"] == 0
        assert resumen["omitidos"] == 2
        with Session(engine) as check_db:
            assert check_db.get(Pago, c1["pago"]).estado == "pendiente"
            assert check_db.get(Pago, c2["pago"]).estado == "pendiente"
    finally:
        _limpiar(engine, c1)
        _limpiar(engine, c2)


def test_EP04_pago_vencido_con_aprobado_y_reserva_activa_aplica_e2(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
        )
        db.commit()

    gw = _PasarelaFalsa(
        {
            ctx["ref"]: ResultadoConsultaPago(
                referencia_externa=ctx["ref"],
                estado="aprobado",
                monto_pasarela=Decimal(50000),
            )
        }
    )
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["resueltos"] == 1
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "aprobado"
            assert check_db.get(Reserva, ctx["reserva"]).estado == "confirmada"
            assert len(check_db.scalars(select(Tiquete).where(Tiquete.compra_id == ctx["compra"])).all()) == 1
    finally:
        _limpiar(engine, ctx)


def test_EP05_pago_vencido_con_aprobado_y_reserva_expirada_aplica_e8(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=2),
            reserva_expirada=True,
        )
        db.commit()

    gw = _PasarelaFalsa(
        {
            ctx["ref"]: ResultadoConsultaPago(
                referencia_externa=ctx["ref"],
                estado="aprobado",
                monto_pasarela=Decimal(50000),
            )
        }
    )
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["resueltos"] == 1
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "aprobado"
            reemb = check_db.scalar(select(Reembolso).where(Reembolso.pago_id == ctx["pago"]))
            assert reemb is not None and reemb.motivo == "pago_tardio"
    finally:
        _limpiar(engine, ctx)


def test_EP06_pago_vencido_aprobado_sobre_compra_pagada_aplica_e10(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        t1 = crear_terminal(db)
        t2 = crear_terminal(db)
        ruta = crear_ruta(db, origen=t1, destino=t2, precio=50000)
        bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=2)
        cond = crear_conductor(db)
        admin = crear_usuario_directo(db, rol="administrador")
        u = crear_usuario_directo(db, rol="pasajero")
        viaje, sillas = crear_viaje(
            db, ruta=ruta, bus=bus, conductor=cond, creado_por=admin,
            salida_programada=creado + timedelta(hours=4),
        )
        compra, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=u)
        ref = f"EXP6-{uuid.uuid4().hex[:8]}"
        pago2 = Pago(
            compra_id=compra.id,
            referencia_externa=ref,
            metodo="pse",
            valor=compra.total,
            estado="pendiente",
            numero_intento=2,
            fecha_expiracion=creado + timedelta(minutes=5),
            creado_en=creado,
            actualizado_en=creado,
        )
        db.add(pago2)
        db.commit()
        ctx = {
            "compra": compra.id, "pago": pago2.id, "ref": ref,
            "viaje": viaje.id, "bus": bus.id, "cond": cond.id,
            "ruta": ruta.id, "t1": t1.id, "t2": t2.id,
            "usuario": u.id, "admin": admin.id,
        }

    gw = _PasarelaFalsa(
        {
            ctx["ref"]: ResultadoConsultaPago(
                referencia_externa=ctx["ref"],
                estado="aprobado",
                monto_pasarela=Decimal(50000),
            )
        }
    )
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["resueltos"] == 1
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "en_revision"
            reemb = check_db.scalar(select(Reembolso).where(Reembolso.pago_id == ctx["pago"]))
            assert reemb is not None and reemb.motivo == "pago_duplicado"
    finally:
        _limpiar(engine, ctx)


def test_EP07_pago_vencido_con_rechazado_aplica_e3(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
        )
        # Completa los 3 intentos (2 previos rechazados + el 3ro pendiente)
        p3 = db.get(Pago, ctx["pago"])
        p1 = Pago(
            compra_id=ctx["compra"],
            referencia_externa=f"PRE1-{uuid.uuid4().hex[:6]}",
            metodo="pse",
            valor=Decimal(50000),
            estado="rechazado",
            numero_intento=2,
            fecha_expiracion=creado + timedelta(minutes=4),
            creado_en=creado,
            actualizado_en=creado,
        )
        p2 = Pago(
            compra_id=ctx["compra"],
            referencia_externa=f"PRE2-{uuid.uuid4().hex[:6]}",
            metodo="pse",
            valor=Decimal(50000),
            estado="rechazado",
            numero_intento=3,
            fecha_expiracion=creado + timedelta(minutes=4),
            creado_en=creado,
            actualizado_en=creado,
        )
        db.add_all([p1, p2])
        assert p3 is not None
        db.commit()

    gw = _PasarelaFalsa(
        {
            ctx["ref"]: ResultadoConsultaPago(
                referencia_externa=ctx["ref"],
                estado="rechazado",
                monto_pasarela=Decimal(50000),
            )
        }
    )
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["resueltos"] == 1
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "rechazado"
            res = check_db.get(Reserva, ctx["reserva"])
            assert res.estado == "liberada"
            assert res.motivo_cierre == "intentos_agotados"
            assert check_db.get(SillaViaje, ctx["silla"]).estado == "disponible"
    finally:
        _limpiar(engine, ctx)


def test_EP08_pago_vencido_aprobado_monto_distinto_pasa_en_revision(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
            precio=50000,
        )
        db.commit()

    gw = _PasarelaFalsa(
        {
            ctx["ref"]: ResultadoConsultaPago(
                referencia_externa=ctx["ref"],
                estado="aprobado",
                monto_pasarela=Decimal(48000),
            )
        }
    )
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["resueltos"] == 1
        with Session(engine) as check_db:
            p = check_db.get(Pago, ctx["pago"])
            assert p.estado == "en_revision"
            assert p.monto_pasarela == Decimal(48000)
    finally:
        _limpiar(engine, ctx)


def test_EP09_cli_runner_once_expirar_pagos_codigo_cero(engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
        )
        db.commit()

    backend_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["DATABASE_URL"] = str(TEST_DATABASE_URL_APP or engine.url).replace("***", "")
    # Usa exactamente la URL efectiva de app_engine / engine
    env["DATABASE_URL"] = (
        TEST_DATABASE_URL_APP.render_as_string(hide_password=False)
        if TEST_DATABASE_URL_APP is not None
        else engine.url.render_as_string(hide_password=False)
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.workers.runner", "--once", "expirar_pagos"],
            cwd=backend_root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "expirado"
    finally:
        _limpiar(engine, ctx)


def test_EP10_idempotencia_si_webhook_proceso_mientras_consultaba(engine, app_engine):
    creado = datetime.now(UTC) - timedelta(minutes=15)
    ahora = creado + timedelta(minutes=12)
    with Session(engine) as db:
        ctx = _crear_escenario(
            db, creado_en=creado, exp_pago=creado + timedelta(minutes=5),
            exp_reserva=creado + timedelta(minutes=3),
        )
        db.commit()

    class _PasarelaConWebhookConcurrente(_PasarelaFalsa):
        def consultar_pago(self, referencia_externa: str) -> ResultadoConsultaPago:
            self.consultadas.append(referencia_externa)
            pago_service.procesar_confirmacion_pasarela(
                None,
                referencia_externa=referencia_externa,
                estado_reportado="aprobado",
                monto_pasarela=50000,
                session_factory=lambda: Session(app_engine),
                ahora=ahora,
            )
            return ResultadoConsultaPago(
                referencia_externa=referencia_externa,
                estado="no_aprobado",
            )

    gw = _PasarelaConWebhookConcurrente({})
    try:
        resumen = ejecutar_expirar_pagos(lambda: Session(app_engine), pasarela=gw, ahora=ahora)
        assert resumen["omitidos"] == 1
        assert resumen["expirados"] == 0
        with Session(engine) as check_db:
            assert check_db.get(Pago, ctx["pago"]).estado == "aprobado"
            assert len(check_db.scalars(select(Tiquete).where(Tiquete.compra_id == ctx["compra"])).all()) == 1
    finally:
        _limpiar(engine, ctx)
