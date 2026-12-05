from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.security import create_access_token
from app.models import ParametroSistema
from app.services.vigencia import bus_documentos_vigentes
from tests.factories import crear_bus_con_sillas, crear_documento_bus


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_DB01_registrar_soat_y_tipo_invalido(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)

    res = client.post(
        f"/api/v1/admin/buses/{bus.id}/documentos",
        headers=headers,
        json={
            "tipo": "soat",
            "numero": "SOAT-001",
            "fecha_vencimiento": "2027-06-01",
        },
    )
    assert res.status_code == 201
    assert res.json()["vigente"] is True

    bad = client.post(
        f"/api/v1/admin/buses/{bus.id}/documentos",
        headers=headers,
        json={
            "tipo": "seguro_extra",
            "numero": "X-1",
            "fecha_vencimiento": "2027-06-01",
        },
    )
    assert bad.status_code == 422


def test_DB02_renovacion_conserva_historial_y_marca_ultimo(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)

    r1 = client.post(
        f"/api/v1/admin/buses/{bus.id}/documentos",
        headers=headers,
        json={"tipo": "soat", "numero": "SOAT-1", "fecha_vencimiento": "2027-01-10"},
    )
    r2 = client.post(
        f"/api/v1/admin/buses/{bus.id}/documentos",
        headers=headers,
        json={"tipo": "soat", "numero": "SOAT-2", "fecha_vencimiento": "2027-12-10"},
    )
    assert r1.status_code == 201 and r2.status_code == 201

    hist = client.get(f"/api/v1/admin/buses/{bus.id}/documentos", headers=headers).json()
    assert len(hist) == 2
    assert hist[0]["numero"] == "SOAT-2" and hist[0]["ultimo_de_su_tipo"] is True
    assert hist[1]["numero"] == "SOAT-1" and hist[1]["ultimo_de_su_tipo"] is False


def test_DB03_fecha_vencida_422_e_igual_a_hoy_201(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)

    ayer = (reloj_fijo - timedelta(days=1)).isoformat()
    hoy = reloj_fijo.isoformat()

    bad = client.post(
        f"/api/v1/admin/buses/{bus.id}/documentos",
        headers=headers,
        json={"tipo": "soat", "numero": "SOAT-V", "fecha_vencimiento": ayer},
    )
    assert bad.status_code == 422
    assert bad.json()["codigo"] == "DOCUMENTO_VENCIDO"

    ok = client.post(
        f"/api/v1/admin/buses/{bus.id}/documentos",
        headers=headers,
        json={"tipo": "soat", "numero": "SOAT-H", "fecha_vencimiento": hoy},
    )
    assert ok.status_code == 201


def test_DB04_documento_identico_duplicado_409(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)
    payload = {"tipo": "soat", "numero": "SOAT-DUP", "fecha_vencimiento": "2027-05-01"}

    assert client.post(f"/api/v1/admin/buses/{bus.id}/documentos", headers=headers, json=payload).status_code == 201
    dup = client.post(f"/api/v1/admin/buses/{bus.id}/documentos", headers=headers, json=payload)
    assert dup.status_code == 409
    assert dup.json()["codigo"] == "DOCUMENTO_DUPLICADO"


def test_DB05_historial_ordenado_filtrado_y_con_banderas(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)
    crear_documento_bus(db, bus, tipo="soat", numero="S-OLD", fecha_vencimiento=reloj_fijo - timedelta(days=5))
    crear_documento_bus(db, bus, tipo="soat", numero="S-NEW", fecha_vencimiento=reloj_fijo + timedelta(days=60))
    crear_documento_bus(db, bus, tipo="revision_tecnomecanica", numero="RTM-1", fecha_vencimiento=reloj_fijo + timedelta(days=10))

    res = client.get(
        f"/api/v1/admin/buses/{bus.id}/documentos",
        headers=headers,
        params={"tipo": "soat"},
    )
    assert res.status_code == 200
    items = res.json()
    assert [i["numero"] for i in items] == ["S-NEW", "S-OLD"]
    assert items[0]["vigente"] is True and items[0]["ultimo_de_su_tipo"] is True
    assert items[1]["vigente"] is False and items[1]["ultimo_de_su_tipo"] is False


