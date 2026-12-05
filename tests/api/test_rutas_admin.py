import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import Ruta, Terminal
from app.schemas.catalogo import RutaIn
from app.services import ruta_service
from app.services.terminal_service import cambiar_estado_terminal
from tests.factories import (
    crear_compra_pagada,
    crear_parada,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_RA01_permisos_admin_rutas(client, crear_usuario):
    assert client.get("/api/v1/admin/rutas").status_code == 401
    assert (
        client.get(
            "/api/v1/admin/rutas",
            headers=_headers_rol(crear_usuario, "pasajero"),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/rutas",
            headers=_headers_rol(crear_usuario, "operador"),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/rutas",
            headers=_headers_rol(crear_usuario, "administrador"),
        ).status_code
        == 200
    )


def test_RA02_crear_ruta_valida(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t1.id,
            "terminal_destino_id": t2.id,
            "distancia_km": 450.5,
            "duracion_estimada_min": 720,
            "precio": 90000,
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert body["estado"] == "activa"
    assert body["precio"] == 90000
    assert body["total_paradas"] == 0


def test_RA03_origen_igual_destino_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t = crear_terminal(db)

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t.id,
            "terminal_destino_id": t.id,
            "distancia_km": 100,
            "duracion_estimada_min": 120,
            "precio": 30000,
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "RUTA_TERMINAL_IGUAL"


def test_RA04_terminal_inactiva_al_crear_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db, estado="activa")
    t2 = crear_terminal(db, estado="inactiva")

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t1.id,
            "terminal_destino_id": t2.id,
            "distancia_km": 100,
            "duracion_estimada_min": 120,
            "precio": 30000,
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "TERMINAL_INACTIVA"


def test_RA05_terminal_inexistente_al_crear_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t1.id,
            "terminal_destino_id": 999999,
            "distancia_km": 100,
            "duracion_estimada_min": 120,
            "precio": 30000,
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "TERMINAL_NO_ENCONTRADA"


def test_RA06_ruta_activa_duplicada_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    crear_ruta(db, origen=t1, destino=t2, estado="activa")

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t1.id,
            "terminal_destino_id": t2.id,
            "distancia_km": 100,
            "duracion_estimada_min": 120,
            "precio": 30000,
        },
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "RUTA_DUPLICADA"


def test_RA07_ruta_anterior_inactiva_permite_crear_nueva_activa(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    crear_ruta(db, origen=t1, destino=t2, estado="inactiva")

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t1.id,
            "terminal_destino_id": t2.id,
            "distancia_km": 110,
            "duracion_estimada_min": 130,
            "precio": 35000,
        },
    )
    assert res.status_code == 201


def test_RA08_crear_ruta_inversa_b_a_cuando_existe_a_b(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    crear_ruta(db, origen=t1, destino=t2, estado="activa")

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t2.id,
            "terminal_destino_id": t1.id,
            "distancia_km": 100,
            "duracion_estimada_min": 120,
            "precio": 30000,
        },
    )
    assert res.status_code == 201


def test_RA09_valores_no_positivos_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)

    for campo in ("distancia_km", "duracion_estimada_min", "precio"):
        for malo in (0, -5):
            payload = {
                "terminal_origen_id": t1.id,
                "terminal_destino_id": t2.id,
                "distancia_km": 100,
                "duracion_estimada_min": 120,
                "precio": 30000,
            }
            payload[campo] = malo
            res = client.post("/api/v1/admin/rutas", headers=headers, json=payload)
            assert res.status_code == 422


def test_RA10_precio_con_decimales_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)

    res = client.post(
        "/api/v1/admin/rutas",
        headers=headers,
        json={
            "terminal_origen_id": t1.id,
            "terminal_destino_id": t2.id,
            "distancia_km": 100,
            "duracion_estimada_min": 120,
            "precio": 50000.5,
        },
    )
    assert res.status_code == 422


def test_RA11_patch_cambia_campos_y_rechaza_origen_destino(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t3 = crear_terminal(db)
    ruta = crear_ruta(db, distancia_km=100, duracion_estimada_min=120, precio=30000)

    ok = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}",
        headers=headers,
        json={"distancia_km": 125.75, "duracion_estimada_min": 150, "precio": 42000},
    )
    assert ok.status_code == 200
    assert ok.json()["precio"] == 42000
    assert ok.json()["distancia_km"] == 125.75

    bad = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}",
        headers=headers,
        json={"terminal_origen_id": t3.id},
    )
    assert bad.status_code == 422


def test_RA12_patch_duracion_menor_que_paradas_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=400)
    crear_parada(db, ruta, orden=1, minutos_desde_origen=300)

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}",
        headers=headers,
        json={"duracion_estimada_min": 320},
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "DURACION_INCOMPATIBLE_PARADAS"
    assert res.json()["detalles"]["duracion_minima_min"] == 321


