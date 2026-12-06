import hashlib
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.rate_limit import configurar_rate_limiter
from app.core.security import hash_password
from app.models import Notificacion, TokenUsuario, Usuario
from app.services.auth_service import AuthServiceError, verificar_correo


def _registro_payload(correo: str = "nuevo@example.com", doc: str = "1098765432") -> dict:
    return {
        "nombre": "Carlos Nuevo",
        "tipo_documento": "CC",
        "numero_documento": doc,
        "correo": correo,
        "telefono": "3001234567",
        "password": "ClaveSegura123",
        "acepta_terminos": True,
    }


def _extraer_token(notif: Notificacion) -> str:
    enlace = str((notif.carga or {}).get("enlace") or "")
    return enlace.split("#token=", 1)[1]


def test_VE01_register_crea_pendiente_token_y_encola_notificacion(client, db):
    resp = client.post("/api/v1/auth/register", json=_registro_payload())
    assert resp.status_code == 201
    body = resp.json()
    assert body["estado"] == "pendiente_verificacion"

    tok = db.scalar(
        select(TokenUsuario).where(
            TokenUsuario.usuario_id == body["id"],
            TokenUsuario.tipo == "verificacion",
        )
    )
    assert tok is not None and tok.usado_en is None

    notif = db.scalar(
        select(Notificacion).where(
            Notificacion.usuario_id == body["id"],
            Notificacion.tipo == "registro",
        )
    )
    assert notif is not None
    assert notif.estado == "pendiente"
    assert "#token=" in str(notif.carga.get("enlace"))


def test_VE02_login_credenciales_correctas_pendiente_403(client, crear_usuario):
    u = crear_usuario(estado="pendiente_verificacion")
    resp = client.post(
        "/api/v1/auth/login",
        json={"correo": u.correo, "password": "ClaveSegura123"},
    )
    assert resp.status_code == 403
    assert resp.json()["codigo"] == "CORREO_NO_VERIFICADO"


def test_VE03_login_password_incorrecta_pendiente_401_no_revela_estado(client, crear_usuario):
    u = crear_usuario(estado="pendiente_verificacion")
    resp = client.post(
        "/api/v1/auth/login",
        json={"correo": u.correo, "password": "Incorrecta999"},
    )
    assert resp.status_code == 401
    assert resp.json() == {"detail": "Credenciales inválidas"}


def test_VE04_verify_email_activa_cuenta_y_permite_login(client, db):
    reg = client.post("/api/v1/auth/register", json=_registro_payload("ve04@example.com", "DOCVE04"))
    assert reg.status_code == 201
    uid = reg.json()["id"]
    notif = db.scalar(select(Notificacion).where(Notificacion.usuario_id == uid, Notificacion.tipo == "registro"))
    token = _extraer_token(notif)

    r_ver = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert r_ver.status_code == 200
    assert r_ver.json()["detail"] == "Correo verificado correctamente"

    tok = db.scalar(select(TokenUsuario).where(TokenUsuario.usuario_id == uid, TokenUsuario.tipo == "verificacion"))
    u = db.get(Usuario, uid)
    assert tok.usado_en is not None
    assert u.estado == "activo"

    r_login = client.post(
        "/api/v1/auth/login",
        json={"correo": "ve04@example.com", "password": "ClaveSegura123"},
    )
    assert r_login.status_code == 200
    assert r_login.json()["refresh_token"]


def test_VE05_reusar_token_verificacion_400(client, db):
    reg = client.post("/api/v1/auth/register", json=_registro_payload("ve05@example.com", "DOCVE05"))
    notif = db.scalar(
        select(Notificacion).where(Notificacion.usuario_id == reg.json()["id"], Notificacion.tipo == "registro")
    )
    token = _extraer_token(notif)
    assert client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 200

    reuso = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert reuso.status_code == 400
    assert reuso.json()["codigo"] == "TOKEN_VERIFICACION_INVALIDO"


def test_VE06_token_verificacion_expirado_400(client, db, monkeypatch):
    reg = client.post("/api/v1/auth/register", json=_registro_payload("ve06@example.com", "DOCVE06"))
    notif = db.scalar(
        select(Notificacion).where(Notificacion.usuario_id == reg.json()["id"], Notificacion.tipo == "registro")
    )
    token = _extraer_token(notif)

    monkeypatch.setattr(
        "app.services.auth_service._now",
        lambda: datetime.now(UTC) + timedelta(minutes=35),
    )
    resp = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert resp.status_code == 400
    assert resp.json()["codigo"] == "TOKEN_VERIFICACION_INVALIDO"


