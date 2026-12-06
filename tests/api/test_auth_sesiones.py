import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.security import create_access_token
from app.models import ParametroSistema, Sesion


def _login(client, correo: str, password: str = "ClaveSegura123"):
    return client.post(
        "/api/v1/auth/login",
        json={"correo": correo, "password": password},
    )


def test_SE01_login_devuelve_par_tokens_y_guarda_hash_en_sesion(client, db, crear_usuario):
    u = crear_usuario()
    ahora_antes = datetime.now(UTC)
    resp = _login(client, u.correo)
    assert resp.status_code == 200
    body = resp.json()
    assert body["access_token"]
    assert body["refresh_token"]
    assert body["token_type"] == "bearer"

    token_hash = hashlib.sha256(body["refresh_token"].encode("utf-8")).hexdigest()
    sesion = db.scalar(select(Sesion).where(Sesion.refresh_token_hash == token_hash))
    assert sesion is not None
    assert sesion.usuario_id == u.id
    assert sesion.revocada_en is None
    assert sesion.refresh_token_hash != body["refresh_token"]
    diff_dias = (sesion.expira_en - ahora_antes).total_seconds() / 86400
    assert 6.99 <= diff_dias <= 7.01


def test_SE02_refresh_valido_rota_sesion_y_revoca_anterior(client, db, crear_usuario):
    u = crear_usuario()
    r_login = _login(client, u.correo).json()
    refresh_1 = r_login["refresh_token"]
    hash_1 = hashlib.sha256(refresh_1.encode("utf-8")).hexdigest()

    r_ref = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert r_ref.status_code == 200
    body = r_ref.json()
    assert body["access_token"]
    assert body["refresh_token"] != refresh_1

    hash_2 = hashlib.sha256(body["refresh_token"].encode("utf-8")).hexdigest()
    s1 = db.scalar(select(Sesion).where(Sesion.refresh_token_hash == hash_1))
    s2 = db.scalar(select(Sesion).where(Sesion.refresh_token_hash == hash_2))
    assert s1.revocada_en is not None
    assert s2 is not None and s2.revocada_en is None


def test_SE03_reusar_refresh_rotado_401_sesion_invalida(client, crear_usuario):
    u = crear_usuario()
    refresh_1 = _login(client, u.correo).json()["refresh_token"]
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1}).status_code == 200

    reuso = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert reuso.status_code == 401
    assert reuso.json()["codigo"] == "SESION_INVALIDA"


def test_SE04_refresh_expirado_401_sesion_invalida(client, db, crear_usuario):
    u = crear_usuario()
    refresh_1 = _login(client, u.correo).json()["refresh_token"]
    hash_1 = hashlib.sha256(refresh_1.encode("utf-8")).hexdigest()
    sesion = db.scalar(select(Sesion).where(Sesion.refresh_token_hash == hash_1))
    sesion.expira_en = sesion.creado_en + timedelta(seconds=1)
    sesion.expira_en = datetime.now(UTC) - timedelta(minutes=1)
    # Asegurar creado_en anterior a expira_en para respetar ck_sesion_vigencia
    sesion.creado_en = sesion.expira_en - timedelta(hours=1)
    db.flush()

    resp = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert resp.status_code == 401
    assert resp.json()["codigo"] == "SESION_INVALIDA"


def test_SE05_refresh_usuario_inactivo_401_sesion_invalida(client, db, crear_usuario):
    u = crear_usuario()
    refresh_1 = _login(client, u.correo).json()["refresh_token"]
    u.estado = "inactivo"
    db.flush()

    resp = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert resp.status_code == 401
    assert resp.json()["codigo"] == "SESION_INVALIDA"


def test_SE06_logout_revoca_sesion_204(client, crear_usuario):
    u = crear_usuario()
    refresh_1 = _login(client, u.correo).json()["refresh_token"]

    r_out = client.post("/api/v1/auth/logout", json={"refresh_token": refresh_1})
    assert r_out.status_code == 204

    r_ref = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert r_ref.status_code == 401
    assert r_ref.json()["codigo"] == "SESION_INVALIDA"


def test_SE07_logout_idempotente_si_ya_revocada(client, crear_usuario):
    u = crear_usuario()
    refresh_1 = _login(client, u.correo).json()["refresh_token"]
    assert client.post("/api/v1/auth/logout", json={"refresh_token": refresh_1}).status_code == 204
    assert client.post("/api/v1/auth/logout", json={"refresh_token": refresh_1}).status_code == 204


def test_SE08_logout_all_revoca_solo_sesiones_del_usuario(client, crear_usuario):
    u1 = crear_usuario()
    u2 = crear_usuario()
    l1_a = _login(client, u1.correo).json()
    l1_b = _login(client, u1.correo).json()
    l2 = _login(client, u2.correo).json()

    r_all = client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {l1_a['access_token']}"},
    )
    assert r_all.status_code == 204

    assert client.post("/api/v1/auth/refresh", json={"refresh_token": l1_a["refresh_token"]}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": l1_b["refresh_token"]}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": l2["refresh_token"]}).status_code == 200


def test_SE09_password_change_revoca_sesiones_previas(client, crear_usuario):
    u = crear_usuario()
    login_data = _login(client, u.correo).json()

    r_chg = client.post(
        "/api/v1/auth/password/change",
        headers={"Authorization": f"Bearer {login_data['access_token']}"},
        json={"password_actual": "ClaveSegura123", "password_nueva": "NuevaClave456"},
    )
    assert r_chg.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": login_data["refresh_token"]}).status_code == 401


def test_SE10_password_reset_revoca_sesiones_previas(client, db, crear_usuario, correos_enviados):
    u = crear_usuario()
    refresh_1 = _login(client, u.correo).json()["refresh_token"]

    client.post("/api/v1/auth/password/forgot", json={"correo": u.correo})
    token_rec = correos_enviados[-1]["token"]
    assert token_rec

    r_reset = client.post(
        "/api/v1/auth/password/reset",
        json={"token": token_rec, "nueva_password": "ResetClave456"},
    )
    assert r_reset.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1}).status_code == 401


def test_SE11_inactivar_usuario_admin_revoca_sesiones(client, crear_usuario):
    admin = crear_usuario(rol="administrador")
    u = crear_usuario(rol="pasajero")
    refresh_1 = _login(client, u.correo).json()["refresh_token"]

    r_inact = client.patch(
        f"/api/v1/admin/usuarios/{u.id}/estado",
        json={"estado": "inactivo"},
        headers={"Authorization": f"Bearer {create_access_token(admin, 30)}"},
    )
    assert r_inact.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1}).status_code == 401


def test_SE12_cambio_par14_cambia_expira_en_siguiente_login(client, db, crear_usuario):
    u = crear_usuario()
    db.get(ParametroSistema, "token_refresh_dias").valor = "3"
    db.flush()

    ahora_antes = datetime.now(UTC)
    refresh_1 = _login(client, u.correo).json()["refresh_token"]
    hash_1 = hashlib.sha256(refresh_1.encode("utf-8")).hexdigest()
    sesion = db.scalar(select(Sesion).where(Sesion.refresh_token_hash == hash_1))
    diff_dias = (sesion.expira_en - ahora_antes).total_seconds() / 86400
    assert 2.99 <= diff_dias <= 3.01
