import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.security import create_access_token
from app.models import Pago, Reembolso, Tiquete
from app.utils.fechas import fijar_reloj
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


def _crear_pago_en_revision_monto(db, *, ahora: datetime, monto_pasarela: Decimal, activa: bool = True):
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, precio=50000)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=4))
    exp = ahora + timedelta(minutes=10) if activa else ahora - timedelta(minutes=2)
    compra, reserva, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], fecha_expiracion=exp,
    )
    if not activa:
        reserva.estado = "expirada"
        reserva.cerrada_en = ahora - timedelta(minutes=1)
        compra.estado = "expirada"
        sillas[0].estado = "disponible"

    pago = Pago(
        compra_id=compra.id,
        referencia_externa=f"REV-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=Decimal(50000),
        monto_pasarela=monto_pasarela,
        estado="en_revision",
        numero_intento=1,
        fecha_expiracion=ahora + timedelta(minutes=15),
        fecha_pago=ahora,
        creado_en=ahora - timedelta(minutes=5),
        actualizado_en=ahora - timedelta(minutes=5),
    )
    db.add(pago)
    db.flush()
    return compra, reserva, sillas[0], pago


def test_RV01_permisos_bandeja_y_acciones_admin(client, crear_usuario):
    pasajero = crear_usuario(rol="pasajero")
    operador = crear_usuario(rol="operador")
    admin = crear_usuario(rol="administrador")

    assert client.get("/api/v1/admin/pagos/en-revision").status_code == 401
    assert client.get("/api/v1/admin/pagos/en-revision", headers=_headers(pasajero)).status_code == 403
    assert client.get("/api/v1/admin/pagos/en-revision", headers=_headers(operador)).status_code == 403
    assert client.get("/api/v1/admin/pagos/en-revision", headers=_headers(admin)).status_code == 200

    for ruta in ("/api/v1/admin/pagos/1/validar", "/api/v1/admin/pagos/1/descartar"):
        assert client.post(ruta, json={"observacion": "Verificado"}).status_code == 401
        assert client.post(ruta, json={"observacion": "Verificado"}, headers=_headers(operador)).status_code == 403


def test_RV02_listar_en_revision_ordenado_con_motivo(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")

    # Pago 1 (más antiguo): monto_inconsistente
    _, _, _, p_monto = _crear_pago_en_revision_monto(
        db, ahora=ahora - timedelta(minutes=10), monto_pasarela=Decimal(45000),
    )

    # Pago 2 (más reciente): pago_duplicado
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=5))
    c_pag, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    p_dup = Pago(
        compra_id=c_pag.id,
        referencia_externa=f"DUP-{uuid.uuid4().hex[:8]}",
        metodo="tarjeta",
        valor=c_pag.total,
        monto_pasarela=c_pag.total,
        estado="en_revision",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=15),
        fecha_pago=ahora,
        creado_en=ahora - timedelta(minutes=1),
        actualizado_en=ahora - timedelta(minutes=1),
    )
    db.add(p_dup)
    db.flush()
    db.add(
        Reembolso(
            pago_id=p_dup.id,
            cancelacion_id=None,
            motivo="pago_duplicado",
            valor=c_pag.total,
            estado="pendiente",
        )
    )
    db.flush()

    resp = client.get("/api/v1/admin/pagos/en-revision", headers=_headers(admin))
    assert resp.status_code == 200
    body = resp.json()
    ids = [item["id"] for item in body["items"]]
    assert p_monto.id in ids and p_dup.id in ids
    assert ids.index(p_monto.id) < ids.index(p_dup.id)
    por_id = {item["id"]: item for item in body["items"]}
    assert por_id[p_monto.id]["motivo_revision"] == "monto_inconsistente"
    assert por_id[p_dup.id]["motivo_revision"] == "pago_duplicado"


