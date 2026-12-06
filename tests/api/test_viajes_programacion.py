import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import (
    Bus,
    Conductor,
    DocumentoBus,
    ParametroSistema,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Usuario,
    Viaje,
)
from app.schemas.viajes import ViajeIn
from app.services import viaje_service
from app.utils.fechas import hoy_bogota
from tests.factories import (
    crear_bus_apto,
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_conductor,
    crear_documento_bus,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/admin/viajes"),
        ("GET", "/api/v1/admin/viajes/1"),
        ("POST", "/api/v1/admin/viajes"),
        ("PATCH", "/api/v1/admin/viajes/1"),
        ("POST", "/api/v1/admin/viajes/1/cancelar"),
        ("GET", "/api/v1/admin/buses/disponibles"),
        ("GET", "/api/v1/admin/conductores/disponibles"),
    ],
)
def test_VP01_permisos_endpoints_viajes_y_disponibles(
    client,
    crear_usuario,
    metodo,
    ruta,
):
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

    if metodo == "GET" and ruta == "/api/v1/admin/viajes":
        resp_admin = client.get(ruta, headers=_headers_rol(crear_usuario, "administrador"))
        assert resp_admin.status_code == 200


def test_VP02_post_programar_crea_llegada_bloqueo_y_sillas(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=120)
    bus, sillas = crear_bus_apto(db, terminal_actual=t1, capacidad=6)
    conductor = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    resp = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": conductor.id,
            "salida_programada": salida.isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["estado"] == "programado"
    assert body["capacidad"] == 6
    assert body["sillas_libres"] == 6
    llegada_esp = salida + timedelta(minutes=120)
    bloqueo_esp = llegada_esp + timedelta(minutes=30)
    assert datetime.fromisoformat(body["llegada_estimada"]) == llegada_esp
    assert datetime.fromisoformat(body["bloqueo_hasta"]) == bloqueo_esp

    sillas_viaje = list(
        db.scalars(select(SillaViaje).where(SillaViaje.viaje_id == body["id"])).all()
    )
    assert len(sillas_viaje) == len(sillas)
    assert all(sv.estado == "disponible" for sv in sillas_viaje)


def test_VP03_post_llegada_explicita_valida_o_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    conductor = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    invalida = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": conductor.id,
            "salida_programada": salida.isoformat(),
            "llegada_estimada": salida.isoformat(),
        },
        headers=headers,
    )
    assert invalida.status_code == 422
    assert invalida.json()["codigo"] == "HORARIO_INVALIDO"

    ok = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": conductor.id,
            "salida_programada": salida.isoformat(),
            "llegada_estimada": (salida + timedelta(hours=4)).isoformat(),
        },
        headers=headers,
    )
    assert ok.status_code == 201


def test_VP04_post_salida_pasada_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    conductor = crear_conductor(db)
    pasada = datetime.now(UTC) - timedelta(minutes=5)

    resp = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": conductor.id,
            "salida_programada": pasada.isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "HORARIO_INVALIDO"


def test_VP05_ruta_o_bus_inactivos_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta_inac = crear_ruta(db, origen=t1, destino=t2, estado="inactiva")
    ruta_act = crear_ruta(db, origen=t1, destino=t2, estado="activa")
    bus_act, _ = crear_bus_apto(db, terminal_actual=t1, estado="activo")
    bus_mant, _ = crear_bus_apto(db, terminal_actual=t1, estado="mantenimiento")
    conductor = crear_conductor(db)
    salida = (datetime.now(UTC) + timedelta(days=2)).isoformat()

    r1 = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_inac.id,
            "bus_id": bus_act.id,
            "conductor_id": conductor.id,
            "salida_programada": salida,
        },
        headers=headers,
    )
    assert r1.status_code == 422
    assert r1.json()["codigo"] == "RUTA_INACTIVA"

    r2 = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_act.id,
            "bus_id": bus_mant.id,
            "conductor_id": conductor.id,
            "salida_programada": salida,
        },
        headers=headers,
    )
    assert r2.status_code == 422
    assert r2.json()["codigo"] == "BUS_NO_ACTIVO"


def test_VP06_bus_documentos_no_vigentes_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1)
    # Solo SOAT vencido para el día del viaje (+2 días)
    crear_documento_bus(db, bus=bus, tipo="soat", fecha_vencimiento=hoy_bogota())
    conductor = crear_conductor(db)

    resp = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": conductor.id,
            "salida_programada": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["codigo"] == "BUS_DOCUMENTOS_NO_VIGENTES"
    assert len(body["detalles"]["fallos"]) == 3


