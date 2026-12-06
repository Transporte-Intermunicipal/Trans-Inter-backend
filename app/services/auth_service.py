import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from app.models import TokenUsuario, Usuario
from app.services.auditoria_service import registrar_auditoria
from app.services.notificacion_service import encolar_notificacion
from app.services.parametros import obtener_parametro
from app.services.password_policy import validar_password
from app.services.sesion_service import crear_sesion, revocar_todas_sesiones


class AuthServiceError(Exception):
    def __init__(self, status_code: int, detail: str, codigo: str | None = None):
        self.status_code = status_code
        self.detail = detail
        self.codigo = codigo
        super().__init__(detail)


def _now():
    return datetime.now(UTC)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _invalid_credentials():
    return AuthServiceError(401, "Credenciales inválidas")


def _crear_token_y_encolar_verificacion(
    db: Session,
    *,
    usuario: Usuario,
    ahora: datetime,
) -> None:
    minutos = obtener_parametro(db, "token_recuperacion_min", int)
    token_plano = secrets.token_urlsafe(32)
    db.add(
        TokenUsuario(
            usuario_id=usuario.id,
            tipo="verificacion",
            token_hash=_hash_token(token_plano),
            expira_en=ahora + timedelta(minutes=minutos),
            creado_en=ahora,
            actualizado_en=ahora,
        )
    )
    frontend_url = get_settings().frontend_url.rstrip("/")
    enlace = f"{frontend_url}/verificar-correo#token={token_plano}"
    encolar_notificacion(
        db,
        tipo="registro",
        destinatario=usuario.correo,
        usuario_id=usuario.id,
        carga={"nombre": usuario.nombre, "enlace": enlace},
    )


def registrar_usuario(db: Session, datos):
    """Registra un pasajero en estado pendiente_verificacion y encola verificación (RN-CUE-14)."""
    if not datos.aceptar_terminos:
        raise AuthServiceError(422, "Debes aceptar los términos y condiciones")

    longitud_minima = obtener_parametro(db, "password_longitud_min", int)
    try:
        validar_password(datos.password, longitud_minima)
    except ValueError as error:
        raise AuthServiceError(422, str(error))

    correo = str(datos.correo).strip().lower()
    documento = datos.numero_documento.strip().upper()
    ahora = _now()

    usuario = Usuario(
        nombre=datos.nombre.strip(),
        tipo_documento=datos.tipo_documento,
        numero_documento=documento,
        correo=correo,
        telefono=datos.telefono,
        password_hash=hash_password(datos.password),
        rol="pasajero",
        estado="pendiente_verificacion",
        intentos_fallidos=0,
        terminos_aceptados_en=ahora,
        creado_en=ahora,
        actualizado_en=ahora,
    )

    try:
        db.add(usuario)
        db.flush()
        _crear_token_y_encolar_verificacion(db, usuario=usuario, ahora=ahora)
        registrar_auditoria(
            db,
            actor_tipo="usuario",
            usuario_id=usuario.id,
            entidad="usuario",
            entidad_id=usuario.id,
            accion="registrar",
            valores_nuevos={"rol": "pasajero", "estado": "pendiente_verificacion"},
            creado_en=ahora,
        )
        db.commit()
        db.refresh(usuario)
        return usuario
    except IntegrityError as error:
        db.rollback()
        raise AuthServiceError(
            409, "El correo o documento ya se encuentra registrado"
        ) from error


