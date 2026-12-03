
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import (
    create_access_token,
    hash_password,
    password_fingerprint,
    verify_password,
)
from app.models import TokenUsuario, Usuario
from app.services.parametros import obtener_parametro
from app.services.password_policy import validar_password


class AuthServiceError(Exception):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _now():
    return datetime.now(timezone.utc)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _invalid_credentials():
    return AuthServiceError(401, "Credenciales inválidas")


def registrar_usuario(db: Session, datos):
    """Registra un pasajero con contraseña protegida."""

    if not datos.aceptar_terminos:
        raise AuthServiceError(422, "Debes aceptar los términos y condiciones")

    longitud_minima = obtener_parametro(
        db, "password_longitud_min", int
    )

    try:
        validar_password(datos.password, longitud_minima)
    except ValueError as error:
        raise AuthServiceError(422, str(error))

    correo = str(datos.correo).strip().lower()
    documento = datos.numero_documento.strip().upper()

    usuario = Usuario(
        nombre=datos.nombre.strip(),
        tipo_documento=datos.tipo_documento,
        numero_documento=documento,
        correo=correo,
        telefono=datos.telefono,
        password_hash=hash_password(datos.password),
        rol="pasajero",
        estado="activo",
        intentos_fallidos=0,
        terminos_aceptados_en=_now(),
    )

    try:
        db.add(usuario)
        db.commit()
        db.refresh(usuario)
        return usuario
    except IntegrityError as error:
        db.rollback()
        raise AuthServiceError(
            409, "El correo o documento ya se encuentra registrado"
        ) from error


def iniciar_sesion(db: Session, correo: str, password: str):
    """Autentica un usuario y aplica bloqueo por intentos fallidos."""

    correo = correo.strip().lower()

    usuario = db.scalar(
        select(Usuario)
        .where(func.lower(Usuario.correo) == correo)
        .with_for_update()
    )

    if usuario is None:
        # Verificación ficticia para reducir diferencias de tiempo.
        verify_password(password, _FAKE_HASH)
        raise _invalid_credentials()

    password_correcta = verify_password(password, usuario.password_hash)

    ahora = _now()

    if usuario.estado != "activo":
        raise _invalid_credentials()

    if usuario.bloqueado_hasta and usuario.bloqueado_hasta > ahora:
        raise _invalid_credentials()

    if not password_correcta:
        max_intentos = obtener_parametro(
            db, "login_intentos_max", int
        )
        minutos_bloqueo = obtener_parametro(
            db, "login_bloqueo_min", int
        )

        # Incremento atómico y reinicio del contador cuando se bloquea.
        nuevo_bloqueo = case(
            (
                Usuario.intentos_fallidos + 1 >= max_intentos,
                ahora + timedelta(minutes=minutos_bloqueo),
            ),
            else_=None,
        )

        nuevos_intentos = case(
            (
                Usuario.intentos_fallidos + 1 >= max_intentos,
                0,
            ),
            else_=Usuario.intentos_fallidos + 1,
        )

        db.execute(
            update(Usuario)
            .where(Usuario.id == usuario.id)
            .values(
                intentos_fallidos=nuevos_intentos,
                bloqueado_hasta=nuevo_bloqueo,
            )
        )
        db.commit()
        raise _invalid_credentials()

    minutos_token = obtener_parametro(
        db, "token_acceso_min", int
    )

    usuario.intentos_fallidos = 0
    usuario.bloqueado_hasta = None
    usuario.ultimo_login_en = ahora

    db.commit()
    db.refresh(usuario)

    token = create_access_token(usuario, minutos_token)

    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": minutos_token * 60,
        "usuario": usuario,
    }


def solicitar_recuperacion(db: Session, correo: str):
    """Genera un token de recuperación de un solo uso."""

    correo = correo.strip().lower()

    usuario = db.scalar(
        select(Usuario).where(func.lower(Usuario.correo) == correo)
    )

    if usuario is None:
        return None

    minutos = obtener_parametro(
        db, "token_recuperacion_min", int
    )

    ahora = _now()

    db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.usuario_id == usuario.id,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
        )
        .values(usado_en=ahora)
    )

    token_plano = secrets.token_urlsafe(32)

    registro = TokenUsuario(
        usuario_id=usuario.id,
        tipo="recuperacion",
        token_hash=_hash_token(token_plano),
        expira_en=ahora + timedelta(minutes=minutos),
    )

    db.add(registro)
    db.commit()

    # El token plano solo se entrega al servicio de correo.
    return usuario.correo, token_plano


def restablecer_password(
    db: Session,
    token: str,
    nueva_password: str,
):
    """Consume atómicamente el token y cambia la contraseña."""

    longitud_minima = obtener_parametro(
        db, "password_longitud_min", int
    )

    try:
        validar_password(nueva_password, longitud_minima)
    except ValueError as error:
        raise AuthServiceError(422, str(error))

    ahora = _now()
    token_hash = _hash_token(token)

    # Primero verificamos que el token sea potencialmente válido.
    token_existente = db.scalar(
        select(TokenUsuario).where(
            TokenUsuario.token_hash == token_hash,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
            TokenUsuario.expira_en > ahora,
        )
    )

    if token_existente is None:
        raise AuthServiceError(400, "Token inválido o expirado")

    # Consumo atómico: solo una petición puede utilizar el token.
    resultado = db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.token_hash == token_hash,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
            TokenUsuario.expira_en > ahora,
        )
        .values(usado_en=ahora)
        .returning(TokenUsuario.usuario_id)
    ).scalar_one_or_none()

    if resultado is None:
        db.rollback()
        raise AuthServiceError(400, "Token inválido o expirado")

    usuario = db.get(Usuario, resultado)

    if usuario is None:
        db.rollback()
        raise AuthServiceError(400, "Token inválido o expirado")

    usuario.password_hash = hash_password(nueva_password)
    usuario.intentos_fallidos = 0
    usuario.bloqueado_hasta = None

    # Invalidar cualquier otro token de recuperación pendiente.
    db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.usuario_id == usuario.id,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
        )
        .values(usado_en=ahora)
    )

    db.commit()


def cambiar_password(
    db: Session,
    usuario: Usuario,
    password_actual: str,
    nueva_password: str,
):
    """Cambia la contraseña e invalida los JWT anteriores."""

    if not verify_password(password_actual, usuario.password_hash):
        raise AuthServiceError(400, "La contraseña actual es incorrecta")

    if verify_password(nueva_password, usuario.password_hash):
        raise AuthServiceError(
            422, "La nueva contraseña debe ser diferente a la actual"
        )

    longitud_minima = obtener_parametro(
        db, "password_longitud_min", int
    )

    try:
        validar_password(nueva_password, longitud_minima)
    except ValueError as error:
        raise AuthServiceError(422, str(error))

    ahora = _now()

    usuario.password_hash = hash_password(nueva_password)
    usuario.intentos_fallidos = 0
    usuario.bloqueado_hasta = None

    db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.usuario_id == usuario.id,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
        )
        .values(usado_en=ahora)
    )

    minutos_token = obtener_parametro(
        db, "token_acceso_min", int
    )

    db.commit()
    db.refresh(usuario)

    nuevo_token = create_access_token(usuario, minutos_token)

    return {
        "access_token": nuevo_token,
        "token_type": "bearer",
        "expires_in": minutos_token * 60,
        "usuario": usuario,
    }


# Hash ficticio para verificaciones de correos inexistentes.
_FAKE_HASH = hash_password(secrets.token_urlsafe(32))