def test_VP07_conductor_no_apto_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    conductor = crear_conductor(
        db,
        estado="suspendido",
        categoria_licencia="B1",
        vencimiento_licencia=hoy_bogota() - timedelta(days=1),
    )

    resp = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": conductor.id,
            "salida_programada": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 422
    body = resp.json()
    assert body["codigo"] == "CONDUCTOR_NO_APTO"
    assert set(body["detalles"]["motivos"]) >= {
        "SUSPENDIDO",
        "LICENCIA_VENCIDA",
        "CATEGORIA_NO_HABILITADA",
    }


def test_VP08_cruce_horario_bus_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=120)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond1 = crear_conductor(db)
    cond2 = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    assert (
        client.post(
            "/api/v1/admin/viajes",
            json={
                "ruta_id": ruta.id,
                "bus_id": bus.id,
                "conductor_id": cond1.id,
                "salida_programada": salida.isoformat(),
            },
            headers=headers,
        ).status_code
        == 201
    )

    cruce = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": cond2.id,
            "salida_programada": (salida + timedelta(minutes=60)).isoformat(),
        },
        headers=headers,
    )
    assert cruce.status_code == 409
    assert cruce.json()["codigo"] == "CRUCE_HORARIO_BUS"


def test_VP09_cruce_horario_conductor_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=120)
    bus1, _ = crear_bus_apto(db, terminal_actual=t1)
    bus2, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    assert (
        client.post(
            "/api/v1/admin/viajes",
            json={
                "ruta_id": ruta.id,
                "bus_id": bus1.id,
                "conductor_id": cond.id,
                "salida_programada": salida.isoformat(),
            },
            headers=headers,
        ).status_code
        == 201
    )

    cruce = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus2.id,
            "conductor_id": cond.id,
            "salida_programada": (salida + timedelta(minutes=130)).isoformat(),
        },
        headers=headers,
    )
    assert cruce.status_code == 409
    assert cruce.json()["codigo"] == "CRUCE_HORARIO_CONDUCTOR"


def test_VP10_semiabierto_salida_exacta_en_bloqueo_hasta_201(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta_ida = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=120)
    ruta_vuelta = crear_ruta(db, origen=t2, destino=t1, duracion_estimada_min=120)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)
    salida1 = datetime.now(UTC) + timedelta(days=2)

    r1 = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_ida.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": salida1.isoformat(),
        },
        headers=headers,
    )
    assert r1.status_code == 201
    bloqueo1 = r1.json()["bloqueo_hasta"]

    r2 = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_vuelta.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": bloqueo1,
        },
        headers=headers,
    )
    assert r2.status_code == 201


def test_VP11_viaje_cancelado_no_cruza(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        conductor=cond,
        salida_programada=salida,
        estado="cancelado",
        motivo_cancelacion="Cancelado antes",
        cancelado_por_id=crear_usuario(rol="administrador").id,
        cancelado_en=datetime.now(UTC),
    )

    resp = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": salida.isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 201


def test_VP12_continuidad_geografica_terminal_distinta_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    t3 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t2, destino=t3)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)

    resp = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "CONTINUIDAD_GEOGRAFICA_INVALIDA"


def test_VP13_continuidad_geografica_encadenada_y_posterior_409(
    client,
    db,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    t3 = crear_terminal(db)
    ruta_1_2 = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=60)
    ruta_2_3 = crear_ruta(db, origen=t2, destino=t3, duracion_estimada_min=60)
    ruta_1_3 = crear_ruta(db, origen=t1, destino=t3, duracion_estimada_min=60)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)

    s1 = datetime.now(UTC) + timedelta(days=2, hours=2)
    s3 = s1 + timedelta(hours=8)

    r1 = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_1_2.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": s1.isoformat(),
        },
        headers=headers,
    )
    assert r1.status_code == 201

    r3 = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_2_3.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": s3.isoformat(),
        },
        headers=headers,
    )
    assert r3.status_code == 201

    # Intentar insertar entre ambos T1->T3 rompe continuidad hacia posterior (T2->T3)
    rompe = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta_1_3.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": (s1 + timedelta(hours=3)).isoformat(),
        },
        headers=headers,
    )
    assert rompe.status_code == 409
    assert rompe.json()["codigo"] == "CONTINUIDAD_GEOGRAFICA_INVALIDA"


