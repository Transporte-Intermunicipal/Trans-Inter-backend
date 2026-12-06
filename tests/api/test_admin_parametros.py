import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.core.security import create_access_token
from app.services.parametros import obtener_parametro


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/admin/parametros"),
        ("GET", "/api/v1/admin/parametros/reserva_duracion_min"),
        ("PATCH", "/api/v1/admin/parametros/reserva_duracion_min"),
    ],
)
def test_PA01_permisos_endpoints_parametros(
    client,
    admin_parametros_semilla,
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

    if metodo == "GET":
        resp_admin = client.get(ruta, headers=_headers_rol(crear_usuario, "administrador"))
        assert resp_admin.status_code == 200


def test_PA02_listar_23_claves_ordenadas(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.get("/api/v1/admin/parametros", headers=headers)
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 23
    claves = [item["clave"] for item in items]
    assert claves == sorted(claves)


def test_PA03_obtener_parametro_y_404(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    ok = client.get("/api/v1/admin/parametros/conduccion_max_horas_24h", headers=headers)
    assert ok.status_code == 200
    assert ok.json()["valor"] is None
    assert ok.json()["tipo_dato"] == "decimal"

    no_existe = client.get("/api/v1/admin/parametros/clave_inexistente", headers=headers)
    assert no_existe.status_code == 404
    assert no_existe.json()["codigo"] == "PARAMETRO_NO_ENCONTRADO"


def test_PA04_patch_entero_valido_registra_actor_y_fecha(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    admin = crear_usuario(rol="administrador")
    headers = {"Authorization": f"Bearer {create_access_token(admin, 30)}"}

    antes = client.get("/api/v1/admin/parametros/reserva_duracion_min", headers=headers).json()
    resp = client.patch(
        "/api/v1/admin/parametros/reserva_duracion_min",
        json={"valor": "15"},
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["valor"] == "15"
    assert body["actualizado_por_id"] == admin.id
    assert body["actualizado_en"] >= antes["actualizado_en"]


@pytest.mark.parametrize("mal_valor", ["abc", "10.5", "0", "-5"])
def test_PA05_patch_entero_invalido_422(
    client,
    admin_parametros_semilla,
    crear_usuario,
    mal_valor,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.patch(
        "/api/v1/admin/parametros/reserva_duracion_min",
        json={"valor": mal_valor},
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "PARAMETRO_VALOR_INVALIDO"


def test_PA06_patch_password_longitud_min_aplica_al_siguiente_alta(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")

    invalido = client.patch(
        "/api/v1/admin/parametros/password_longitud_min",
        json={"valor": "7"},
        headers=headers,
    )
    assert invalido.status_code == 422
    assert invalido.json()["codigo"] == "PARAMETRO_VALOR_INVALIDO"

    ok = client.patch(
        "/api/v1/admin/parametros/password_longitud_min",
        json={"valor": "10"},
        headers=headers,
    )
    assert ok.status_code == 200
    assert ok.json()["valor"] == "10"

    rechazado = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "CC",
            "numero_documento": "90909090",
            "nombre": "Clave De 9",
            "correo": "clavede9@transinter.co",
            "password": "ClaveSeg9",
            "rol": "operador",
        },
        headers=headers,
    )
    assert rechazado.status_code == 422

    aceptado = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "CC",
            "numero_documento": "90909091",
            "nombre": "Clave De 10",
            "correo": "clavede10@transinter.co",
            "password": "ClaveSeg10",
            "rol": "operador",
        },
        headers=headers,
    )
    assert aceptado.status_code == 201


def test_PA07_patch_conduccion_max_horas_24h(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")

    con_decimal = client.patch(
        "/api/v1/admin/parametros/conduccion_max_horas_24h",
        json={"valor": "10.5"},
        headers=headers,
    )
    assert con_decimal.status_code == 200
    assert con_decimal.json()["valor"] == "10.5"

    con_null = client.patch(
        "/api/v1/admin/parametros/conduccion_max_horas_24h",
        json={"valor": None},
        headers=headers,
    )
    assert con_null.status_code == 200
    assert con_null.json()["valor"] is None

    for malo in ("0", "-1", "25"):
        resp = client.patch(
            "/api/v1/admin/parametros/conduccion_max_horas_24h",
            json={"valor": malo},
            headers=headers,
        )
        assert resp.status_code == 422
        assert resp.json()["codigo"] == "PARAMETRO_VALOR_INVALIDO"


@pytest.mark.parametrize("valor_nulo", [None, ""])
def test_PA08_patch_null_o_vacio_en_otros_parametros_422(
    client,
    admin_parametros_semilla,
    crear_usuario,
    valor_nulo,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.patch(
        "/api/v1/admin/parametros/reserva_duracion_min",
        json={"valor": valor_nulo},
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "PARAMETRO_VALOR_REQUERIDO"


def test_PA09_patch_licencias_habilitadas_normaliza_y_valida(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    ok = client.patch(
        "/api/v1/admin/parametros/licencias_habilitadas",
        json={"valor": " c2, c3 , c2 "},
        headers=headers,
    )
    assert ok.status_code == 200
    assert ok.json()["valor"] == "C2,C3"

    vacio = client.patch(
        "/api/v1/admin/parametros/licencias_habilitadas",
        json={"valor": ""},
        headers=headers,
    )
    assert vacio.status_code == 422

    simbolos = client.patch(
        "/api/v1/admin/parametros/licencias_habilitadas",
        json={"valor": "C2,$%"},
        headers=headers,
    )
    assert simbolos.status_code == 422
    assert simbolos.json()["codigo"] == "PARAMETRO_VALOR_INVALIDO"


def test_PA10_patch_compra_max_pasajeros_cotas(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    for malo in ("0", "51"):
        resp = client.patch(
            "/api/v1/admin/parametros/compra_max_pasajeros",
            json={"valor": malo},
            headers=headers,
        )
        assert resp.status_code == 422
        assert resp.json()["codigo"] == "PARAMETRO_VALOR_INVALIDO"

    ok = client.patch(
        "/api/v1/admin/parametros/compra_max_pasajeros",
        json={"valor": "6"},
        headers=headers,
    )
    assert ok.status_code == 200
    assert ok.json()["valor"] == "6"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"valor": "15", "tipo_dato": "texto"},
        {"valor": "15", "descripcion": "No permitido"},
    ],
)
def test_PA11_patch_cuerpo_vacio_o_campos_extra_422(
    client,
    admin_parametros_semilla,
    crear_usuario,
    payload,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.patch(
        "/api/v1/admin/parametros/reserva_duracion_min",
        json=payload,
        headers=headers,
    )
    assert resp.status_code == 422


def test_PA12_obtener_parametro_refleja_cambio_inmediato(
    client,
    db,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.patch(
        "/api/v1/admin/parametros/venta_cierre_antes_min",
        json={"valor": "45"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert obtener_parametro(db, "venta_cierre_antes_min", int) == 45


def test_PA13_patch_clave_inexistente_404(
    client,
    admin_parametros_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.patch(
        "/api/v1/admin/parametros/no_existe",
        json={"valor": "10"},
        headers=headers,
    )
    assert resp.status_code == 404
    assert resp.json()["codigo"] == "PARAMETRO_NO_ENCONTRADO"


def test_PA14_delete_parametro_con_app_role_permission_denied(
    db,
    admin_parametros_semilla,
):
    with pytest.raises(ProgrammingError) as exc_info:
        db.execute(
            text("DELETE FROM parametro_sistema WHERE clave = 'reserva_duracion_min'")
        )
        db.flush()
    assert "permission denied" in str(exc_info.value).lower()
