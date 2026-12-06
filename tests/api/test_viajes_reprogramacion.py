from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.security import create_access_token
from app.models import ParametroSistema, ReprogramacionViaje
from app.utils.fechas import hoy_bogota
from tests.factories import (
    crear_bus_apto,
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_conductor,
    crear_documento_bus,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("POST", "/api/v1/admin/viajes/1/reprogramar"),
        ("GET", "/api/v1/admin/viajes/1/reprogramaciones"),
    ],
)
def test_VR01_permisos_reprogramar_e_historial(client, db, crear_usuario, metodo, ruta):
    assert client.request(metodo, ruta).status_code == 401
    assert (
        client.request(
            metodo,
            ruta,
            headers=_headers_rol(crear_usuario, "pasajero"),
        ).status_code
        == 403
    )
    assert (
        client.request(
            metodo,
            ruta,
            headers=_headers_rol(crear_usuario, "operador"),
        ).status_code
        == 403
    )

    if metodo == "GET":
        viaje, _ = crear_viaje(db)
        ok = client.get(
            f"/api/v1/admin/viajes/{viaje.id}/reprogramaciones",
            headers=_headers_rol(crear_usuario, "administrador"),
        )
        assert ok.status_code == 200


def test_VR02_reprogramar_cambio_mayor_igual_par18_habilita_reembolso(
    client,
    db,
    crear_usuario,
):
    admin = crear_usuario(rol="administrador")
    headers = {"Authorization": f"Bearer {create_access_token(admin, 30)}"}
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=120)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    salida_orig = datetime.now(UTC) + timedelta(days=2)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=salida_orig)

    salida_nueva = salida_orig + timedelta(minutes=45)
    resp = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": salida_nueva.isoformat(),
            "motivo": "Cierre vial en la vía nacional",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["diferencia_min"] == 45
    assert body["habilita_reembolso_cien"] is True
    assert datetime.fromisoformat(body["salida_programada"]) == salida_nueva
    assert datetime.fromisoformat(body["llegada_estimada"]) == salida_nueva + timedelta(minutes=120)
    assert datetime.fromisoformat(body["bloqueo_hasta"]) == salida_nueva + timedelta(minutes=150)
    assert len(body["reprogramaciones"]) == 1
    assert body["reprogramaciones"][0]["usuario_id"] == admin.id


def test_VR03_reprogramar_cambio_menor_par18_no_habilita_reembolso(
    client,
    db,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    salida_orig = datetime.now(UTC) + timedelta(days=2)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=salida_orig)

    resp = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": (salida_orig + timedelta(minutes=15)).isoformat(),
            "motivo": "Ajuste menor de salida",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["diferencia_min"] == 15
    assert body["habilita_reembolso_cien"] is False


def test_VR04_reprogramar_misma_salida_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    viaje, _ = crear_viaje(db)

    resp = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": viaje.salida_programada.isoformat(),
            "motivo": "Sin cambio real de hora",
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "HORARIO_INVALIDO"


def test_VR05_reprogramar_pasado_o_sin_motivo_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    viaje, _ = crear_viaje(db)

    pasado = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
            "motivo": "Motivo válido",
        },
        headers=headers,
    )
    assert pasado.status_code == 422

    sin_motivo = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={"salida_nueva": (datetime.now(UTC) + timedelta(days=3)).isoformat()},
        headers=headers,
    )
    assert sin_motivo.status_code == 422


@pytest.mark.parametrize("estado_inicial", ["en_curso", "finalizado", "cancelado"])
def test_VR06_reprogramar_estado_invalido_409(client, db, crear_usuario, estado_inicial):
    headers = _headers_rol(crear_usuario, "administrador")
    ahora = datetime.now(UTC)
    extras = {}
    if estado_inicial == "en_curso":
        extras["salida_real"] = ahora
    elif estado_inicial == "finalizado":
        extras["salida_real"] = ahora - timedelta(hours=2)
        extras["llegada_real"] = ahora
    elif estado_inicial == "cancelado":
        extras["motivo_cancelacion"] = "Motivo previo"
        extras["cancelado_por_id"] = crear_usuario(rol="administrador").id
        extras["cancelado_en"] = ahora

    viaje, _ = crear_viaje(db, estado=estado_inicial, **extras)
    resp = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": (ahora + timedelta(days=4)).isoformat(),
            "motivo": "Intento sobre estado no programado",
        },
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "VIAJE_ESTADO_INVALIDO"


