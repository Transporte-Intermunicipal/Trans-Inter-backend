from types import SimpleNamespace

from app.core.security import create_access_token


def test_T01_me_con_token_valido(client, crear_usuario):
    usuario = crear_usuario()

    login = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    )

    assert login.status_code == 200
    token = login.json()["access_token"]

    respuesta = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert respuesta.status_code == 200
    assert respuesta.json()["id"] == usuario.id
    assert respuesta.json()["correo"] == usuario.correo
    assert "password_hash" not in respuesta.json()


def test_T02_me_rechaza_token_ausente_falso_y_vencido(
    client, crear_usuario
):
    sin_token = client.get("/api/v1/auth/me")

    falso = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer token.falso.alterado"},
    )

    usuario = crear_usuario()
    token_vencido = create_access_token(usuario, -1)

    vencido = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token_vencido}"},
    )

    assert sin_token.status_code == 401
    assert falso.status_code == 401
    assert vencido.status_code == 401


def test_T03_usuario_inactivo_invalida_token(
    client, crear_usuario, db
):
    usuario = crear_usuario()

    login = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    )

    token = login.json()["access_token"]

    usuario.estado = "inactivo"
    db.flush()

    respuesta = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert respuesta.status_code == 401


def test_T04_require_roles_rechaza_pasajero_y_permite_administrador(
    client, crear_usuario
):
    from fastapi import Depends
    from app.api.deps import require_roles
    from app.models import Usuario

    ruta = "/__test/admin"

    @client.app.get(ruta)
    def ruta_administrador(
        usuario: Usuario = Depends(require_roles("administrador")),
    ):
        return {"id": usuario.id}

    pasajero = crear_usuario()

    administrador = crear_usuario(
        rol="administrador",
        correo="admin-test@example.com",
    )

    login_pasajero = client.post(
        "/api/v1/auth/login",
        json={
            "correo": pasajero.correo,
            "password": "ClaveSegura123",
        },
    )

    login_admin = client.post(
        "/api/v1/auth/login",
        json={
            "correo": administrador.correo,
            "password": "ClaveSegura123",
        },
    )

    respuesta_pasajero = client.get(
        ruta,
        headers={
            "Authorization": (
                f"Bearer {login_pasajero.json()['access_token']}"
            )
        },
    )

    respuesta_admin = client.get(
        ruta,
        headers={
            "Authorization": (
                f"Bearer {login_admin.json()['access_token']}"
            )
        },
    )

    assert respuesta_pasajero.status_code == 403
    assert respuesta_admin.status_code == 200


def test_T05_huella_antigua_invalida_token(
    client, crear_usuario, db
):
    usuario = crear_usuario()

    usuario_anterior = SimpleNamespace(
        id=usuario.id,
        rol=usuario.rol,
        password_hash="hash_anterior",
    )

    token = create_access_token(usuario_anterior, 30)

    usuario.password_hash = "hash_nuevo"
    db.flush()

    respuesta = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert respuesta.status_code == 401