def test_RA13_cambiar_precio_se_refleja_en_detalle(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=50000)

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}",
        headers=headers,
        json={"precio": 65000},
    )
    assert res.status_code == 200
    det = client.get(f"/api/v1/rutas/{ruta.id}").json()
    assert det["precio"] == 65000


def test_RA14_desactivar_sin_viajes_futuros_200(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, estado="activa")

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 200
    assert res.json()["estado"] == "inactiva"


def test_RA15_desactivar_con_viaje_futuro_sin_ventas_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, estado="activa")
    crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=1))

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "RUTA_CON_VIAJES_FUTUROS"
    assert res.json()["detalles"] == {
        "viajes_futuros": 1,
        "con_ventas": 0,
        "con_reservas_activas": 0,
    }


def test_RA16_reactivar_errores_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db, estado="activa")
    t2 = crear_terminal(db, estado="inactiva")
    r_term_inac = crear_ruta(db, origen=t1, destino=t2, estado="inactiva")

    res1 = client.patch(
        f"/api/v1/admin/rutas/{r_term_inac.id}/estado",
        headers=headers,
        json={"estado": "activa"},
    )
    assert res1.status_code == 409
    assert res1.json()["codigo"] == "TERMINAL_INACTIVA"

    t3 = crear_terminal(db, estado="activa")
    crear_ruta(db, origen=t1, destino=t3, estado="activa")
    r_dup = crear_ruta(db, origen=t1, destino=t3, estado="inactiva")

    res2 = client.patch(
        f"/api/v1/admin/rutas/{r_dup.id}/estado",
        headers=headers,
        json={"estado": "activa"},
    )
    assert res2.status_code == 409
    assert res2.json()["codigo"] == "RUTA_DUPLICADA"


def test_RA17_listado_admin_filtra_y_ordena_estable(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t_a = crear_terminal(db, nombre="T1", ciudad="Armenia")
    t_b = crear_terminal(db, nombre="T2", ciudad="Bogotá")
    t_c = crear_terminal(db, nombre="T3", ciudad="Cali")

    r_inac1 = crear_ruta(db, origen=t_a, destino=t_b, estado="inactiva")
    r_inac2 = crear_ruta(db, origen=t_a, destino=t_b, estado="inactiva")
    r_act = crear_ruta(db, origen=t_a, destino=t_c, estado="activa")

    res = client.get("/api/v1/admin/rutas", headers=headers)
    assert res.status_code == 200
    assert [i["id"] for i in res.json()["items"]] == [r_inac1.id, r_inac2.id, r_act.id]

    res_f = client.get(
        "/api/v1/admin/rutas",
        headers=headers,
        params={"estado": "inactiva", "origen_id": t_a.id, "destino_id": t_b.id},
    )
    assert [i["id"] for i in res_f.json()["items"]] == [r_inac1.id, r_inac2.id]


def test_RA18_ruta_inexistente_404(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    for fn in (
        lambda: client.get("/api/v1/admin/rutas/999999", headers=headers),
        lambda: client.patch("/api/v1/admin/rutas/999999", headers=headers, json={"precio": 1000}),
        lambda: client.patch("/api/v1/admin/rutas/999999/estado", headers=headers, json={"estado": "inactiva"}),
    ):
        res = fn()
        assert res.status_code == 404
        assert res.json()["codigo"] == "RUTA_NO_ENCONTRADA"


def test_RA19_precio_booleano_cadena_o_fuera_de_rango_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)

    for precio_malo in (True, False, "50000", 10_000_000_000):
        res = client.post(
            "/api/v1/admin/rutas",
            headers=headers,
            json={
                "terminal_origen_id": t1.id,
                "terminal_destino_id": t2.id,
                "distancia_km": 100,
                "duracion_estimada_min": 120,
                "precio": precio_malo,
            },
        )
        assert res.status_code == 422


def test_RA20_distancia_3_decimales_o_fuera_de_rango_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)

    for dist_mala in (10.123, 1_000_000.00):
        res = client.post(
            "/api/v1/admin/rutas",
            headers=headers,
            json={
                "terminal_origen_id": t1.id,
                "terminal_destino_id": t2.id,
                "distancia_km": dist_mala,
                "duracion_estimada_min": 120,
                "precio": 50000,
            },
        )
        assert res.status_code == 422


def test_RA21_patch_vacio_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db)

    res = client.patch(f"/api/v1/admin/rutas/{ruta.id}", headers=headers, json={})
    assert res.status_code == 422


