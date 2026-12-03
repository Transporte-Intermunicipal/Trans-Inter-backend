
from collections.abc import Callable

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_access_token, password_fingerprint
from app.models import Usuario

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Usuario:
    """Obtiene y valida el usuario autenticado mediante JWT."""

    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="No autenticado",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None:
        raise unauthorized

    payload = decode_access_token(credentials.credentials)

    if not payload:
        raise unauthorized

    user_id = payload.get("sub")
    token_fingerprint = payload.get("pv")

    if not user_id or not token_fingerprint:
        raise unauthorized

    try:
        user = db.get(Usuario, int(user_id))
    except (ValueError, TypeError):
        raise unauthorized

    if user is None or user.estado != "activo":
        raise unauthorized

    if password_fingerprint(user.password_hash) != token_fingerprint:
        raise unauthorized

    return user


def require_roles(*roles: str) -> Callable:
    """Restringe el acceso a usuarios con determinados roles."""

    def role_checker(
        current_user: Usuario = Depends(get_current_user),
    ) -> Usuario:
        if current_user.rol not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permisos para realizar esta acción",
            )

        return current_user

    return role_checker
