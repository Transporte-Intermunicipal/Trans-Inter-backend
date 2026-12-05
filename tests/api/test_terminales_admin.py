from datetime import UTC, datetime, timedelta

from app.core.security import create_access_token
from tests.factories import crear_ruta, crear_terminal, crear_viaje


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_TA01_permisos_admin_terminales(client, crear_usuario):
    assert client.get("/api/v1/admin/terminales").status_code == 401
    assert (
        client.get(
            "/api/v1/admin/terminales",
            headers=_headers_rol(crear_usuario, "pasajero"),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/terminales",
            headers=_headers_rol(crear_usuario, "operador"),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/terminales",
            headers=_headers_rol(crear_usuario, "administrador"),
        ).status_code
        == 200
    )


def test_TA02_crear_terminal_valida(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    res = client.post(
        "/api/v1/admin/terminales",
        headers=headers,
        json={
            "nombre": "Terminal de Pamplona",
            "ciudad": "Pamplona",
            "departamento": "Norte de Santander",
            "direccion": "Av. Celestino Mutis # 5-10",
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert body["estado"] == "activa"
    assert body["ciudad"] == "Pamplona"


def test_TA03_duplicada_misma_ciudad_nombre_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    crear_terminal(db, nombre="Terminal Central", ciudad="Cúcuta")

    res = client.post(
        "/api/v1/admin/terminales",
        headers=headers,
        json={
            "nombre": "Terminal Central",
            "ciudad": "Cúcuta",
            "departamento": "Norte de Santander",
            "direccion": "Calle 0 # 1-2",
        },
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "TERMINAL_DUPLICADA"


def test_TA04_duplicada_case_insensitive_y_espacios_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    crear_terminal(db, nombre="Terminal Central", ciudad="Cúcuta")

    res = client.post(
        "/api/v1/admin/terminales",
        headers=headers,
        json={
            "nombre": "  terminal   central ",
            "ciudad": "cúcuta ",
            "departamento": "Norte de Santander",
            "direccion": "Otra dir",
        },
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "TERMINAL_DUPLICADA"


def test_TA05_mismo_nombre_otra_ciudad_201(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    crear_terminal(db, nombre="Terminal Central", ciudad="Cúcuta")

    res = client.post(
        "/api/v1/admin/terminales",
        headers=headers,
        json={
            "nombre": "Terminal Central",
            "ciudad": "Bucaramanga",
            "departamento": "Santander",
            "direccion": "Km 4",
        },
    )
    assert res.status_code == 201


def test_TA06_campos_vacios_o_muy_largos_422(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    r_vacio = client.post(
        "/api/v1/admin/terminales",
        headers=headers,
        json={
            "nombre": "   ",
            "ciudad": "Cali",
            "departamento": "Valle",
            "direccion": "Dir",
        },
    )
    assert r_vacio.status_code == 422

    r_largo = client.post(
        "/api/v1/admin/terminales",
        headers=headers,
        json={
            "nombre": "X" * 121,
            "ciudad": "Cali",
            "departamento": "Valle",
            "direccion": "Dir",
        },
    )
    assert r_largo.status_code == 422


def test_TA07_editar_terminal_y_validaciones(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db, nombre="Terminal Uno", ciudad="Medellín")
    t2 = crear_terminal(db, nombre="Terminal Dos", ciudad="Medellín")

    ok = client.patch(
        f"/api/v1/admin/terminales/{t1.id}",
        headers=headers,
        json={"nombre": "  Terminal   Sur "},
    )
    assert ok.status_code == 200
    assert ok.json()["nombre"] == "Terminal Sur"

    choca = client.patch(
        f"/api/v1/admin/terminales/{t1.id}",
        headers=headers,
        json={"nombre": t2.nombre.lower()},
    )
    assert choca.status_code == 409
    assert choca.json()["codigo"] == "TERMINAL_DUPLICADA"

    vacio = client.patch(
        f"/api/v1/admin/terminales/{t1.id}",
        headers=headers,
        json={},
    )
    assert vacio.status_code == 422


def test_TA08_desactivar_sin_dependencias(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t = crear_terminal(db, estado="activa")

    res = client.patch(
        f"/api/v1/admin/terminales/{t.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 200
    assert res.json()["estado"] == "inactiva"


def test_TA09_desactivar_con_viaje_futuro_programado_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(hours=6))

    res = client.patch(
        f"/api/v1/admin/terminales/{t1.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "TERMINAL_CON_VIAJES_FUTUROS"
    assert res.json()["detalles"]["viajes_futuros"] == 1


def test_TA10_desactivar_con_ruta_activa_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    crear_ruta(db, origen=t1, destino=t2, estado="activa")

    res = client.patch(
        f"/api/v1/admin/terminales/{t2.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "TERMINAL_CON_RUTAS_ACTIVAS"
    assert res.json()["detalles"]["rutas_activas"] == 1


def test_TA11_desactivar_con_viajes_pasados_cancelados_o_en_curso_permitido(
    client, db, crear_usuario
):
    headers = _headers_rol(crear_usuario, "administrador")
    admin = crear_usuario(rol="administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, estado="inactiva")

    ahora = datetime.now(UTC)
    # Pasado programado vencido
    crear_viaje(db, ruta=ruta, creado_por=admin, salida_programada=ahora - timedelta(hours=2))
    # En curso
    crear_viaje(
        db,
        ruta=ruta,
        creado_por=admin,
        salida_programada=ahora - timedelta(minutes=10),
        llegada_estimada=ahora + timedelta(hours=3),
        bloqueo_hasta=ahora + timedelta(hours=3, minutes=30),
        salida_real=ahora - timedelta(minutes=10),
        estado="en_curso",
    )
    # Cancelado futuro
    crear_viaje(
        db,
        ruta=ruta,
        creado_por=admin,
        salida_programada=ahora + timedelta(days=2),
        estado="cancelado",
        motivo_cancelacion="Mantenimiento",
        cancelado_por_id=admin.id,
        cancelado_en=ahora,
    )

    res = client.patch(
        f"/api/v1/admin/terminales/{t1.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert res.status_code == 200
    assert res.json()["estado"] == "inactiva"


def test_TA12_reactivar_terminal_inactiva(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t = crear_terminal(db, estado="inactiva")

    res = client.patch(
        f"/api/v1/admin/terminales/{t.id}/estado",
        headers=headers,
        json={"estado": "activa"},
    )
    assert res.status_code == 200
    assert res.json()["estado"] == "activa"


def test_TA13_listado_admin_incluye_inactivas_y_filtra_estado(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    a = crear_terminal(db, estado="activa")
    i = crear_terminal(db, estado="inactiva")

    res_todas = client.get("/api/v1/admin/terminales", headers=headers)
    assert res_todas.status_code == 200
    assert {item["id"] for item in res_todas.json()["items"]} == {a.id, i.id}

    res_inac = client.get(
        "/api/v1/admin/terminales",
        headers=headers,
        params={"estado": "inactiva"},
    )
    assert res_inac.status_code == 200
    assert [item["id"] for item in res_inac.json()["items"]] == [i.id]


def test_TA14_estado_invalido_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t = crear_terminal(db)
    res = client.patch(
        f"/api/v1/admin/terminales/{t.id}/estado",
        headers=headers,
        json={"estado": "suspendida"},
    )
    assert res.status_code == 422


def test_TA15_terminal_inexistente_404(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    res_det = client.get("/api/v1/admin/terminales/999999", headers=headers)
    res_edit = client.patch(
        "/api/v1/admin/terminales/999999",
        headers=headers,
        json={"nombre": "Nueva"},
    )
    res_est = client.patch(
        "/api/v1/admin/terminales/999999/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    for res in (res_det, res_edit, res_est):
        assert res.status_code == 404
        assert res.json()["codigo"] == "TERMINAL_NO_ENCONTRADA"


def test_TA16_estado_repetido_200_sin_cambios(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    activa = crear_terminal(db, estado="activa")
    inactiva = crear_terminal(db, estado="inactiva")

    r1 = client.patch(
        f"/api/v1/admin/terminales/{activa.id}/estado",
        headers=headers,
        json={"estado": "activa"},
    )
    r2 = client.patch(
        f"/api/v1/admin/terminales/{inactiva.id}/estado",
        headers=headers,
        json={"estado": "inactiva"},
    )
    assert r1.status_code == 200 and r1.json()["estado"] == "activa"
    assert r2.status_code == 200 and r2.json()["estado"] == "inactiva"