def test_VR07_reprogramar_cruce_409_sin_guardar_historial(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta_12 = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=120)
    ruta_21 = crear_ruta(db, origen=t2, destino=t1, duracion_estimada_min=120)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)

    s1 = datetime.now(UTC) + timedelta(days=2)
    s2 = s1 + timedelta(hours=4)
    v1, _ = crear_viaje(db, ruta=ruta_12, bus=bus, salida_programada=s1)
    crear_viaje(db, ruta=ruta_21, bus=bus, salida_programada=s2)

    resp = client.post(
        f"/api/v1/admin/viajes/{v1.id}/reprogramar",
        json={
            "salida_nueva": (s2 - timedelta(minutes=30)).isoformat(),
            "motivo": "Provoca cruce con siguiente viaje",
        },
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "CRUCE_HORARIO_BUS"

    total_hist = db.scalar(
        select(func.count(ReprogramacionViaje.id)).where(
            ReprogramacionViaje.viaje_id == v1.id
        )
    )
    assert total_hist == 0


def test_VR08_reprogramar_vence_documentos_o_licencia_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1)
    venc = hoy_bogota() + timedelta(days=5)
    for tipo in ("soat", "revision_tecnomecanica", "tarjeta_operacion"):
        crear_documento_bus(db, bus=bus, tipo=tipo, fecha_vencimiento=venc)
    cond = crear_conductor(db, vencimiento_licencia=venc)

    v1, _ = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        conductor=cond,
        salida_programada=datetime.now(UTC) + timedelta(days=2),
    )

    resp = client.post(
        f"/api/v1/admin/viajes/{v1.id}/reprogramar",
        json={
            "salida_nueva": (datetime.now(UTC) + timedelta(days=8)).isoformat(),
            "motivo": "Posterior al vencimiento de documentos",
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "BUS_DOCUMENTOS_NO_VIGENTES"


def test_VR09_reprogramar_excede_par16_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta_prev = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=420)
    ruta_obj = crear_ruta(db, origen=t2, destino=t1, duracion_estimada_min=240)
    bus1, _ = crear_bus_apto(db, terminal_actual=t1)
    bus2, _ = crear_bus_apto(db, terminal_actual=t2)
    cond = crear_conductor(db)

    base = datetime.now(UTC) + timedelta(days=2)
    crear_viaje(db, ruta=ruta_prev, bus=bus1, conductor=cond, salida_programada=base)
    v_obj, _ = crear_viaje(
        db,
        ruta=ruta_obj,
        bus=bus2,
        conductor=cond,
        salida_programada=base + timedelta(days=2),
    )

    param = db.get(ParametroSistema, "conduccion_max_horas_24h")
    param.valor = "10"
    db.flush()

    resp = client.post(
        f"/api/v1/admin/viajes/{v_obj.id}/reprogramar",
        json={
            "salida_nueva": (base + timedelta(hours=9)).isoformat(),
            "motivo": "Supera 10h en 24h",
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "HORAS_CONDUCCION_EXCEDIDAS"


def test_VR10_reprogramar_con_tiquetes_emitidos_los_conserva(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    salida_orig = datetime.now(UTC) + timedelta(days=2)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=salida_orig)
    _, _, tiquete = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

    resp = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": (salida_orig + timedelta(minutes=60)).isoformat(),
            "motivo": "Desvío por mantenimiento vial",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    db.refresh(tiquete)
    assert tiquete.estado == "emitido"


def test_VR11_historial_reprogramaciones_ordenado_desc(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    s0 = datetime.now(UTC) + timedelta(days=2)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=s0)

    r1 = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": (s0 + timedelta(hours=1)).isoformat(),
            "motivo": "Primer ajuste",
        },
        headers=headers,
    )
    assert r1.status_code == 200

    r2 = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": (s0 + timedelta(hours=2)).isoformat(),
            "motivo": "Segundo ajuste",
        },
        headers=headers,
    )
    assert r2.status_code == 200

    hist = client.get(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramaciones",
        headers=headers,
    )
    assert hist.status_code == 200
    motivos = [item["motivo"] for item in hist.json()]
    assert motivos == ["Segundo ajuste", "Primer ajuste"]


def test_VR12_cambio_par18_afecta_inmediatamente(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    s0 = datetime.now(UTC) + timedelta(days=2)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=s0)

    param = db.get(ParametroSistema, "reprogramacion_umbral_min")
    param.valor = "10"
    db.flush()

    resp = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/reprogramar",
        json={
            "salida_nueva": (s0 + timedelta(minutes=15)).isoformat(),
            "motivo": "Supera nuevo umbral de 10 min",
        },
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["habilita_reembolso_cien"] is True