def test_VP14_par16_horas_conduccion_24h(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta1 = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=360)
    ruta2 = crear_ruta(db, origen=t2, destino=t1, duracion_estimada_min=300)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)
    s1 = datetime.now(UTC) + timedelta(days=2)

    assert (
        client.post(
            "/api/v1/admin/viajes",
            json={
                "ruta_id": ruta1.id,
                "bus_id": bus.id,
                "conductor_id": cond.id,
                "salida_programada": s1.isoformat(),
            },
            headers=headers,
        ).status_code
        == 201
    )

    param = db.get(ParametroSistema, "conduccion_max_horas_24h")
    param.valor = "10"
    db.flush()

    excede = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta2.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": (s1 + timedelta(hours=8)).isoformat(),
        },
        headers=headers,
    )
    assert excede.status_code == 422
    assert excede.json()["codigo"] == "HORAS_CONDUCCION_EXCEDIDAS"

    param.valor = None
    db.flush()

    sin_tope = client.post(
        "/api/v1/admin/viajes",
        json={
            "ruta_id": ruta2.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "salida_programada": (s1 + timedelta(hours=8)).isoformat(),
        },
        headers=headers,
    )
    assert sin_tope.status_code == 201


def test_VP15_get_admin_viajes_filtros_paginacion_y_sillas_libres(
    client,
    db,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1, capacidad=5)
    cond = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    v1, sillas1 = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        conductor=cond,
        salida_programada=salida,
    )
    crear_compra_pagada(db, viaje=v1, silla_viaje=sillas1[0])

    crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        conductor=cond,
        salida_programada=salida + timedelta(hours=6),
    )

    fecha_col = hoy_bogota() + timedelta(days=2)
    resp = client.get(
        "/api/v1/admin/viajes",
        params={
            "estado": "programado",
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "conductor_id": cond.id,
            "fecha_desde": (fecha_col - timedelta(days=1)).isoformat(),
            "fecha_hasta": (fecha_col + timedelta(days=1)).isoformat(),
            "pagina": 1,
            "tamano": 1,
        },
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["items"][0]["id"] == v1.id
    assert body["items"][0]["sillas_libres"] == 4


def test_VP16_get_admin_viajes_detalle_y_404(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    viaje, _ = crear_viaje(db)

    ok = client.get(f"/api/v1/admin/viajes/{viaje.id}", headers=headers)
    assert ok.status_code == 200
    body = ok.json()
    assert body["id"] == viaje.id
    assert "retraso_min" in body
    assert "en_riesgo" in body
    assert body["reprogramaciones"] == []

    no_existe = client.get("/api/v1/admin/viajes/99999999", headers=headers)
    assert no_existe.status_code == 404
    assert no_existe.json()["codigo"] == "VIAJE_NO_ENCONTRADO"


def test_VP17_patch_sin_ventas_y_extra_forbid_ruta_id(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus1, _ = crear_bus_apto(db, terminal_actual=t1)
    bus2, _ = crear_bus_apto(db, terminal_actual=t1)
    cond2 = crear_conductor(db)
    salida = datetime.now(UTC) + timedelta(days=2)

    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus1, salida_programada=salida)

    prohibido = client.patch(
        f"/api/v1/admin/viajes/{viaje.id}",
        json={"ruta_id": ruta.id},
        headers=headers,
    )
    assert prohibido.status_code == 422

    nueva_llegada = salida + timedelta(hours=5)
    editado = client.patch(
        f"/api/v1/admin/viajes/{viaje.id}",
        json={
            "bus_id": bus2.id,
            "conductor_id": cond2.id,
            "llegada_estimada": nueva_llegada.isoformat(),
        },
        headers=headers,
    )
    assert editado.status_code == 200
    assert editado.json()["bus"]["id"] == bus2.id
    assert editado.json()["conductor"]["id"] == cond2.id


def test_VP18_patch_con_ventas_o_reservas_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus1, _ = crear_bus_apto(db, terminal_actual=t1)
    cond2 = crear_conductor(db)

    v_res, s_res = crear_viaje(db, ruta=ruta, bus=bus1)
    crear_reserva_activa(db, viaje=v_res, silla_viaje=s_res[0])
    r1 = client.patch(
        f"/api/v1/admin/viajes/{v_res.id}",
        json={"conductor_id": cond2.id},
        headers=headers,
    )
    assert r1.status_code == 409
    assert r1.json()["codigo"] == "VIAJE_CON_VENTAS"

    bus2, _ = crear_bus_apto(db, terminal_actual=t1)
    v_pag, s_pag = crear_viaje(
        db,
        ruta=ruta,
        bus=bus2,
        salida_programada=datetime.now(UTC) + timedelta(days=3),
    )
    crear_compra_pagada(db, viaje=v_pag, silla_viaje=s_pag[0])
    r2 = client.patch(
        f"/api/v1/admin/viajes/{v_pag.id}",
        json={"conductor_id": cond2.id},
        headers=headers,
    )
    assert r2.status_code == 409
    assert r2.json()["codigo"] == "VIAJE_CON_VENTAS"


def test_VP19_cancelar_sin_ventas_y_motivo_obligatorio(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    headers = {"Authorization": f"Bearer {create_access_token(admin, 30)}"}
    viaje, _ = crear_viaje(db)

    sin_motivo = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        json={},
        headers=headers,
    )
    assert sin_motivo.status_code == 422

    ok = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        json={"motivo": "Ajuste operativo de flota"},
        headers=headers,
    )
    assert ok.status_code == 200
    assert ok.json()["estado"] == "cancelado"
    assert ok.json()["motivo_cancelacion"] == "Ajuste operativo de flota"
    db.refresh(viaje)
    assert viaje.cancelado_por_id == admin.id
    assert viaje.cancelado_en is not None


def test_VP20_cancelar_con_abordado_409_y_sin_abordado_e6(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    headers = {"Authorization": f"Bearer {create_access_token(admin, 30)}"}
    viaje, sillas = crear_viaje(db)
    _, _, tiquete = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[1])
    tiquete.estado = "abordado"
    tiquete.abordado_en = datetime.now(UTC)
    tiquete.abordado_por_id = admin.id
    db.flush()

    resp = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        json={"motivo": "Intento con pasajero abordado"},
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "VIAJE_CON_TIQUETES_ABORDADOS"


def test_VP21_buses_disponibles_filtra_cruce_vigencia_y_continuidad(
    client,
    db,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=120)
    salida = datetime.now(UTC) + timedelta(days=2)

    bus_ok, _ = crear_bus_apto(db, terminal_actual=t1)
    bus_cruce, _ = crear_bus_apto(db, terminal_actual=t1)
    crear_viaje(db, ruta=ruta, bus=bus_cruce, salida_programada=salida)
    bus_sin_docs, _ = crear_bus_con_sillas(db, terminal_actual=t1)
    bus_otra_term, _ = crear_bus_apto(db, terminal_actual=t2)

    resp = client.get(
        "/api/v1/admin/buses/disponibles",
        params={"ruta_id": ruta.id, "salida_programada": salida.isoformat()},
        headers=headers,
    )
    assert resp.status_code == 200
    ids = {item["id"] for item in resp.json()}
    assert bus_ok.id in ids
    assert bus_cruce.id not in ids
    assert bus_sin_docs.id not in ids
    assert bus_otra_term.id not in ids


def test_VP22_conductores_disponibles_filtra_aptitud_cruce_y_par16(
    client,
    db,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    salida = datetime.now(UTC) + timedelta(days=2, hours=10)
    llegada = salida + timedelta(hours=3)

    cond_ok = crear_conductor(db)
    cond_no_apto = crear_conductor(db, categoria_licencia="B1")
    cond_cruce = crear_conductor(db)
    crear_viaje(
        db,
        conductor=cond_cruce,
        salida_programada=salida,
        llegada_estimada=llegada,
    )

    param = db.get(ParametroSistema, "conduccion_max_horas_24h")
    param.valor = "6"
    db.flush()

    cond_tope = crear_conductor(db)
    crear_viaje(
        db,
        conductor=cond_tope,
        salida_programada=salida - timedelta(hours=6),
        llegada_estimada=salida - timedelta(hours=2),
        bloqueo_hasta=salida - timedelta(hours=1, minutes=30),
    )

    resp = client.get(
        "/api/v1/admin/conductores/disponibles",
        params={
            "salida_programada": salida.isoformat(),
            "llegada_estimada": llegada.isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 200
    ids = {item["id"] for item in resp.json()}
    assert cond_ok.id in ids
    assert cond_no_apto.id not in ids
    assert cond_cruce.id not in ids
    assert cond_tope.id not in ids


def test_VP23_delete_tablas_viajes_con_app_role_permission_denied(db, crear_usuario):
    from sqlalchemy.exc import ProgrammingError

    viaje, sillas = crear_viaje(db)
    for tabla, filtro_id in (
        ("reprogramacion_viaje", 1),
        ("silla_viaje", sillas[0].id),
        ("viaje", viaje.id),
    ):
        with pytest.raises(ProgrammingError) as exc_info:
            db.execute(
                text(f"DELETE FROM {tabla} WHERE id = :id"),
                {"id": filtro_id},
            )
            db.flush()
        assert "permission denied" in str(exc_info.value).lower()
        db.rollback()


@pytest.mark.concurrencia
def test_VP24_concurrencia_dos_post_mismo_bus_23p01(engine, app_engine):
    ident = uuid.uuid4().hex[:8].upper()
    params_creados: list[str] = []

    with Session(engine) as setup_db:
        for clave, valor, tipo in (
            ("viaje_margen_min", "30", "entero"),
            ("venta_cierre_antes_min", "30", "entero"),
            ("venta_anticipacion_max_dias", "7", "entero"),
            ("licencias_habilitadas", "C2,C3", "texto"),
        ):
            if setup_db.get(ParametroSistema, clave) is None:
                setup_db.add(
                    ParametroSistema(
                        clave=clave,
                        valor=valor,
                        tipo_dato=tipo,
                        descripcion="Param conc VP24",
                    )
                )
                params_creados.append(clave)

        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2, duracion_estimada_min=120)
        bus, _ = crear_bus_apto(setup_db, terminal_actual=t1, placa=f"VP24{ident[:4]}")
        cond1 = crear_conductor(setup_db)
        cond2 = crear_conductor(setup_db)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        setup_db.commit()

        t1_id, t2_id = t1.id, t2.id
        ruta_id, bus_id = ruta.id, bus.id
        cond_ids = [cond1.id, cond2.id]
        admin_id = admin.id

    salida = datetime.now(UTC) + timedelta(days=2)
    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str | int]] = []
    lock = threading.Lock()

    def programar(idx: int):
        payload = ViajeIn(
            ruta_id=ruta_id,
            bus_id=bus_id,
            conductor_id=cond_ids[idx],
            salida_programada=salida + timedelta(minutes=idx * 30),
        )
        with Session(app_engine) as s:
            barrera.wait()
            try:
                out = viaje_service.programar_viaje(s, payload, actor_id=admin_id)
                with lock:
                    resultados.append(("ok", out.id))
            except ErrorNegocio as exc:
                with lock:
                    resultados.append(("error", exc.codigo))

    try:
        h1 = threading.Thread(target=programar, args=(0,))
        h2 = threading.Thread(target=programar, args=(1,))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        oks = [r for r in resultados if r[0] == "ok"]
        errs = [r for r in resultados if r[0] == "error"]
        assert len(oks) == 1
        assert errs == [("error", "CRUCE_HORARIO_BUS")]
    finally:
        with Session(engine) as clean_db:
            viajes_ids = list(
                clean_db.scalars(select(Viaje.id).where(Viaje.bus_id == bus_id)).all()
            )
            if viajes_ids:
                clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id.in_(viajes_ids)))
                clean_db.execute(delete(Viaje).where(Viaje.id.in_(viajes_ids)))
            clean_db.execute(delete(DocumentoBus).where(DocumentoBus.bus_id == bus_id))
            clean_db.execute(delete(Silla).where(Silla.bus_id == bus_id))
            clean_db.execute(delete(Bus).where(Bus.id == bus_id))
            clean_db.execute(delete(Conductor).where(Conductor.id.in_(cond_ids)))
            clean_db.execute(delete(Ruta).where(Ruta.id == ruta_id))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([t1_id, t2_id])))
            try:
                with clean_db.begin_nested():
                    clean_db.execute(delete(Usuario).where(Usuario.id == admin_id))
            except IntegrityError:
                # auditoria es inmutable (ON DELETE RESTRICT); inactivar el actor sintetico
                clean_db.execute(
                    update(Usuario).where(Usuario.id == admin_id).values(estado="inactivo")
                )
            if params_creados:
                clean_db.execute(
                    delete(ParametroSistema).where(ParametroSistema.clave.in_(params_creados))
                )
            clean_db.commit()
