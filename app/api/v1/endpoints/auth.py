from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.errors import ErrorNegocio
from app.core.rate_limit import exigir_rate_limit_auth, obtener_ip_cliente
from app.models import Usuario
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    MessageResponse,
    RefreshIn,
    RegisterRequest,
    ResendVerificationIn,
    ResetPasswordRequest,
    TokenPairOut,
    TokenResponse,
    UserResponse,
    VerifyEmailIn,
    VerifyEmailOut,
)
from app.services.auth_service import (
    AuthServiceError,
    cambiar_password,
    iniciar_sesion,
    reenviar_verificacion,
    registrar_usuario,
    restablecer_password,
    solicitar_recuperacion,
    verificar_correo,
)
from app.services.sesion_service import (
    revocar_sesion,
    revocar_todas_sesiones,
    rotar_sesion,
)

DbSession = Annotated[Session, Depends(get_db)]
UsuarioActual = Annotated[Usuario, Depends(get_current_user)]

router = APIRouter(prefix="/auth", tags=["Autenticación"])


def manejar_error(error: AuthServiceError):
    if error.codigo is not None:
        raise ErrorNegocio(
            codigo=error.codigo,
            detail=error.detail,
            status=error.status_code,
        )
    raise HTTPException(
        status_code=error.status_code,
        detail=error.detail,
    )


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=201,
    dependencies=[Depends(exigir_rate_limit_auth)],
)
def register(
    datos: RegisterRequest,
    db: DbSession,
):
    try:
        return registrar_usuario(db, datos)
    except AuthServiceError as error:
        manejar_error(error)


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(exigir_rate_limit_auth)],
)
def login(
    datos: LoginRequest,
    request: Request,
    db: DbSession,
):
    try:
        ip = obtener_ip_cliente(request)
        return iniciar_sesion(db, datos.correo, datos.password, ip=ip)
    except AuthServiceError as error:
        manejar_error(error)


@router.post("/refresh", response_model=TokenPairOut)
def refresh(
    datos: RefreshIn,
    request: Request,
    db: DbSession,
):
    ip = obtener_ip_cliente(request)
    resultado = rotar_sesion(db, refresh_token=datos.refresh_token, ip=ip)
    if resultado is None:
        raise ErrorNegocio(
            codigo="SESION_INVALIDA",
            detail="Sesión inválida, revocada o expirada.",
            status=401,
        )
    return resultado


@router.post("/logout", status_code=204)
def logout(
    datos: RefreshIn,
    db: DbSession,
):
    revocar_sesion(db, refresh_token=datos.refresh_token)
    return Response(status_code=204)


@router.post("/logout-all", status_code=204)
def logout_all(
    db: DbSession,
    current_user: UsuarioActual,
):
    revocar_todas_sesiones(db, current_user.id)
    db.commit()
    return Response(status_code=204)


@router.post("/verify-email", response_model=VerifyEmailOut)
def verify_email(
    datos: VerifyEmailIn,
    db: DbSession,
):
    try:
        return verificar_correo(db, datos.token)
    except AuthServiceError as error:
        manejar_error(error)


@router.post(
    "/resend-verification",
    response_model=MessageResponse,
    status_code=202,
    dependencies=[Depends(exigir_rate_limit_auth)],
)
def resend_verification(
    datos: ResendVerificationIn,
    db: DbSession,
):
    reenviar_verificacion(db, datos.correo)
    return {
        "mensaje": (
            "Si la cuenta existe y está pendiente de verificación, "
            "recibirás un nuevo enlace por correo."
        )
    }


@router.get("/me", response_model=UserResponse)
def me(
    current_user: UsuarioActual,
):
    return current_user


@router.post(
    "/password/forgot",
    response_model=MessageResponse,
    status_code=202,
    dependencies=[Depends(exigir_rate_limit_auth)],
)
def forgot_password(
    datos: ForgotPasswordRequest,
    db: DbSession,
):
    try:
        solicitar_recuperacion(db, datos.correo)
        return {
            "mensaje": (
                "Si el correo está registrado, recibirás instrucciones "
                "para recuperar tu contraseña."
            )
        }
    except AuthServiceError as error:
        manejar_error(error)


@router.post("/password/reset", response_model=MessageResponse)
def reset_password(
    datos: ResetPasswordRequest,
    db: DbSession,
):
    try:
        restablecer_password(
            db,
            datos.token,
            datos.nueva_password,
        )
        return {"mensaje": "Contraseña restablecida correctamente"}
    except AuthServiceError as error:
        manejar_error(error)


@router.post("/password/change")
def change_password(
    datos: ChangePasswordRequest,
    db: DbSession,
    current_user: UsuarioActual,
):
    try:
        resultado = cambiar_password(
            db,
            current_user,
            datos.password_actual,
            datos.nueva_password,
        )
        return {
            "access_token": resultado["access_token"],
            "token_type": resultado["token_type"],
            "expires_in": resultado["expires_in"],
        }
    except AuthServiceError as error:
        manejar_error(error)
