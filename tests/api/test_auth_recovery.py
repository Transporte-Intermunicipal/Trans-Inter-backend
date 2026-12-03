
import hashlib
from datetime import datetime, timedelta, timezone

from app.core.security import verify_password
from app.models import TokenUsuario


URL_FORGOT = "/api/v1/auth/password/forgot"
URL_RESET = "/api/v1/auth/password/reset"


def solicitar(client, correo):
    return client.post(URL_FORGOT, json={"correo": correo})


def restablecer(client, token, password="NuevaClave123"):
    return client.post(
        URL_RESET,
        json={"token": token, "nueva_password": password},
    )


def test_P01_solicitud_con_correo_existente(
    client, crear_usuario, correos_enviados
):
    usuario = crear_usuario()

    respuesta = solicitar(client, usuario.correo)

    assert respuesta.status_code == 202
    assert len(correos_enviados) == 1
    assert correos_enviados[0]["destinatario"] == usuario.correo
    assert correos_enviados[0]["token"]


def test_P02_correo_inexistente_no_revela_informacion(
    client, correos_enviados
):
    respuesta = solicitar(client, "inexistente@example.com")

    assert respuesta.status_code == 202
    assert len(correos_enviados) == 0
    assert "Si el correo está registrado" in respuesta.json()["mensaje"]


def test_P03_correo_mayusculas_y_minusculas(
    client, crear_usuario, correos_enviados
):
    usuario = crear_usuario()

    respuesta = solicitar(client, usuario.correo.upper())

    assert respuesta.status_code == 202
    assert len(correos_enviados) == 1
    assert correos_enviados[0]["destinatario"] == usuario.correo


def test_P04_nueva_solicitud_invalida_token_anterior(
    client, crear_usuario, correos_enviados, db
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token_anterior = correos_enviados[-1]["token"]

    solicitar(client, usuario.correo)
    token_nuevo = correos_enviados[-1]["token"]

    assert token_anterior != token_nuevo

    respuesta_anterior = restablecer(client, token_anterior)
    respuesta_nueva = restablecer(client, token_nuevo)

    assert respuesta_anterior.status_code == 400
    assert respuesta_nueva.status_code == 200


def test_P05_token_no_se_guarda_en_texto_plano(
    client, crear_usuario, correos_enviados, db
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    registro = db.query(TokenUsuario).filter_by(
        usuario_id=usuario.id,
        tipo="recuperacion",
    ).first()

    assert registro is not None
    assert registro.token_hash == token_hash
    assert registro.token_hash != token


def test_P06_restablecimiento_con_token_valido(
    client, crear_usuario, correos_enviados
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    respuesta = restablecer(client, token)

    assert respuesta.status_code == 200
    assert "restablecida correctamente" in respuesta.json()["mensaje"]

    login_nuevo = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "NuevaClave123",
        },
    )

    assert login_nuevo.status_code == 200


def test_P07_token_no_puede_utilizarse_dos_veces(
    client, crear_usuario, correos_enviados
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    primera = restablecer(client, token)
    segunda = restablecer(client, token)

    assert primera.status_code == 200
    assert segunda.status_code == 400


def test_P08_token_inexistente_es_rechazado(client):
    respuesta = restablecer(client, "token-que-no-existe")

    assert respuesta.status_code == 400


def test_P09_token_expirado_es_rechazado(
    client, crear_usuario, correos_enviados, monkeypatch
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    # Simular que el tiempo ya avanzó una hora.
    monkeypatch.setattr(
        "app.services.auth_service._now",
        lambda: datetime.now(timezone.utc) + timedelta(hours=1),
    )

    respuesta = restablecer(client, token)

    assert respuesta.status_code == 400


def test_P10_token_usado_es_rechazado(
    client, crear_usuario, correos_enviados, db
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    registro = db.query(TokenUsuario).filter_by(
        token_hash=token_hash
    ).first()

    registro.usado_en = datetime.now(timezone.utc)
    db.flush()

    respuesta = restablecer(client, token)

    assert respuesta.status_code == 400


def test_P11_token_de_otro_tipo_es_rechazado(
    client, crear_usuario, db
):
    usuario = crear_usuario()
    token = "token-de-verificacion"

    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    db.add(
        TokenUsuario(
            usuario_id=usuario.id,
            tipo="verificacion",
            token_hash=token_hash,
            expira_en=datetime.now(timezone.utc) + timedelta(minutes=30),
        )
    )
    db.flush()

    respuesta = restablecer(client, token)

    assert respuesta.status_code == 400


def test_P12_password_debil_no_se_acepta(
    client, crear_usuario, correos_enviados
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    respuesta = restablecer(client, token, "123")

    assert respuesta.status_code == 422


def test_P13_password_anterior_deja_de_funcionar(
    client, crear_usuario, correos_enviados
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    respuesta = restablecer(client, token)
    assert respuesta.status_code == 200

    login_anterior = client.post(
        "/api/v1/auth/login",
        json={
            "correo": usuario.correo,
            "password": "ClaveSegura123",
        },
    )

    assert login_anterior.status_code == 401


def test_P14_restaurar_password_limpia_bloqueo(
    client, crear_usuario, correos_enviados, db
):
    usuario = crear_usuario(
        intentos_fallidos=4,
        bloqueado_hasta=datetime.now(timezone.utc) + timedelta(minutes=15),
    )

    solicitar(client, usuario.correo)
    token = correos_enviados[0]["token"]

    respuesta = restablecer(client, token)

    db.refresh(usuario)

    assert respuesta.status_code == 200
    assert usuario.intentos_fallidos == 0
    assert usuario.bloqueado_hasta is None


def test_P15_restablecer_invalida_otros_tokens_pendientes(
    client, crear_usuario, correos_enviados, db
):
    usuario = crear_usuario()

    solicitar(client, usuario.correo)
    token_anterior = correos_enviados[-1]["token"]

    solicitar(client, usuario.correo)
    token_actual = correos_enviados[-1]["token"]

    respuesta = restablecer(client, token_actual)

    assert respuesta.status_code == 200

    respuesta_anterior = restablecer(client, token_anterior)

    assert respuesta_anterior.status_code == 400
