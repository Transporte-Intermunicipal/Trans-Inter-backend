import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.gateways import PasarelaSimulador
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
from app.services import pago_service, reserva_service
from app.utils.fechas import fijar_reloj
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


def _post_webhook(client, payload: dict, *, firma: str | None = "AUTO"):
    cuerpo = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if firma == "AUTO":
        simulador = PasarelaSimulador(get_settings().pasarela_webhook_secret)
        headers["X-Pasarela-Signature"] = simulador.firmar_webhook(cuerpo)
    elif firma is not None:
        headers["X-Pasarela-Signature"] = firma
    return client.post("/api/v1/webhooks/pasarela", content=cuerpo, headers=headers)


def _crear_pendiente(
    db: Session,
    *,
    ahora: datetime,
    precio: int = 50000,
    exp_reserva: datetime | None = None,
    numero_intento: int = 1,
    compra_existente: Compra | None = None,
):
    if compra_existente is None:
        t1 = crear_terminal(db)
        t2 = crear_terminal(db)
        ruta = crear_ruta(db, origen=t1, destino=t2, precio=precio)
        bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
        viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=4))
        compra, reserva, detalle = crear_reserva_activa(
            db,
            viaje=viaje,
            silla_viaje=sillas[0],
            fecha_expiracion=exp_reserva or (ahora + timedelta(minutes=10)),
        )
        silla = sillas[0]
    else:
        compra = compra_existente
        reserva = db.scalar(select(Reserva).where(Reserva.compra_id == compra.id))
        detalle = db.scalar(select(DetalleReserva).where(DetalleReserva.reserva_id == reserva.id))
        silla = db.get(SillaViaje, detalle.silla_viaje_id)

    pago = Pago(
        compra_id=compra.id,
        referencia_externa=f"SIM-{uuid.uuid4().hex[:10].upper()}",
        metodo="pse",
        valor=compra.total,
        estado="pendiente",
        numero_intento=numero_intento,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(pago)
    db.flush()
    return compra, reserva, detalle, silla, pago


def _assert_c3_c7_c8_vacias(db: Session) -> None:
    c3 = db.execute(
        text(
            "SELECT p.id FROM pago p JOIN compra c ON c.id = p.compra_id "
            "WHERE p.estado = 'aprobado' AND c.estado IN ('pendiente','expirada','abandonada') "
            "AND NOT EXISTS (SELECT 1 FROM reembolso r WHERE r.pago_id = p.id AND r.estado <> 'anulado')"
        )
    ).all()
    c7 = db.execute(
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
    c8 = db.execute(
        text(
            "SELECT p.id FROM pago p WHERE p.estado = 'en_revision' "
            "AND EXISTS (SELECT 1 FROM pago a WHERE a.compra_id = p.compra_id "
            "AND a.estado = 'aprobado' AND a.id <> p.id) "
            "AND NOT EXISTS (SELECT 1 FROM reembolso r WHERE r.pago_id = p.id "
            "AND r.motivo = 'pago_duplicado' AND r.estado <> 'anulado')"
        )
    ).all()
    assert c3 == []
    assert c7 == []
    assert c8 == []


def test_WH01_firma_ausente_o_invalida_401(client):
    payload = {"referencia_externa": "SIM-1", "estado": "aprobado", "monto_pasarela": 50000}

    r1 = _post_webhook(client, payload, firma=None)
    assert r1.status_code == 401
    assert r1.json()["codigo"] == "FIRMA_INVALIDA"

    r2 = _post_webhook(client, payload, firma="sha256=" + "0" * 64)
    assert r2.status_code == 401
    assert r2.json()["codigo"] == "FIRMA_INVALIDA"


def test_WH02_referencia_inexistente_con_firma_valida_404(client):
    resp_422 = _post_webhook(
        client,
        {"referencia_externa": "SIM-1", "estado": "aprobado", "monto_pasarela": -5},
    )
    assert resp_422.status_code == 422

    resp = _post_webhook(
        client,
        {"referencia_externa": "NO-EXISTE-999", "estado": "aprobado", "monto_pasarela": 50000},
    )
    assert resp.status_code == 404
    assert resp.json()["codigo"] == "PAGO_NO_ENCONTRADO"


def test_WH03_e2_aprobado_en_vigencia_emite_tiquetes(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, precio=35000)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=4))
    u = crear_usuario_directo(db)
    compra = Compra(usuario_id=u.id, viaje_id=viaje.id, total=Decimal(70000), estado="pendiente")
    db.add(compra)
    db.flush()
    reserva = Reserva(compra_id=compra.id, fecha_expiracion=ahora + timedelta(minutes=10), estado="activa")
    db.add(reserva)
    db.flush()
    detalles = []
    for idx in range(2):
        sillas[idx].estado = "reservada"
        d = DetalleReserva(
            reserva_id=reserva.id,
            silla_viaje_id=sillas[idx].id,
            pasajero_nombre=f"Pasajero {idx}",
            pasajero_tipo_documento="CC",
            pasajero_numero_documento=f"DOC{idx}9988",
            precio=Decimal(35000),
            activo=True,
        )
        db.add(d)
        detalles.append(d)
    pago = Pago(
        compra_id=compra.id,
        referencia_externa=f"SIM-{uuid.uuid4().hex[:10]}",
        metodo="tarjeta",
        valor=Decimal(70000),
        estado="pendiente",
        numero_intento=1,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(pago)
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = _post_webhook(
            client,
            {
                "referencia_externa": pago.referencia_externa,
                "estado": "aprobado",
                "monto_pasarela": 70000,
                "codigo_autorizacion": "AUTH-123",
                "evento_id": "evt-wh03",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["accion"] == "E2_APROBADO"
        assert body["idempotente"] is False
        assert body["pago_estado"] == "aprobado"
        assert body["tiquetes_emitidos"] == 2

        db.refresh(pago)
        db.refresh(reserva)
        db.refresh(compra)
        for d in detalles:
            db.refresh(d)
            assert d.activo is False
        for s in sillas[:2]:
            db.refresh(s)
            assert s.estado == "ocupada"
        assert pago.estado == "aprobado"
        assert pago.monto_pasarela == Decimal(70000)
        assert pago.fecha_pago is not None
        assert reserva.estado == "confirmada"
        assert compra.estado == "pagada"
        assert compra.pagada_en is not None
        tiquetes = list(db.scalars(select(Tiquete).where(Tiquete.compra_id == compra.id)).all())
        assert len(tiquetes) == 2
        assert len({t.codigo for t in tiquetes}) == 2
        assert all(t.estado == "emitido" and t.precio == Decimal(35000) for t in tiquetes)
    finally:
        fijar_reloj(None)


def test_WH04_e2_dentro_de_ventana_gracia_par02_aprueba(client, db):
    ahora_creacion = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    ahora_gracia = ahora_creacion + timedelta(minutes=12)
    _compra, reserva, _, silla, pago = _crear_pendiente(
        db,
        ahora=ahora_creacion,
        exp_reserva=ahora_creacion + timedelta(minutes=8),
    )

    fijar_reloj(lambda: ahora_gracia)
    try:
        resp = _post_webhook(
            client,
            {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
        )
        assert resp.status_code == 200
        assert resp.json()["accion"] == "E2_APROBADO"
        assert resp.json()["tiquetes_emitidos"] == 1
        db.refresh(reserva)
        db.refresh(silla)
        assert reserva.estado == "confirmada"
        assert silla.estado == "ocupada"
    finally:
        fijar_reloj(None)


def test_WH05_idempotencia_c03_doble_webhook_aprobado(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    compra, _, _, _, pago = _crear_pendiente(db, ahora=ahora)
    payload = {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000}

    fijar_reloj(lambda: ahora)
    try:
        r1 = _post_webhook(client, payload)
        assert r1.status_code == 200
        assert r1.json()["idempotente"] is False

        r2 = _post_webhook(client, payload)
        assert r2.status_code == 200
        assert r2.json()["idempotente"] is True
        assert r2.json()["tiquetes_emitidos"] == 1
        assert len(db.scalars(select(Tiquete).where(Tiquete.compra_id == compra.id)).all()) == 1
    finally:
        fijar_reloj(None)


def test_WH06_e3_rechazado_antes_de_par10_mantiene_reserva_activa(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    compra, reserva, _, silla, pago = _crear_pendiente(db, ahora=ahora, numero_intento=1)

    resp = _post_webhook(
        client,
        {"referencia_externa": pago.referencia_externa, "estado": "rechazado", "monto_pasarela": 50000},
    )
    assert resp.status_code == 200
    assert resp.json()["pago_estado"] == "rechazado"
    assert resp.json()["accion"] == "E3_RECHAZADO"
    db.refresh(reserva)
    db.refresh(compra)
    db.refresh(silla)
    assert reserva.estado == "activa"
    assert compra.estado == "pendiente"
    assert silla.estado == "reservada"


def test_WH07_e3_rechazado_en_ultimo_intento_par10_libera_reserva(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    compra, reserva, _, silla, pago1 = _crear_pendiente(db, ahora=ahora, numero_intento=1)
    pago1.estado = "rechazado"
    pago2 = Pago(
        compra_id=compra.id,
        referencia_externa=f"SIM-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=compra.total,
        estado="rechazado",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=8),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    pago3 = Pago(
        compra_id=compra.id,
        referencia_externa=f"SIM-{uuid.uuid4().hex[:8]}",
        metodo="tarjeta",
        valor=compra.total,
        estado="pendiente",
        numero_intento=3,
        fecha_expiracion=ahora + timedelta(minutes=8),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add_all([pago2, pago3])
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = _post_webhook(
            client,
            {"referencia_externa": pago3.referencia_externa, "estado": "rechazado", "monto_pasarela": 50000},
        )
        assert resp.status_code == 200
        assert resp.json()["accion"] == "E3_INTENTOS_AGOTADOS"
        db.refresh(reserva)
        db.refresh(compra)
        db.refresh(silla)
        assert reserva.estado == "liberada"
        assert reserva.motivo_cierre == "intentos_agotados"
        assert compra.estado == "abandonada"
        assert silla.estado == "disponible"
    finally:
        fijar_reloj(None)


def test_WH08_idempotencia_en_rechazo(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    _, _, _, _, pago = _crear_pendiente(db, ahora=ahora)
    payload = {"referencia_externa": pago.referencia_externa, "estado": "rechazado", "monto_pasarela": 50000}

    assert _post_webhook(client, payload).json()["idempotente"] is False
    r2 = _post_webhook(client, payload)
    assert r2.status_code == 200
    assert r2.json()["idempotente"] is True
    assert r2.json()["pago_estado"] == "rechazado"


def test_WH09_e8_pago_tardio_reserva_expirada(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    compra, reserva, _, _, pago = _crear_pendiente(db, ahora=ahora)
    reserva.estado = "expirada"
    reserva.cerrada_en = ahora
    compra.estado = "expirada"
    db.flush()

    resp = _post_webhook(
        client,
        {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["accion"] == "E8_PAGO_TARDIO"
    assert body["tiquetes_emitidos"] == 0
    assert body["reembolso_id"] is not None
    reemb = db.get(Reembolso, body["reembolso_id"])
    assert reemb.motivo == "pago_tardio"
    assert reemb.estado == "pendiente"
    assert reemb.cancelacion_id is None
    assert reemb.valor == Decimal(50000)
    db.refresh(compra)
    assert compra.estado == "expirada"
    assert compra.pagada_en is None


def test_WH10_e8_pago_tardio_reserva_liberada(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    compra, reserva, _, silla, pago = _crear_pendiente(db, ahora=ahora)
    reserva.estado = "liberada"
    reserva.motivo_cierre = "voluntaria"
    reserva.cerrada_en = ahora
    compra.estado = "abandonada"
    silla.estado = "disponible"
    db.flush()

    resp = _post_webhook(
        client,
        {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )
    assert resp.status_code == 200
    assert resp.json()["accion"] == "E8_PAGO_TARDIO"
    assert db.get(Reembolso, resp.json()["reembolso_id"]).motivo == "pago_tardio"


def test_WH11_e8_desde_pago_expirado(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    compra, reserva, _, _, pago = _crear_pendiente(db, ahora=ahora)
    pago.estado = "expirado"
    reserva.estado = "expirada"
    reserva.cerrada_en = ahora
    compra.estado = "expirada"
    db.flush()

    resp = _post_webhook(
        client,
        {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )
    assert resp.status_code == 200
    assert resp.json()["pago_estado"] == "aprobado"
    assert resp.json()["accion"] == "E8_PAGO_TARDIO"


@pytest.mark.parametrize("monto_recibido", [49000, 55000])
def test_WH12_rn_pag_10_monto_inconsistente_en_revision(client, db, monto_recibido):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    _compra, _, _, _, pago = _crear_pendiente(db, ahora=ahora, precio=50000)

    resp = _post_webhook(
        client,
        {
            "referencia_externa": pago.referencia_externa,
            "estado": "aprobado",
            "monto_pasarela": monto_recibido,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["accion"] == "RN_PAG_10_EN_REVISION"
    assert body["pago_estado"] == "en_revision"
    assert body["tiquetes_emitidos"] == 0
    assert body["reembolso_id"] is None
    db.refresh(pago)
    assert pago.monto_pasarela == Decimal(monto_recibido)


def test_WH13_e10_pago_duplicado_desde_pendiente(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    pago2 = Pago(
        compra_id=compra.id,
        referencia_externa=f"DUP-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=compra.total,
        estado="pendiente",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(pago2)
    db.flush()

    resp = _post_webhook(
        client,
        {
            "referencia_externa": pago2.referencia_externa,
            "estado": "aprobado",
            "monto_pasarela": int(compra.total),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["accion"] == "E10_PAGO_DUPLICADO"
    assert body["pago_estado"] == "en_revision"
    assert body["reembolso_id"] is not None
    reemb = db.get(Reembolso, body["reembolso_id"])
    assert reemb.motivo == "pago_duplicado"
    assert reemb.valor == compra.total


def test_WH14_e10_pago_duplicado_desde_expirado(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    pago_exp = Pago(
        compra_id=compra.id,
        referencia_externa=f"DUPEXP-{uuid.uuid4().hex[:8]}",
        metodo="tarjeta",
        valor=compra.total,
        estado="expirado",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(pago_exp)
    db.flush()

    resp = _post_webhook(
        client,
        {
            "referencia_externa": pago_exp.referencia_externa,
            "estado": "aprobado",
            "monto_pasarela": int(compra.total),
        },
    )
    assert resp.status_code == 200
    assert resp.json()["accion"] == "E10_PAGO_DUPLICADO"
    assert db.get(Reembolso, resp.json()["reembolso_id"]).motivo == "pago_duplicado"


def test_WH15_idempotencia_e10_no_crea_segundo_reembolso(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    pago2 = Pago(
        compra_id=compra.id,
        referencia_externa=f"DUPID-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=compra.total,
        estado="pendiente",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(pago2)
    db.flush()
    payload = {
        "referencia_externa": pago2.referencia_externa,
        "estado": "aprobado",
        "monto_pasarela": int(compra.total),
    }

    r1 = _post_webhook(client, payload)
    r2 = _post_webhook(client, payload)
    assert r1.json()["reembolso_id"] is not None
    assert r2.json()["idempotente"] is True
    assert r2.json()["reembolso_id"] == r1.json()["reembolso_id"]
    reembolsos = list(db.scalars(select(Reembolso).where(Reembolso.pago_id == pago2.id)).all())
    assert len(reembolsos) == 1


def test_WH16_set_constraints_all_immediate_tras_e2(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    _, _, _, _, pago = _crear_pendiente(db, ahora=ahora)
    _post_webhook(
        client,
        {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_WH17_set_constraints_all_immediate_tras_e8_y_e10(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    compra, reserva, _, silla_tardia, p_tardio = _crear_pendiente(db, ahora=ahora)
    reserva.estado = "expirada"
    reserva.cerrada_en = ahora
    compra.estado = "expirada"
    silla_tardia.estado = "disponible"
    db.flush()
    _post_webhook(
        client,
        {"referencia_externa": p_tardio.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )

    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=4))
    c_pag, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    p_dup = Pago(
        compra_id=c_pag.id,
        referencia_externa=f"DUP17-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=c_pag.total,
        estado="pendiente",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(p_dup)
    db.flush()
    _post_webhook(
        client,
        {"referencia_externa": p_dup.referencia_externa, "estado": "aprobado", "monto_pasarela": int(c_pag.total)},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_WH18_webhook_rechazado_sobre_pago_expirado_200_idempotente(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    _, _, _, _, pago = _crear_pendiente(db, ahora=ahora)
    pago.estado = "expirado"
    db.flush()

    resp = _post_webhook(
        client,
        {"referencia_externa": pago.referencia_externa, "estado": "rechazado", "monto_pasarela": 50000},
    )
    assert resp.status_code == 200
    assert resp.json()["idempotente"] is True
    assert resp.json()["pago_estado"] == "expirado"


def _setup_entorno_real(engine, *, ahora: datetime, minutos_exp_reserva: int = 10):
    with Session(engine) as setup_db:
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2, precio=50000)
        bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1, cantidad_sillas=4)
        cond = crear_conductor(setup_db)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        u = crear_usuario_directo(setup_db, rol="pasajero")
        viaje, sillas = crear_viaje(
            setup_db, ruta=ruta, bus=bus, conductor=cond, creado_por=admin,
            salida_programada=ahora + timedelta(hours=4),
        )
        compra, res, _ = crear_reserva_activa(
            setup_db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
            fecha_expiracion=ahora + timedelta(minutes=minutos_exp_reserva),
        )
        setup_db.commit()
        return {
            "compra": compra.id,
            "reserva": res.id,
            "usuario": u.id,
            "admin": admin.id,
            "viaje": viaje.id,
            "bus": bus.id,
            "cond": cond.id,
            "ruta": ruta.id,
            "t1": t1.id,
            "t2": t2.id,
        }


def _limpiar_entorno_real(engine, ids: dict) -> None:
    with Session(engine) as clean_db:
        clean_db.execute(
            delete(Reembolso).where(
                Reembolso.pago_id.in_(select(Pago.id).where(Pago.compra_id == ids["compra"]))
            )
        )
        clean_db.execute(delete(Tiquete).where(Tiquete.compra_id == ids["compra"]))
        clean_db.execute(delete(Pago).where(Pago.compra_id == ids["compra"]))
        clean_db.execute(
            delete(DetalleReserva).where(
                DetalleReserva.reserva_id.in_(select(Reserva.id).where(Reserva.compra_id == ids["compra"]))
            )
        )
        clean_db.execute(delete(Reserva).where(Reserva.compra_id == ids["compra"]))
        clean_db.execute(delete(Compra).where(Compra.id == ids["compra"]))
        clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == ids["viaje"]))
        clean_db.execute(delete(Viaje).where(Viaje.id == ids["viaje"]))
        clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus"]))
        clean_db.execute(delete(Bus).where(Bus.id == ids["bus"]))
        clean_db.execute(delete(Conductor).where(Conductor.id == ids["cond"]))
        clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
        clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
        clean_db.execute(
            delete(Notificacion).where(
                Notificacion.usuario_id.in_([ids["usuario"], ids["admin"]])
            )
        )
        clean_db.execute(delete(Usuario).where(Usuario.id.in_([ids["usuario"], ids["admin"]])))
        clean_db.commit()


@pytest.mark.concurrencia
def test_WH19_concurrencia_c03_dos_webhooks_misma_referencia(engine, app_engine):
    ahora = datetime.now(UTC)
    ids = _setup_entorno_real(engine, ahora=ahora)
    ref = f"SIM-C03-{uuid.uuid4().hex[:8]}"
    with Session(engine) as setup_db:
        setup_db.add(
            Pago(
                compra_id=ids["compra"],
                referencia_externa=ref,
                metodo="pse",
                valor=Decimal(50000),
                estado="pendiente",
                numero_intento=1,
                fecha_expiracion=ahora + timedelta(minutes=10),
            )
        )
        setup_db.commit()

    barrera = threading.Barrier(2)
    resultados = []
    lock = threading.Lock()

    def correr():
        barrera.wait()
        res = pago_service.procesar_confirmacion_pasarela(
            None,
            referencia_externa=ref,
            estado_reportado="aprobado",
            monto_pasarela=50000,
            session_factory=lambda: Session(app_engine),
            ahora=ahora,
        )
        with lock:
            resultados.append((res.accion, res.idempotente, res.tiquetes_emitidos))

    try:
        h1 = threading.Thread(target=correr)
        h2 = threading.Thread(target=correr)
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert len(resultados) == 2
        assert sum(1 for r in resultados if not r[1]) == 1
        assert sum(1 for r in resultados if r[1]) == 1
        with Session(engine) as check_db:
            assert len(check_db.scalars(select(Tiquete).where(Tiquete.compra_id == ids["compra"])).all()) == 1
            _assert_c3_c7_c8_vacias(check_db)
    finally:
        _limpiar_entorno_real(engine, ids)


@pytest.mark.concurrencia
def test_WH20_concurrencia_c06_expirar_reserva_vs_webhook_aprobado(engine, app_engine):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    ids = _setup_entorno_real(engine, ahora=ahora_creacion, minutos_exp_reserva=2)
    ref = f"SIM-C06-{uuid.uuid4().hex[:8]}"
    with Session(engine) as setup_db:
        res = setup_db.get(Reserva, ids["reserva"])
        # Fuerza reserva vencida sin pago en gracia en SQL directamente vía creación previa
        res_id = res.id
        comp = setup_db.get(Compra, ids["compra"])
        setup_db.add(
            Pago(
                compra_id=comp.id,
                referencia_externa=ref,
                metodo="pse",
                valor=Decimal(50000),
                estado="pendiente",
                numero_intento=1,
                fecha_expiracion=ahora_creacion + timedelta(minutes=2),
            )
        )
        setup_db.commit()

    barrera = threading.Barrier(2)
    eventos = []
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
            eventos.append(f"expirar:{cerrada}")

    def correr_webhook():
        barrera.wait()
        out = pago_service.procesar_confirmacion_pasarela(
            None,
            referencia_externa=ref,
            estado_reportado="aprobado",
            monto_pasarela=50000,
            session_factory=lambda: Session(app_engine),
            ahora=ahora,
        )
        with lock:
            eventos.append(f"wh:{out.accion}")

    try:
        h1 = threading.Thread(target=correr_expirar)
        h2 = threading.Thread(target=correr_webhook)
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert len(eventos) == 2
        with Session(engine) as check_db:
            r_fin = check_db.get(Reserva, res_id)
            tiqs = list(check_db.scalars(select(Tiquete).where(Tiquete.compra_id == ids["compra"])).all())
            reembs = list(
                check_db.scalars(
                    select(Reembolso).where(
                        Reembolso.pago_id.in_(select(Pago.id).where(Pago.compra_id == ids["compra"]))
                    )
                ).all()
            )
            if r_fin.estado == "confirmada":
                assert len(tiqs) == 1
                assert len(reembs) == 0
            else:
                assert r_fin.estado == "expirada"
                assert len(tiqs) == 0
                assert len(reembs) == 1
                assert reembs[0].motivo == "pago_tardio"
            _assert_c3_c7_c8_vacias(check_db)
    finally:
        _limpiar_entorno_real(engine, ids)


@pytest.mark.concurrencia
def test_WH21_concurrencia_c09_dos_pagos_distintos_misma_compra(engine, app_engine):
    ahora = datetime.now(UTC)
    ids = _setup_entorno_real(engine, ahora=ahora)
    ref1 = f"SIM-C09A-{uuid.uuid4().hex[:8]}"
    ref2 = f"SIM-C09B-{uuid.uuid4().hex[:8]}"
    with Session(engine) as setup_db:
        p1 = Pago(
            compra_id=ids["compra"],
            referencia_externa=ref1,
            metodo="pse",
            valor=Decimal(50000),
            estado="expirado",
            numero_intento=1,
            fecha_expiracion=ahora + timedelta(minutes=5),
        )
        p2 = Pago(
            compra_id=ids["compra"],
            referencia_externa=ref2,
            metodo="tarjeta",
            valor=Decimal(50000),
            estado="pendiente",
            numero_intento=2,
            fecha_expiracion=ahora + timedelta(minutes=10),
        )
        setup_db.add_all([p1, p2])
        setup_db.commit()

    barrera = threading.Barrier(2)
    acciones = []
    lock = threading.Lock()

    def aprobar(ref: str):
        barrera.wait()
        out = pago_service.procesar_confirmacion_pasarela(
            None,
            referencia_externa=ref,
            estado_reportado="aprobado",
            monto_pasarela=50000,
            session_factory=lambda: Session(app_engine),
            ahora=ahora,
        )
        with lock:
            acciones.append(out.accion)

    try:
        h1 = threading.Thread(target=aprobar, args=(ref1,))
        h2 = threading.Thread(target=aprobar, args=(ref2,))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert sorted(acciones) == ["E10_PAGO_DUPLICADO", "E2_APROBADO"]
        with Session(engine) as check_db:
            assert len(check_db.scalars(select(Tiquete).where(Tiquete.compra_id == ids["compra"])).all()) == 1
            reembs = list(
                check_db.scalars(
                    select(Reembolso).where(
                        Reembolso.pago_id.in_(select(Pago.id).where(Pago.compra_id == ids["compra"]))
                    )
                ).all()
            )
            assert len(reembs) == 1
            assert reembs[0].motivo == "pago_duplicado"
            _assert_c3_c7_c8_vacias(check_db)
    finally:
        _limpiar_entorno_real(engine, ids)


def test_WH22_conciliacion_c3_c7_c8_vacias_tras_e2_e8_e10(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)

    # E2
    _, _, _, _, p_e2 = _crear_pendiente(db, ahora=ahora)
    _post_webhook(
        client,
        {"referencia_externa": p_e2.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )

    # E8
    c_e8, r_e8, _, s_e8, p_e8 = _crear_pendiente(db, ahora=ahora)
    r_e8.estado = "expirada"
    r_e8.cerrada_en = ahora
    c_e8.estado = "expirada"
    s_e8.estado = "disponible"
    db.flush()
    _post_webhook(
        client,
        {"referencia_externa": p_e8.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )

    # E10
    p_e10 = Pago(
        compra_id=p_e2.compra_id,
        referencia_externa=f"E10-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=Decimal(50000),
        estado="pendiente",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(p_e10)
    db.flush()
    _post_webhook(
        client,
        {"referencia_externa": p_e10.referencia_externa, "estado": "aprobado", "monto_pasarela": 50000},
    )

    _assert_c3_c7_c8_vacias(db)