def test_RA22_patch_parcial_conserva_otros_campos(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, distancia_km=210.5, duracion_estimada_min=300, precio=50000)

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}",
        headers=headers,
        json={"precio": 55000},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["precio"] == 55000
    assert body["distancia_km"] == 210.5
    assert body["duracion_estimada_min"] == 300


def test_RA23_estado_repetido_ruta_200_sin_cambios(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    activa = crear_ruta(db, estado="activa")
    inactiva = crear_ruta(db, estado="inactiva")

    r1 = client.patch(
        f"/api/v1/admin/rutas/{activa.id}/estado",
        headers=headers,
        json={"estado": "activa"},
    )
    r2 = client.patch(
        f"/api/v1/admin/rutas/{inactiva.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert r1.status_code == 200 and r1.json()["estado"] == "activa"
    assert r2.status_code == 200 and r2.json()["estado"] == "inactiva"


def test_RA24_viaje_futuro_con_reserva_activa_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, estado="activa")
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=1))
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0])

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 409
    assert res.json()["detalles"]["con_reservas_activas"] == 1


def test_RA25_viaje_futuro_con_compra_pagada_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, estado="activa")
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=1))
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 409
    assert res.json()["detalles"]["con_ventas"] == 1


def test_RA26_viaje_en_curso_o_vencido_no_bloquea_desactivacion(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    admin = crear_usuario(rol="administrador")
    ruta = crear_ruta(db, estado="activa")
    ahora = datetime.now(UTC)
    crear_viaje(db, ruta=ruta, creado_por=admin, salida_programada=ahora - timedelta(hours=1))
    crear_viaje(
        db,
        ruta=ruta,
        creado_por=admin,
        salida_programada=ahora - timedelta(minutes=15),
        llegada_estimada=ahora + timedelta(hours=2),
        bloqueo_hasta=ahora + timedelta(hours=2, minutes=30),
        salida_real=ahora - timedelta(minutes=15),
        estado="en_curso",
    )

    res = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 200
    assert res.json()["estado"] == "inactiva"


@pytest.mark.concurrencia
def test_RA27_concurrencia_crear_ruta_vs_desactivar_terminal(engine, app_engine):
    ident = uuid.uuid4().hex[:8]
    with Session(engine) as setup_db:
        t1 = Terminal(
            nombre=f"Conc Orig {ident}",
            ciudad=f"CiudadA {ident}",
            departamento="Depto",
            direccion="Dir 1",
            estado="activa",
        )
        t2 = Terminal(
            nombre=f"Conc Dest {ident}",
            ciudad=f"CiudadB {ident}",
            departamento="Depto",
            direccion="Dir 2",
            estado="activa",
        )
        setup_db.add_all([t1, t2])
        setup_db.commit()
        t1_id, t2_id = t1.id, t2.id

    barrera = threading.Barrier(2)
    resultados: dict[str, object] = {}

    def hilo_crear_ruta():
        with Session(app_engine) as s1:
            barrera.wait()
            try:
                out = ruta_service.crear_ruta(
                    s1,
                    RutaIn(
                        terminal_origen_id=t1_id,
                        terminal_destino_id=t2_id,
                        distancia_km=120,
                        duracion_estimada_min=180,
                        precio=50000,
                    ),
                )
                resultados["ruta"] = ("ok", out.id)
            except ErrorNegocio as exc:
                resultados["ruta"] = ("error", exc.codigo)

    def hilo_desactivar_terminal():
        with Session(app_engine) as s2:
            barrera.wait()
            try:
                out = cambiar_estado_terminal(s2, t1_id, "inactiva")
                resultados["terminal"] = ("ok", out.estado)
            except ErrorNegocio as exc:
                resultados["terminal"] = ("error", exc.codigo)

    try:
        h1 = threading.Thread(target=hilo_crear_ruta)
        h2 = threading.Thread(target=hilo_desactivar_terminal)
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        with Session(engine) as check_db:
            t1_final = check_db.get(Terminal, t1_id)
            rutas_activas = list(
                check_db.scalars(
                    select(Ruta).where(
                        Ruta.terminal_origen_id == t1_id,
                        Ruta.terminal_destino_id == t2_id,
                        Ruta.estado == "activa",
                    )
                ).all()
            )
            assert not (rutas_activas and t1_final.estado == "inactiva")
            assert (
                (resultados["ruta"][0] == "ok" and resultados["terminal"][1] == "TERMINAL_CON_RUTAS_ACTIVAS")
                or (resultados["terminal"][0] == "ok" and resultados["ruta"][1] == "TERMINAL_INACTIVA")
            )
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(
                delete(Ruta).where(
                    Ruta.terminal_origen_id == t1_id,
                    Ruta.terminal_destino_id == t2_id,
                )
            )
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([t1_id, t2_id])))
            clean_db.commit()
