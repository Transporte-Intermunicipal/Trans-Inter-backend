from types import SimpleNamespace

from app.core.security import (
    hash_password,
    verify_password,
    password_fingerprint,
    create_access_token,
    decode_access_token,
)


def test_hash_password_generates_argon2_hash():
    hashed = hash_password("ClaveSegura123")
    assert hashed.startswith("$argon2")


def test_verify_password_accepts_correct_password():
    hashed = hash_password("ClaveSegura123")
    assert verify_password("ClaveSegura123", hashed) is True


def test_verify_password_rejects_incorrect_password():
    hashed = hash_password("ClaveSegura123")
    assert verify_password("ClaveIncorrecta123", hashed) is False


def test_verify_password_handles_invalid_hash():
    assert verify_password("ClaveSegura123", "hash_invalido") is False


def test_password_fingerprint_is_deterministic():
    hashed = hash_password("ClaveSegura123")
    assert password_fingerprint(hashed) == password_fingerprint(hashed)


def test_password_fingerprint_has_16_characters():
    hashed = hash_password("ClaveSegura123")
    assert len(password_fingerprint(hashed)) == 16


def test_access_token_can_be_created_and_decoded():
    user = SimpleNamespace(
        id=1,
        rol="pasajero",
        password_hash=hash_password("ClaveSegura123"),
    )

    token = create_access_token(user, expires_minutes=30)
    payload = decode_access_token(token)

    assert payload is not None
    assert payload["sub"] == "1"
    assert payload["rol"] == "pasajero"
