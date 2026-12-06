from datetime import UTC, datetime, timedelta

from app.core.security import create_access_token
from tests.factories import (
    crear_bus_apto,
    crear_compra_pagada,
    crear_conductor,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers_admin(crear_usuario):
    admin = crear_usuario(rol="administrador")
    return admin, {"Authorization": f"Bearer {create_access_token(admin, 30)}"}


def test_RD01_desactivar_ruta_cancela_viajes_futuros_sin_ventas(client, db, crear_usuario):
    admin, headers = _headers_admin(crear_usuario)
    ruta = crear_ruta(db, estado="activa")
    ahora = datetime.now(UTC)
    v1, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(days=1))
    v2, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(days=2))

    resp = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        json={"estado": "inactiva"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["estado"] == "inactiva"

    for viaje in (v1, v2):
        db.refresh(viaje)
        assert viaje.estado == "cancelado"
        assert viaje.motivo_cancelacion == "Ruta desactivada"
        assert viaje.cancelado_por_id == admin.id
        assert viaje.cancelado_en is not None


def test_RD02_desactivar_ruta_con_tiquete_emitido_409_no_cancela_ninguno(
    client,
    db,
    crear_usuario,
):
    _, headers = _headers_admin(crear_usuario)
    ruta = crear_ruta(db, estado="activa")
    ahora = datetime.now(UTC)
    v_sin_venta, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(days=1))
    v_con_venta, sillas = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(days=2))
    crear_compra_pagada(db, viaje=v_con_venta, silla_viaje=sillas[0])

    resp = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        json={"estado": "inactiva"},
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "RUTA_CON_VIAJES_FUTUROS"

    db.refresh(v_sin_venta)
    db.refresh(v_con_venta)
    db.refresh(ruta)
    assert v_sin_venta.estado == "programado"
    assert v_con_venta.estado == "programado"
    assert ruta.estado == "activa"


def test_RD03_desactivar_ruta_con_reserva_activa_409(client, db, crear_usuario):
    _, headers = _headers_admin(crear_usuario)
    ruta = crear_ruta(db, estado="activa")
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=1))
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0])

    resp = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        json={"estado": "inactiva"},
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "RUTA_CON_VIAJES_FUTUROS"
    assert resp.json()["detalles"]["con_reservas_activas"] == 1


def test_RD04_viajes_finalizado_o_cancelado_no_impiden_desactivar(client, db, crear_usuario):
    admin, headers = _headers_admin(crear_usuario)
    ruta = crear_ruta(db, estado="activa")
    ahora = datetime.now(UTC)

    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=ahora - timedelta(days=2),
        llegada_estimada=ahora - timedelta(days=2) + timedelta(hours=2),
        bloqueo_hasta=ahora - timedelta(days=2) + timedelta(hours=2, minutes=30),
        estado="finalizado",
        salida_real=ahora - timedelta(days=2),
        llegada_real=ahora - timedelta(days=2) + timedelta(hours=2),
    )
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=ahora + timedelta(days=2),
        estado="cancelado",
        motivo_cancelacion="Ya cancelado",
        cancelado_por_id=admin.id,
        cancelado_en=ahora,
    )

    resp = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        json={"estado": "inactiva"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["estado"] == "inactiva"


def test_RD05_viaje_en_curso_queda_intacto_y_futuros_sin_ventas_se_cancelan(
    client,
    db,
    crear_usuario,
):
    _, headers = _headers_admin(crear_usuario)
    ruta = crear_ruta(db, estado="activa")
    ahora = datetime.now(UTC)

    v_curso, _ = crear_viaje(
        db,
        ruta=ruta,
        salida_programada=ahora - timedelta(minutes=15),
        llegada_estimada=ahora + timedelta(hours=2),
        bloqueo_hasta=ahora + timedelta(hours=2, minutes=30),
        estado="en_curso",
        salida_real=ahora - timedelta(minutes=15),
    )
    v_futuro, _ = crear_viaje(
        db,
        ruta=ruta,
        salida_programada=ahora + timedelta(days=2),
    )

    resp = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        json={"estado": "inactiva"},
        headers=headers,
    )
    assert resp.status_code == 200

    db.refresh(v_curso)
    db.refresh(v_futuro)
    assert v_curso.estado == "en_curso"
    assert v_futuro.estado == "cancelado"


def test_RD06_tras_cancelar_viajes_por_ruta_bus_queda_libre_de_cruces(
    client,
    db,
    crear_usuario,
):
    _, headers = _headers_admin(crear_usuario)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    t3 = crear_terminal(db)
    ruta_cerrar = crear_ruta(db, origen=t1, destino=t2, estado="activa")
    ruta_nueva = crear_ruta(db, origen=t1, destino=t3, estado="activa")
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    crear_viaje(db, ruta=ruta_cerrar, bus=bus, conductor=cond, salida_programada=salida)

    assert (
        client.patch(
            f"/api/v1/admin/rutas/{ruta_cerrar.id}/estado",
            json={"estado": "inactiva"},
            headers=headers,
        ).status_code
        == 200
    )

    reprogramado = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_nueva.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": salida.isoformat(),
        },
        headers=headers,
    )
    assert reprogramado.status_code == 201
