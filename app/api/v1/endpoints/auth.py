
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models import Usuario
from app.schemas.auth import (
    RegisterRequest,
    LoginRequest,
    UserResponse,
    TokenResponse,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    ChangePasswordRequest,
    MessageResponse,
)
from app.services.auth_service import (
    AuthServiceError,
    registrar_usuario,
    iniciar_sesion,
    solicitar_recuperacion,
    restablecer_password,
    cambiar_password,
)
from app.services.email_service import enviar_correo_recuperacion


router = APIRouter(prefix="/auth", tags=["Autenticación"])


def manejar_error(error: AuthServiceError):
    raise HTTPException(
        status_code=error.status_code,
        detail=error.detail,
    )


@router.post("/register", response_model=UserResponse, status_code=201)
def register(
    datos: RegisterRequest,
    db: Session = Depends(get_db),
):
    try:
        return registrar_usuario(db, datos)
    except AuthServiceError as error:
        manejar_error(error)


@router.post("/login", response_model=TokenResponse)
def login(
    datos: LoginRequest,
    db: Session = Depends(get_db),
):
    try:
        return iniciar_sesion(db, datos.correo, datos.password)
    except AuthServiceError as error:
        manejar_error(error)


@router.get("/me", response_model=UserResponse)
def me(
    current_user: Usuario = Depends(get_current_user),
):
    return current_user


@router.post(
    "/password/forgot",
    response_model=MessageResponse,
    status_code=202,
)
def forgot_password(
    datos: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    try:
        resultado = solicitar_recuperacion(db, datos.correo)

        if resultado is not None:
            correo, token = resultado
            background_tasks.add_task(
                enviar_correo_recuperacion,
                correo,
                token,
            )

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
    db: Session = Depends(get_db),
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
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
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