def verificar_correo(db: Session, token: str) -> dict[str, str]:
    """Consume atómicamente el token de verificación y activa la cuenta (RN-CUE-14)."""
    ahora = _now()
    token_hash = _hash_token(token)

    usuario_id = db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.token_hash == token_hash,
            TokenUsuario.tipo == "verificacion",
            TokenUsuario.usado_en.is_(None),
            TokenUsuario.expira_en > ahora,
        )
        .values(usado_en=ahora, actualizado_en=ahora)
        .returning(TokenUsuario.usuario_id)
    ).scalar_one_or_none()

    if usuario_id is None:
        raise AuthServiceError(
            400,
            "Token de verificación inválido o expirado",
            codigo="TOKEN_VERIFICACION_INVALIDO",
        )

    usuario = db.scalar(
        select(Usuario).where(Usuario.id == usuario_id).with_for_update()
    )
    if usuario is None:
        db.rollback()
        raise AuthServiceError(
            400,
            "Token de verificación inválido o expirado",
            codigo="TOKEN_VERIFICACION_INVALIDO",
        )

    estado_anterior = usuario.estado
    if usuario.estado == "pendiente_verificacion":
        usuario.estado = "activo"
        usuario.actualizado_en = ahora

    db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.usuario_id == usuario.id,
            TokenUsuario.tipo == "verificacion",
            TokenUsuario.usado_en.is_(None),
        )
        .values(usado_en=ahora, actualizado_en=ahora)
    )
    registrar_auditoria(
        db,
        actor_tipo="usuario",
        usuario_id=usuario.id,
        entidad="usuario",
        entidad_id=usuario.id,
        accion="verificar_correo",
        valores_anteriores={"estado": estado_anterior},
        valores_nuevos={"estado": usuario.estado},
        creado_en=ahora,
    )
    db.commit()
    return {"detail": "Correo verificado correctamente"}


def reenviar_verificacion(db: Session, correo: str) -> None:
    """Reenvía enlace de verificación solo si la cuenta está pendiente_verificacion."""
    correo_limpio = correo.strip().lower()
    usuario = db.scalar(
        select(Usuario).where(func.lower(Usuario.correo) == correo_limpio)
    )
    if usuario is None or usuario.estado != "pendiente_verificacion":
        return

    ahora = _now()
    db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.usuario_id == usuario.id,
            TokenUsuario.tipo == "verificacion",
            TokenUsuario.usado_en.is_(None),
        )
        .values(usado_en=ahora, actualizado_en=ahora)
    )
    _crear_token_y_encolar_verificacion(db, usuario=usuario, ahora=ahora)
    db.commit()


