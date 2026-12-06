import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.models import Sesion, Usuario
from app.services.parametros import obtener_parametro
from app.utils.fechas import ahora_utc


def hash_refresh_token(refresh_token: str) -> str:
    """Calcula el digest SHA-256 hex para almacenar o buscar el refresh token."""
    return hashlib.sha256(refresh_token.encode("utf-8")).hexdigest()


def _leer_entero(db: Session, clave: str, default: int) -> int:
    try:
        return obtener_parametro(db, clave, int)
    except ValueError:
        return default


def crear_sesion(
    db: Session,
    *,
    usuario: Usuario,
    ip: str | None = None,
    ahora: datetime | None = None,
) -> tuple[str, Sesion]:
    """Crea una fila en sesion con refresh token hash y devuelve el token plano."""
    instante = ahora if ahora is not None else ahora_utc()
    dias = _leer_entero(db, "token_refresh_dias", 7)
    refresh_plano = secrets.token_urlsafe(48)
    sesion = Sesion(
        usuario_id=usuario.id,
        refresh_token_hash=hash_refresh_token(refresh_plano),
        expira_en=instante + timedelta(days=dias),
        revocada_en=None,
        ip=ip[:45] if ip else None,
        creado_en=instante,
        actualizado_en=instante,
    )
    db.add(sesion)
    db.flush()
    return refresh_plano, sesion


def rotar_sesion(
    db: Session,
    *,
    refresh_token: str,
    ip: str | None = None,
    ahora: datetime | None = None,
) -> dict | None:
    """Valida, revoca la sesión recibida y emite un nuevo par access + refresh (RN-CUE-09)."""
    instante = ahora if ahora is not None else ahora_utc()
    token_hash = hash_refresh_token(refresh_token)

    sesion = db.scalar(
        select(Sesion)
        .where(Sesion.refresh_token_hash == token_hash)
        .with_for_update()
    )
    if (
        sesion is None
        or sesion.revocada_en is not None
        or sesion.expira_en <= instante
    ):
        return None

    usuario = db.scalar(
        select(Usuario)
        .where(Usuario.id == sesion.usuario_id)
        .with_for_update()
    )
    if usuario is None or usuario.estado != "activo":
        return None

    sesion.revocada_en = instante
    nuevo_refresh, _ = crear_sesion(db, usuario=usuario, ip=ip, ahora=instante)
    minutos_acceso = _leer_entero(db, "token_acceso_min", 30)
    db.commit()
    db.refresh(usuario)

    return {
        "access_token": create_access_token(usuario, minutos_acceso),
        "refresh_token": nuevo_refresh,
        "token_type": "bearer",
        "expires_in": minutos_acceso * 60,
        "usuario": usuario,
    }


def revocar_sesion(
    db: Session,
    *,
    refresh_token: str,
    ahora: datetime | None = None,
) -> None:
    """Revoca de forma idempotente la sesión asociada al refresh_token recibido."""
    instante = ahora if ahora is not None else ahora_utc()
    token_hash = hash_refresh_token(refresh_token)
    db.execute(
        update(Sesion)
        .where(
            Sesion.refresh_token_hash == token_hash,
            Sesion.revocada_en.is_(None),
        )
        .values(revocada_en=instante, actualizado_en=instante)
    )
    db.commit()


def revocar_todas_sesiones(
    db: Session,
    usuario_id: int,
    *,
    ahora: datetime | None = None,
) -> int:
    """Revoca todas las sesiones activas del usuario dentro de la transacción actual."""
    instante = ahora if ahora is not None else ahora_utc()
    resultado = db.execute(
        update(Sesion)
        .where(
            Sesion.usuario_id == usuario_id,
            Sesion.revocada_en.is_(None),
        )
        .values(revocada_en=instante, actualizado_en=instante)
    )
    return int(resultado.rowcount or 0)