def test_RV03_validar_monto_inconsistente_con_reserva_activa_aplica_e2(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")
    compra, reserva, silla, pago = _crear_pago_en_revision_monto(
        db, ahora=ahora, monto_pasarela=Decimal(49900), activa=True,
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/admin/pagos/{pago.id}/validar",
            json={"observacion": "Diferencia asumida por campaña"},
            headers=_headers(admin),
        )
        assert resp.status_code == 200
        assert resp.json()["pago_estado"] == "aprobado"
        assert resp.json()["tiquetes_emitidos"] == 1
        db.refresh(pago)
        db.refresh(reserva)
        db.refresh(compra)
        db.refresh(silla)
        assert pago.estado == "aprobado"
        assert reserva.estado == "confirmada"
        assert compra.estado == "pagada"
        assert silla.estado == "ocupada"
        assert len(db.query(Tiquete).filter(Tiquete.compra_id == compra.id).all()) == 1
    finally:
        fijar_reloj(None)


def test_RV04_validar_monto_inconsistente_con_reserva_cerrada_aplica_e8(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")
    compra, _reserva, _, pago = _crear_pago_en_revision_monto(
        db, ahora=ahora, monto_pasarela=Decimal(49900), activa=False,
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/admin/pagos/{pago.id}/validar",
            json={"observacion": "Aprobado tardíamente tras revisar extracto"},
            headers=_headers(admin),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["pago_estado"] == "aprobado"
        assert body["tiquetes_emitidos"] == 0
        assert body["reembolso_id"] is not None
        reemb = db.get(Reembolso, body["reembolso_id"])
        assert reemb.motivo == "pago_tardio"
        assert reemb.valor == Decimal(49900)
        db.refresh(compra)
        assert compra.estado == "expirada"
        assert compra.pagada_en is None
    finally:
        fijar_reloj(None)


def test_RV05_descartar_monto_inconsistente_crea_reembolso(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")
    _, _, _, pago = _crear_pago_en_revision_monto(
        db, ahora=ahora, monto_pasarela=Decimal(42000), activa=True,
    )

    resp = client.post(
        f"/api/v1/admin/pagos/{pago.id}/descartar",
        json={"observacion": "Monto insuficiente respecto a la tarifa"},
        headers=_headers(admin),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["pago_estado"] == "rechazado"
    assert body["reembolso_id"] is not None
    reemb = db.get(Reembolso, body["reembolso_id"])
    assert reemb.motivo == "monto_inconsistente"
    assert reemb.estado == "pendiente"


def test_RV06_validar_pago_duplicado_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    p_dup = Pago(
        compra_id=compra.id,
        referencia_externa=f"DUP-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=compra.total,
        monto_pasarela=compra.total,
        estado="en_revision",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=15),
        fecha_pago=ahora,
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(p_dup)
    db.flush()
    db.add(Reembolso(pago_id=p_dup.id, cancelacion_id=None, motivo="pago_duplicado", valor=compra.total, estado="pendiente"))
    db.flush()

    resp = client.post(
        f"/api/v1/admin/pagos/{p_dup.id}/validar",
        json={"observacion": "Intento validar duplicado"},
        headers=_headers(admin),
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "PAGO_DUPLICADO_SOLO_REEMBOLSO"


def test_RV07_descartar_pago_duplicado_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    p_dup = Pago(
        compra_id=compra.id,
        referencia_externa=f"DUP-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=compra.total,
        monto_pasarela=compra.total,
        estado="en_revision",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=15),
        fecha_pago=ahora,
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(p_dup)
    db.flush()
    db.add(Reembolso(pago_id=p_dup.id, cancelacion_id=None, motivo="pago_duplicado", valor=compra.total, estado="pendiente"))
    db.flush()

    resp = client.post(
        f"/api/v1/admin/pagos/{p_dup.id}/descartar",
        json={"observacion": "Intento descartar duplicado"},
        headers=_headers(admin),
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "PAGO_DUPLICADO_SOLO_REEMBOLSO"


def test_RV08_acciones_sobre_pago_no_en_revision_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    _, p_apr, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

    c2, _, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[1])
    p_pen = Pago(
        compra_id=c2.id,
        referencia_externa=f"PEN-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=c2.total,
        estado="pendiente",
        numero_intento=1,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    p_rec = Pago(
        compra_id=c2.id,
        referencia_externa=f"REC-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=c2.total,
        estado="rechazado",
        numero_intento=2,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add_all([p_pen, p_rec])
    db.flush()

    for p in (p_apr, p_pen, p_rec):
        for accion in ("validar", "descartar"):
            resp = client.post(
                f"/api/v1/admin/pagos/{p.id}/{accion}",
                json={"observacion": "No debería pasar"},
                headers=_headers(admin),
            )
            assert resp.status_code == 409
            assert resp.json()["codigo"] == "PAGO_NO_EN_REVISION"


def test_RV09_observacion_invalida_422_y_pago_inexistente_404(client, crear_usuario):
    admin = crear_usuario(rol="administrador")
    for body in ({}, {"observacion": "abc"}, {"observacion": "valido", "extra": 1}):
        assert (
            client.post("/api/v1/admin/pagos/1/validar", json=body, headers=_headers(admin)).status_code
            == 422
        )
    assert (
        client.post(
            "/api/v1/admin/pagos/99999999/validar",
            json={"observacion": "Observación válida"},
            headers=_headers(admin),
        ).status_code
        == 404
    )


def test_RV10_descartar_reembolsa_monto_pasarela_y_no_compra_total(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    admin = crear_usuario(rol="administrador")
    compra, _, _, pago = _crear_pago_en_revision_monto(
        db, ahora=ahora, monto_pasarela=Decimal(47300), activa=True,
    )
    assert compra.total == Decimal(50000)

    resp = client.post(
        f"/api/v1/admin/pagos/{pago.id}/descartar",
        json={"observacion": "El cliente transfirió 47300 en lugar de 50000"},
        headers=_headers(admin),
    )
    assert resp.status_code == 200
    reemb = db.get(Reembolso, resp.json()["reembolso_id"])
    assert reemb.valor == Decimal(47300)
