from datetime import datetime, timedelta, timezone

import app.services.auth_service as auth_service
from app.core.security import decode_access_token
from app.models import ParametroSistema


PASSWORD = "ClaveSegura123"


def iniciar_sesion(client, correo, password=PASSWORD):
    return client.post(
        "/api/v1/auth/login",
        json={"correo": correo, "password": password},
    )


def test_L01_login_valido(client, crear_usuario):
    usuario = crear_usuario()

    respuesta = iniciar_sesion(client, usuario.correo)

    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert datos["access_token"]
    assert datos["token_type"] == "bearer"
    assert datos["expires_in"] > 0

    payload = decode_access_token(datos["access_token"])
    assert payload is not None
    assert payload["sub"] == str(usuario.id)
    assert payload["rol"] == "pasajero"
    assert "exp" in payload


def test_L02_password_incorrecta_incrementa_intentos(client, crear_usuario, db):
    usuario = crear_usuario()

    respuesta = iniciar_sesion(client, usuario.correo, "Incorrecta123")

    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Credenciales inválidas"}

    db.refresh(usuario)
    assert usuario.intentos_fallidos == 1


def test_L03_correo_inexistente_mismo_error(client, crear_usuario):
    usuario = crear_usuario()

    respuesta_incorrecta = iniciar_sesion(
        client, usuario.correo, "Incorrecta123"
    )
    respuesta_inexistente = iniciar_sesion(
        client, "noexiste@example.com", PASSWORD
    )

    assert respuesta_incorrecta.status_code == 401
    assert respuesta_inexistente.status_code == 401
    assert respuesta_incorrecta.json() == respuesta_inexistente.json()


def test_L04_correo_no_distingue_mayusculas(client, crear_usuario):
    usuario = crear_usuario()

    respuesta = iniciar_sesion(client, usuario.correo.upper())

    assert respuesta.status_code == 200


def test_L05_cinco_fallos_bloquean_cuenta(client, crear_usuario, db):
    usuario = crear_usuario()

    for _ in range(5):
        respuesta = iniciar_sesion(client, usuario.correo, "Incorrecta123")
        assert respuesta.status_code == 401

    db.refresh(usuario)

    assert usuario.intentos_fallidos == 0
    assert usuario.bloqueado_hasta is not None

    ahora = datetime.now(timezone.utc)
    bloqueo = usuario.bloqueado_hasta

    if bloqueo.tzinfo is None:
        bloqueo = bloqueo.replace(tzinfo=timezone.utc)

    diferencia = (bloqueo - ahora).total_seconds()
    assert 14 * 60 <= diferencia <= 15 * 60 + 5


def test_L06_cuenta_bloqueada_rechaza_password_correcta(
    client, crear_usuario, db
):
    usuario = crear_usuario(
        bloqueado_hasta=datetime.now(timezone.utc) + timedelta(minutes=15)
    )

    respuesta = iniciar_sesion(client, usuario.correo, PASSWORD)

    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Credenciales inválidas"}


def test_L07_bloqueo_vencido_permite_login(client, crear_usuario, db):
    usuario = crear_usuario(
        bloqueado_hasta=datetime.now(timezone.utc) - timedelta(minutes=1),
        intentos_fallidos=0,
    )

    respuesta = iniciar_sesion(client, usuario.correo)

    assert respuesta.status_code == 200

    db.refresh(usuario)
    assert usuario.bloqueado_hasta is None


def test_L08_login_exitoso_limpia_intentos_y_actualiza_fecha(
    client, crear_usuario, db
):
    usuario = crear_usuario(intentos_fallidos=2)

    respuesta = iniciar_sesion(client, usuario.correo)

    assert respuesta.status_code == 200

    db.refresh(usuario)
    assert usuario.intentos_fallidos == 0
    assert usuario.ultimo_login_en is not None


def test_L09_usuario_inactivo_no_puede_iniciar_sesion(client, crear_usuario):
    usuario = crear_usuario(estado="inactivo")

    respuesta = iniciar_sesion(client, usuario.correo)

    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Credenciales inválidas"}


def test_L10_usuario_pendiente_no_puede_iniciar_sesion(
    client, crear_usuario
):
    usuario = crear_usuario(estado="pendiente_verificacion")

    respuesta = iniciar_sesion(client, usuario.correo)

    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Credenciales inválidas"}


def test_L11_hash_marcador_no_produce_error_500(client, crear_usuario):
    usuario = crear_usuario(password_hash="HASH_MARCADOR_SEMILLA")

    respuesta = iniciar_sesion(client, usuario.correo)

    assert respuesta.status_code == 401
    assert respuesta.json() == {"detail": "Credenciales inválidas"}


def test_L12_parametro_max_intentos_se_respeta(
    client, crear_usuario, db
):
    usuario = crear_usuario()

    parametro = db.get(ParametroSistema, "login_intentos_max")
    parametro.valor = "3"
    db.flush()

    for _ in range(3):
        respuesta = iniciar_sesion(client, usuario.correo, "Incorrecta123")
        assert respuesta.status_code == 401

    db.refresh(usuario)
    assert usuario.intentos_fallidos == 0
    assert usuario.bloqueado_hasta is not None


def test_L13_correo_inexistente_verifica_hash(
    client, monkeypatch
):
    llamadas = []
    verificacion_original = auth_service.verify_password

    def verificar(password, password_hash):
        llamadas.append((password, password_hash))
        return verificacion_original(password, password_hash)

    monkeypatch.setattr(auth_service, "verify_password", verificar)

    respuesta = iniciar_sesion(client, "noexiste@example.com", PASSWORD)

    assert respuesta.status_code == 401
    assert len(llamadas) == 1