def test_DB06_patch_documento_y_errores(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus1, _ = crear_bus_con_sillas(db)
    bus2, _ = crear_bus_con_sillas(db)
    doc1 = crear_documento_bus(db, bus1, tipo="soat", numero="S-1", fecha_vencimiento=reloj_fijo + timedelta(days=15))
    doc2 = crear_documento_bus(db, bus2, tipo="soat", numero="S-2", fecha_vencimiento=reloj_fijo + timedelta(days=15))

    ok = client.patch(
        f"/api/v1/admin/buses/{bus1.id}/documentos/{doc1.id}",
        headers=headers,
        json={"numero": "S-1-CORR", "fecha_vencimiento": (reloj_fijo + timedelta(days=90)).isoformat()},
    )
    assert ok.status_code == 200
    assert ok.json()["numero"] == "S-1-CORR"

    assert (
        client.patch(
            f"/api/v1/admin/buses/{bus1.id}/documentos/{doc1.id}",
            headers=headers,
            json={},
        ).status_code
        == 422
    )

    otro = client.patch(
        f"/api/v1/admin/buses/{bus1.id}/documentos/{doc2.id}",
        headers=headers,
        json={"numero": "X"},
    )
    assert otro.status_code == 404
    assert otro.json()["codigo"] == "DOCUMENTO_NO_ENCONTRADO"


def test_DB07_detalle_bus_muestra_los_4_estados_de_documento(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=60))
    crear_documento_bus(db, bus, tipo="revision_tecnomecanica", fecha_vencimiento=reloj_fijo + timedelta(days=10))
    crear_documento_bus(db, bus, tipo="tarjeta_operacion", fecha_vencimiento=reloj_fijo - timedelta(days=2))

    bus2, _ = crear_bus_con_sillas(db)

    d1 = client.get(f"/api/v1/admin/buses/{bus.id}", headers=headers).json()["documentos"]
    estados = {d["tipo"]: d["estado"] for d in d1}
    assert estados == {
        "soat": "vigente",
        "revision_tecnomecanica": "por_vencer",
        "tarjeta_operacion": "vencido",
    }

    d2 = client.get(f"/api/v1/admin/buses/{bus2.id}", headers=headers).json()["documentos"]
    assert all(d["estado"] == "sin_registro" for d in d2)


def test_DB08_bus_documentos_vigentes_funcion_reutilizable(db):
    bus, _ = crear_bus_con_sillas(db)
    hasta = datetime(2026, 12, 15, 18, 0, tzinfo=UTC)

    # Falta todo
    res0 = bus_documentos_vigentes(db, bus.id, hasta)
    assert res0.vigente is False
    assert {p.tipo for p in res0.problemas} == {
        "soat",
        "revision_tecnomecanica",
        "tarjeta_operacion",
    }

    # Viejo vencido + nuevo vigente en mismo día de hasta
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=date(2026, 11, 1))
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=date(2026, 12, 15))
    crear_documento_bus(db, bus, tipo="revision_tecnomecanica", fecha_vencimiento=date(2026, 12, 16))
    crear_documento_bus(db, bus, tipo="tarjeta_operacion", fecha_vencimiento=date(2026, 12, 14))

    res1 = bus_documentos_vigentes(db, bus.id, hasta)
    assert res1.vigente is False
    assert [(p.tipo, p.motivo) for p in res1.problemas] == [("tarjeta_operacion", "VENCIDO")]

    crear_documento_bus(db, bus, tipo="tarjeta_operacion", fecha_vencimiento=date(2026, 12, 15))
    res2 = bus_documentos_vigentes(db, bus.id, hasta)
    assert res2.vigente is True
    assert res2.problemas == []


def test_DB09_bus_documentos_vigentes_usa_fecha_colombia(db):
    bus, _ = crear_bus_con_sillas(db)
    for tipo in ("soat", "revision_tecnomecanica", "tarjeta_operacion"):
        crear_documento_bus(db, bus, tipo=tipo, fecha_vencimiento=date(2026, 12, 31))

    # 2027-01-01 04:30 UTC es 2026-12-31 23:30 en Colombia -> vigente
    res = bus_documentos_vigentes(db, bus.id, datetime(2027, 1, 1, 4, 30, tzinfo=UTC))
    assert res.vigente is True


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/admin/buses/1/documentos"),
        ("POST", "/api/v1/admin/buses/1/documentos"),
        ("PATCH", "/api/v1/admin/buses/1/documentos/1"),
    ],
)
def test_DB10_permisos_documentos_bus(client, crear_usuario, metodo, ruta):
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


def test_DB11_bus_inexistente_404(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    r1 = client.get("/api/v1/admin/buses/999999/documentos", headers=headers)
    r2 = client.post(
        "/api/v1/admin/buses/999999/documentos",
        headers=headers,
        json={"tipo": "soat", "numero": "S-1", "fecha_vencimiento": "2027-01-01"},
    )
    assert r1.status_code == 404 and r2.status_code == 404


def test_DB12_cambio_par17_afecta_estado_por_vencer(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)
    crear_documento_bus(db, bus, tipo="soat", fecha_vencimiento=reloj_fijo + timedelta(days=15))

    # Con PAR-17 = 30 -> por_vencer
    est1 = client.get(f"/api/v1/admin/buses/{bus.id}", headers=headers).json()["documentos"][0]["estado"]
    assert est1 == "por_vencer"

    # Con PAR-17 = 10 -> vigente
    db.get(ParametroSistema, "documentos_alerta_dias").valor = "10"
    db.flush()
    est2 = client.get(f"/api/v1/admin/buses/{bus.id}", headers=headers).json()["documentos"][0]["estado"]
    assert est2 == "vigente"
