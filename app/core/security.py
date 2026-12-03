
import hashlib
from datetime import datetime, timedelta, timezone

import jwt
from jwt import InvalidTokenError
from pwdlib import PasswordHash

from app.core.config import get_settings

password_hasher = PasswordHash.recommended()


def hash_password(password: str) -> str:
    """Genera un hash seguro de contraseña usando Argon2id."""
    return password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verifica una contraseña sin provocar errores por hashes inválidos."""
    try:
        return password_hasher.verify(plain_password, hashed_password)
    except Exception:
        return False


def password_fingerprint(password_hash: str) -> str:
    """Genera la huella que permite invalidar JWT anteriores."""
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


def create_access_token(
    user,
    expires_minutes: int,
) -> str:
    """Crea un JWT asociado al usuario y a su versión de contraseña."""
    settings = get_settings()

    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user.id),
        "rol": user.rol,
        "iat": now,
        "exp": now + timedelta(minutes=expires_minutes),
        "pv": password_fingerprint(user.password_hash),
    }

    return jwt.encode(
        payload,
        settings.secret_key,
        algorithm=settings.algorithm,
    )


def decode_access_token(token: str) -> dict | None:
    """Decodifica y valida un JWT."""
    settings = get_settings()

    try:
        return jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.algorithm],
        )
    except InvalidTokenError:
        return None
    except Exception:
        return None