def test_VE07_token_recuperacion_rechazado_en_verify_y_viceversa(client, db, crear_usuario):
    u = crear_usuario(estado="pendiente_verificacion")
    tok_rec = "token-solo-recuperacion"
    tok_ver = "token-solo-verificacion"
    ahora = datetime.now(UTC)
    db.add_all(
        [
            TokenUsuario(
                usuario_id=u.id,
                tipo="recuperacion",
                token_hash=hashlib.sha256(tok_rec.encode()).hexdigest(),
                expira_en=ahora + timedelta(minutes=30),
                creado_en=ahora,
                actualizado_en=ahora,
            ),
            TokenUsuario(
                usuario_id=u.id,
                tipo="verificacion",
                token_hash=hashlib.sha256(tok_ver.encode()).hexdigest(),
                expira_en=ahora + timedelta(minutes=30),
                creado_en=ahora,
                actualizado_en=ahora,
            ),
        ]
    )
    db.flush()

    r1 = client.post("/api/v1/auth/verify-email", json={"token": tok_rec})
    assert r1.status_code == 400
    assert r1.json()["codigo"] == "TOKEN_VERIFICACION_INVALIDO"

    r2 = client.post(
        "/api/v1/auth/password/reset",
        json={"token": tok_ver, "nueva_password": "OtraClave123"},
    )
    assert r2.status_code == 400


def test_VE08_resend_verification_invalida_anterior_y_encola_nuevo(client, db):
    reg = client.post("/api/v1/auth/register", json=_registro_payload("ve08@example.com", "DOCVE08"))
    uid = reg.json()["id"]
    notif1 = db.scalar(select(Notificacion).where(Notificacion.usuario_id == uid, Notificacion.tipo == "registro"))
    token1 = _extraer_token(notif1)

    r_res = client.post("/api/v1/auth/resend-verification", json={"correo": "ve08@example.com"})
    assert r_res.status_code == 202

    assert client.post("/api/v1/auth/verify-email", json={"token": token1}).status_code == 400
    notifs = list(
        db.scalars(
            select(Notificacion)
            .where(Notificacion.usuario_id == uid, Notificacion.tipo == "registro")
            .order_by(Notificacion.id.asc())
        ).all()
    )
    assert len(notifs) == 2
    token2 = _extraer_token(notifs[-1])
    assert client.post("/api/v1/auth/verify-email", json={"token": token2}).status_code == 200


def test_VE09_resend_verification_correo_inexistente_o_activo_202_sin_crear(client, db, crear_usuario):
    activo = crear_usuario(estado="activo")

    for correo in ("inexistente_ve09@example.com", activo.correo):
        resp = client.post("/api/v1/auth/resend-verification", json={"correo": correo})
        assert resp.status_code == 202
        assert "Si la cuenta existe" in resp.json()["mensaje"]

    assert db.scalar(select(Notificacion).where(Notificacion.usuario_id == activo.id)) is None
    assert db.scalar(select(TokenUsuario).where(TokenUsuario.usuario_id == activo.id)) is None


def test_VE10_rate_limit_login_429_con_retry_after(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "3")
    get_settings.cache_clear()
    try:
        for _ in range(3):
            r = client.post(
                "/api/v1/auth/login",
                json={"correo": "x@example.com", "password": "BadPassword1"},
            )
            assert r.status_code == 401

        r_lim = client.post(
            "/api/v1/auth/login",
            json={"correo": "x@example.com", "password": "BadPassword1"},
        )
        assert r_lim.status_code == 429
        assert r_lim.json()["codigo"] == "TOO_MANY_REQUESTS"
        assert int(r_lim.headers["Retry-After"]) >= 1
    finally:
        get_settings.cache_clear()


