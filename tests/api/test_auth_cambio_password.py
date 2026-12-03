
import pytest

from app.core.security import decode_access_token, verify_password
from app.models import TokenUsuario


def cambiar(client, token, password_actual, password_nueva):
    return client.post(
        "/api/v1/auth/password/change",
        headers={"Authorization": f"Bearer {token}"} if token else {},
        json={
            "password_actual": password_actual,
            "password_nueva": password_nueva,
        },
    )


def test_C01_cambio_valido_entrega_token_nuevo(
    client, crear_usuario
):
    usuario = crear_usuario()
    token_anterior = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    ).json()["access_token"]

    respuesta = cambiar(
        client, token_anterior,
        "ClaveSegura123", "NuevaClave456",
    )

    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["access_token"]
    assert datos["token_type"] == "bearer"
    assert datos["expires_in"] > 0

    login_nuevo = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "NuevaClave456",
        },
    )
    assert login_nuevo.status_code == 200


def test_C02_token_anterior_queda_invalidado(
    client, crear_usuario
):
    usuario = crear_usuario()
    token_anterior = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    ).json()["access_token"]

    respuesta = cambiar(
        client, token_anterior,
        "ClaveSegura123", "NuevaClave456",
    )
    assert respuesta.status_code == 200

    acceso_anterior = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token_anterior}"},
    )
    assert acceso_anterior.status_code == 401

    acceso_nuevo = client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {respuesta.json()['access_token']}"
        },
    )
    assert acceso_nuevo.status_code == 200


def test_C03_password_actual_incorrecta_no_cambia(
    client, crear_usuario
):
    usuario = crear_usuario()
    token = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    ).json()["access_token"]

    respuesta = cambiar(
        client, token, "Incorrecta123", "NuevaClave456"
    )

    assert respuesta.status_code == 400
    assert verify_password("ClaveSegura123", usuario.password_hash)
    assert not verify_password("NuevaClave456", usuario.password_hash)


def test_C04_password_nueva_igual_a_actual(
    client, crear_usuario
):
    usuario = crear_usuario()
    token = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    ).json()["access_token"]

    respuesta = cambiar(
        client, token, "ClaveSegura123", "ClaveSegura123"
    )

    assert respuesta.status_code == 422


@pytest.mark.parametrize(
    "password_debil",
    [
        "abc123",
        "clavesegura123",
        "CLAVESEGURA123",
        "ClaveSegura",
    ],
)
def test_C05_password_nueva_debil(
    client, crear_usuario, password_debil
):
    usuario = crear_usuario()
    token = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    ).json()["access_token"]

    respuesta = cambiar(
        client, token, "ClaveSegura123", password_debil
    )

    assert respuesta.status_code == 422


def test_C06_sin_token_no_permite_cambiar(
    client,
):
    respuesta = cambiar(
        client, None, "ClaveSegura123", "NuevaClave456"
    )

    assert respuesta.status_code == 401


def test_C07_cambio_invalida_tokens_recuperacion_pendientes(
    client, crear_usuario, db
):
    usuario = crear_usuario()

    pendiente = TokenUsuario(
        usuario_id=usuario.id,
        tipo="recuperacion",
        token_hash="a" * 64,
        expira_en=__import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ) + __import__("datetime").timedelta(minutes=20),
    )
    db.add(pendiente)
    db.flush()

    token = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    ).json()["access_token"]

    respuesta = cambiar(
        client, token, "ClaveSegura123", "NuevaClave456"
    )

    assert respuesta.status_code == 200
    db.refresh(pendiente)
    assert pendiente.usado_en is not None