def iniciar_sesion(
    db: Session,
    correo: str,
    password: str,
    *,
    ip: str | None = None,
):
    """Autentica un usuario, exige verificación (RN-CUE-14) y crea sesión con refresh token."""
    correo = correo.strip().lower()

    usuario = db.scalar(
        select(Usuario)
        .where(func.lower(Usuario.correo) == correo)
        .with_for_update()
    )

    if usuario is None:
        verify_password(password, _FAKE_HASH)
        raise _invalid_credentials()

    password_correcta = verify_password(password, usuario.password_hash)
    ahora = _now()

    if usuario.estado == "inactivo":
        raise _invalid_credentials()

    if usuario.bloqueado_hasta and usuario.bloqueado_hasta > ahora:
        raise _invalid_credentials()

    if not password_correcta:
        max_intentos = obtener_parametro(db, "login_intentos_max", int)
        minutos_bloqueo = obtener_parametro(db, "login_bloqueo_min", int)
        se_bloquea = usuario.intentos_fallidos + 1 >= max_intentos

        nuevo_bloqueo = case(
            (
                Usuario.intentos_fallidos + 1 >= max_intentos,
                ahora + timedelta(minutes=minutos_bloqueo),
            ),
            else_=None,
        )
        nuevos_intentos = case(
            (Usuario.intentos_fallidos + 1 >= max_intentos, 0),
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
        if se_bloquea:
            registrar_auditoria(
                db,
                actor_tipo="sistema",
                entidad="usuario",
                entidad_id=usuario.id,
                accion="bloquear_cuenta_intentos",
                valores_nuevos={
                    "intentos_max": max_intentos,
                    "minutos_bloqueo": minutos_bloqueo,
                },
                ip=ip,
                creado_en=ahora,
            )
        db.commit()
        raise _invalid_credentials()

    if usuario.estado == "pendiente_verificacion":
        raise AuthServiceError(
            403,
            "Debes verificar tu correo electrónico antes de iniciar sesión.",
            codigo="CORREO_NO_VERIFICADO",
        )

    if usuario.estado != "activo":
        raise _invalid_credentials()

    minutos_token = obtener_parametro(db, "token_acceso_min", int)
    usuario.intentos_fallidos = 0
    usuario.bloqueado_hasta = None
    usuario.ultimo_login_en = ahora

    refresh_token, _ = crear_sesion(db, usuario=usuario, ip=ip, ahora=ahora)
    db.commit()
    db.refresh(usuario)

    token = create_access_token(usuario, minutos_token)

    return {
        "access_token": token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": minutos_token * 60,
        "usuario": usuario,
    }


def solicitar_recuperacion(db: Session, correo: str):
    """Genera un token de recuperación y encola correo en notificacion (RN-NOT-01)."""
    correo = correo.strip().lower()

    usuario = db.scalar(
        select(Usuario).where(func.lower(Usuario.correo) == correo)
    )
    if usuario is None:
        return None

    minutos = obtener_parametro(db, "token_recuperacion_min", int)
    ahora = _now()

    db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.usuario_id == usuario.id,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
        )
        .values(usado_en=ahora, actualizado_en=ahora)
    )

    token_plano = secrets.token_urlsafe(32)
    registro = TokenUsuario(
        usuario_id=usuario.id,
        tipo="recuperacion",
        token_hash=_hash_token(token_plano),
        expira_en=ahora + timedelta(minutes=minutos),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(registro)
    db.flush()

    frontend_url = get_settings().frontend_url.rstrip("/")
    enlace = f"{frontend_url}/restablecer-password#token={token_plano}"
    encolar_notificacion(
        db,
        tipo="recuperacion",
        destinatario=usuario.correo,
        usuario_id=usuario.id,
        carga={"nombre": usuario.nombre, "enlace": enlace},
    )
    db.commit()

    return usuario.correo, token_plano


def restablecer_password(
    db: Session,
    token: str,
    nueva_password: str,
):
    """Consume atómicamente el token, cambia contraseña y revoca sesiones (RN-CUE-11)."""
    longitud_minima = obtener_parametro(db, "password_longitud_min", int)
    try:
        validar_password(nueva_password, longitud_minima)
    except ValueError as error:
        raise AuthServiceError(422, str(error))

    ahora = _now()
    token_hash = _hash_token(token)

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

    resultado = db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.token_hash == token_hash,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
            TokenUsuario.expira_en > ahora,
        )
        .values(usado_en=ahora, actualizado_en=ahora)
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

    db.execute(
        update(TokenUsuario)
        .where(
            TokenUsuario.usuario_id == usuario.id,
            TokenUsuario.tipo == "recuperacion",
            TokenUsuario.usado_en.is_(None),
        )
        .values(usado_en=ahora, actualizado_en=ahora)
    )
    revocar_todas_sesiones(db, usuario.id, ahora=ahora)
    registrar_auditoria(
        db,
        actor_tipo="usuario",
        usuario_id=usuario.id,
        entidad="usuario",
        entidad_id=usuario.id,
        accion="restablecer_password",
        creado_en=ahora,
    )
    db.commit()


def cambiar_password(
    db: Session,
    usuario: Usuario,
    password_actual: str,
    nueva_password: str,
):
    """Cambia la contraseña, revoca sesiones activas e invalida JWT anteriores (RN-CUE-11)."""
    if not verify_password(password_actual, usuario.password_hash):
        raise AuthServiceError(400, "La contraseña actual es incorrecta")

    if verify_password(nueva_password, usuario.password_hash):
        raise AuthServiceError(
            422, "La nueva contraseña debe ser diferente a la actual"
        )

    longitud_minima = obtener_parametro(db, "password_longitud_min", int)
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
        .values(usado_en=ahora, actualizado_en=ahora)
    )
    revocar_todas_sesiones(db, usuario.id, ahora=ahora)
    registrar_auditoria(
        db,
        actor_tipo="usuario",
        usuario_id=usuario.id,
        entidad="usuario",
        entidad_id=usuario.id,
        accion="cambiar_password",
        creado_en=ahora,
    )

    minutos_token = obtener_parametro(db, "token_acceso_min", int)
    db.commit()
    db.refresh(usuario)

    nuevo_token = create_access_token(usuario, minutos_token)

    return {
        "access_token": nuevo_token,
        "token_type": "bearer",
        "expires_in": minutos_token * 60,
        "usuario": usuario,
    }


_FAKE_HASH = hash_password(secrets.token_urlsafe(32))