def test_VE11_rate_limit_register_forgot_resend_429(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        for i in range(2):
            assert client.post("/api/v1/auth/password/forgot", json={"correo": f"f{i}@example.com"}).status_code == 202
        assert client.post("/api/v1/auth/password/forgot", json={"correo": "f3@example.com"}).status_code == 429

        for i in range(2):
            assert client.post("/api/v1/auth/resend-verification", json={"correo": f"r{i}@example.com"}).status_code == 202
        assert client.post("/api/v1/auth/resend-verification", json={"correo": "r3@example.com"}).status_code == 429

        for i in range(2):
            assert client.post(
                "/api/v1/auth/register",
                json=_registro_payload(f"reg{i}@example.com", f"DOCRL{i}"),
            ).status_code == 201
        assert client.post(
            "/api/v1/auth/register",
            json=_registro_payload("reg3@example.com", "DOCRL3"),
        ).status_code == 429
    finally:
        get_settings.cache_clear()


def test_VE12_rate_limit_ip_distinta_no_bloqueada(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "2")
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "testclient")
    get_settings.cache_clear()
    try:
        for _ in range(2):
            r = client.post(
                "/api/v1/auth/password/forgot",
                json={"correo": "a@example.com"},
                headers={"X-Forwarded-For": "203.0.113.10"},
            )
            assert r.status_code == 202
        r_blk = client.post(
            "/api/v1/auth/password/forgot",
            json={"correo": "a@example.com"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r_blk.status_code == 429

        r_otra_ip = client.post(
            "/api/v1/auth/password/forgot",
            json={"correo": "a@example.com"},
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        assert r_otra_ip.status_code == 202
    finally:
        get_settings.cache_clear()


def test_VE13_ventana_rate_limit_expira_y_acepta_de_nuevo(client, monkeypatch):
    tiempo_actual = [1000.0]
    configurar_rate_limiter(reloj=lambda: tiempo_actual[0])
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        for _ in range(2):
            assert client.post("/api/v1/auth/password/forgot", json={"correo": "w@example.com"}).status_code == 202
        assert client.post("/api/v1/auth/password/forgot", json={"correo": "w@example.com"}).status_code == 429

        tiempo_actual[0] += 61.0
        assert client.post("/api/v1/auth/password/forgot", json={"correo": "w@example.com"}).status_code == 202
    finally:
        get_settings.cache_clear()


@pytest.mark.concurrencia
def test_VE14_concurrencia_doble_verify_email_mismo_token(engine, app_engine):
    token_plano = f"tok-{uuid.uuid4().hex}"
    token_hash = hashlib.sha256(token_plano.encode("utf-8")).hexdigest()
    ahora = datetime.now(UTC)

    with Session(engine) as setup_db:
        uid_tag = uuid.uuid4().hex[:10]
        u = Usuario(
            nombre="Usuario Concurrente",
            tipo_documento="CC",
            numero_documento=f"CC{uid_tag}".upper(),
            correo=f"ve14_{uid_tag}@example.com",
            password_hash=hash_password("ClaveSegura123"),
            rol="pasajero",
            estado="pendiente_verificacion",
            intentos_fallidos=0,
            terminos_aceptados_en=ahora,
        )
        setup_db.add(u)
        setup_db.flush()
        setup_db.add(
            TokenUsuario(
                usuario_id=u.id,
                tipo="verificacion",
                token_hash=token_hash,
                expira_en=ahora + timedelta(minutes=30),
                creado_en=ahora,
                actualizado_en=ahora,
            )
        )
        setup_db.commit()
        usuario_id = u.id

    barrera = threading.Barrier(2)
    resultados: list[str] = []
    lock = threading.Lock()

    def correr():
        barrera.wait()
        with Session(app_engine) as ses:
            try:
                verificar_correo(ses, token_plano)
                with lock:
                    resultados.append("ok:200")
            except AuthServiceError as exc:
                with lock:
                    resultados.append(f"err:{exc.status_code}:{exc.codigo}")

    try:
        h1 = threading.Thread(target=correr)
        h2 = threading.Thread(target=correr)
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert sorted(resultados) == ["err:400:TOKEN_VERIFICACION_INVALIDO", "ok:200"]
        with Session(engine) as check_db:
            assert check_db.get(Usuario, usuario_id).estado == "activo"
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(TokenUsuario).where(TokenUsuario.usuario_id == usuario_id))
            clean_db.execute(delete(Notificacion).where(Notificacion.usuario_id == usuario_id))
            clean_db.commit()
