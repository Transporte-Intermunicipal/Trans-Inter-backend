from datetime import UTC, date, datetime, timedelta

from app.core.security import create_access_token
from app.models import ParametroSistema
from app.utils.fechas import fijar_reloj
from tests.factories import (
    crear_bus_con_sillas,
    crear_conductor,
    crear_documento_bus,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_AL01_incluye_ultimo_doc_bus_activo_y_licencia_conductor_activo(
    client, db, crear_usuario, reloj_fijo
):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db, placa="ALR001")
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=30))
    crear_documento_bus(db, bus, tipo="tarjeta_operacion", fecha_vencimiento=reloj_fijo + timedelta(days=31))

    cond = crear_conductor(db, nombre="Conductor Alerta", vencimiento_licencia=reloj_fijo + timedelta(days=15))
    crear_conductor(db, nombre="Conductor Ok", vencimiento_licencia=reloj_fijo + timedelta(days=60))

    res = client.get("/api/v1/admin/alertas/documentos", headers=headers)
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == 2
    assert {(i["origen"], i["entidad_id"], i["documento"]) for i in items} == {
        ("conductor", cond.id, "licencia"),
        ("bus", bus.id, "soat"),
    }


def test_AL02_no_incluye_documento_reemplazado_por_renovacion_vigente(
    client, db, crear_usuario, reloj_fijo
):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db, placa="ALR002")
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=5))
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=90))

    res = client.get("/api/v1/admin/alertas/documentos", headers=headers)
    assert res.status_code == 200
    assert res.json()["items"] == []


def test_AL03_no_incluye_buses_ni_conductores_no_activos(
    client, db, crear_usuario, reloj_fijo
):
    headers = _headers_rol(crear_usuario, "administrador")
    b_mant, _ = crear_bus_con_sillas(db, estado="mantenimiento")
    b_inac, _ = crear_bus_con_sillas(db, estado="inactivo")
    crear_documento_bus(db, b_mant, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=5))
    crear_documento_bus(db, b_inac, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=5))

    crear_conductor(db, estado="inactivo", vencimiento_licencia=reloj_fijo + timedelta(days=5))
    crear_conductor(db, estado="suspendido", vencimiento_licencia=reloj_fijo + timedelta(days=5))

    res = client.get("/api/v1/admin/alertas/documentos", headers=headers)
    assert res.status_code == 200
    assert res.json()["items"] == []


def test_AL04_incluye_vencidos_con_dias_negativos(
    client, db, crear_usuario, reloj_fijo
):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db, placa="ALR004")
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=reloj_fijo - timedelta(days=4))
    cond = crear_conductor(db, vencimiento_licencia=reloj_fijo - timedelta(days=2))

    res = client.get("/api/v1/admin/alertas/documentos", headers=headers)
    assert res.status_code == 200
    items = res.json()["items"]
    assert [(i["entidad_id"], i["dias_restantes"]) for i in items] == [
        (bus.id, -4),
        (cond.id, -2),
    ]


def test_AL05_filtro_origen_orden_y_paginacion(
    client, db, crear_usuario, reloj_fijo
):
    headers = _headers_rol(crear_usuario, "administrador")
    b1, _ = crear_bus_con_sillas(db, placa="B11111")
    b2, _ = crear_bus_con_sillas(db, placa="B22222")
    crear_documento_bus(db, b1, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=20))
    crear_documento_bus(db, b2, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=5))
    crear_conductor(db, vencimiento_licencia=reloj_fijo + timedelta(days=10))

    solo_buses = client.get(
        "/api/v1/admin/alertas/documentos",
        headers=headers,
        params={"origen": "bus", "pagina": 1, "tamano": 1},
    )
    assert solo_buses.status_code == 200
    body = solo_buses.json()
    assert body["total"] == 2
    assert len(body["items"]) == 1
    assert body["items"][0]["entidad_id"] == b2.id

    todas = client.get("/api/v1/admin/alertas/documentos", headers=headers).json()["items"]
    assert [i["dias_restantes"] for i in todas] == [5, 10, 20]


def test_AL06_permisos_alertas(client, crear_usuario):
    assert client.get("/api/v1/admin/alertas/documentos").status_code == 401
    assert (
        client.get(
            "/api/v1/admin/alertas/documentos",
            headers=_headers_rol(crear_usuario, "pasajero"),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/alertas/documentos",
            headers=_headers_rol(crear_usuario, "operador"),
        ).status_code
        == 403
    )


def test_AL07_cambio_par17_cambia_alertas(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db, placa="ALR007")
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=15))

    assert len(client.get("/api/v1/admin/alertas/documentos", headers=headers).json()["items"]) == 1

    db.get(ParametroSistema, "documentos_alerta_dias").valor = "10"
    db.flush()
    assert client.get("/api/v1/admin/alertas/documentos", headers=headers).json()["items"] == []


def test_AL08_reloj_2330_colombia_calcula_dias_con_fecha_bogota(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    # 04:30 UTC del 2027-01-01 equivale al 2026-12-31 23:30 en Colombia
    fijar_reloj(lambda: datetime(2027, 1, 1, 4, 30, tzinfo=UTC))
    try:
        bus, _ = crear_bus_con_sillas(db, placa="ALR008")
        crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=date(2027, 1, 5))

        res = client.get("/api/v1/admin/alertas/documentos", headers=headers)
        assert res.status_code == 200
        items = res.json()["items"]
        assert len(items) == 1
        assert items[0]["dias_restantes"] == 5
    finally:
        fijar_reloj(None)
