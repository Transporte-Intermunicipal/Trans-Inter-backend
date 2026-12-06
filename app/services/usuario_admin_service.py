from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio, obtener_nombre_restriccion
from app.core.security import hash_password
from app.models import Usuario
from app.schemas.admin import UsuarioAdminIn, UsuarioAdminUpdate
from app.services.auditoria_service import registrar_auditoria
from app.services.catalogo_validaciones import normalizar_texto
from app.services.parametros import obtener_parametro
from app.services.password_policy import validar_password
from app.services.sesion_service import revocar_todas_sesiones
from app.utils.fechas import ahora_utc
from app.utils.paginacion import Paginacion


def _escapar_like(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _traducir_error_integridad_usuario(error: IntegrityError) -> ErrorNegocio:
    restriccion = obtener_nombre_restriccion(error)
    if restriccion in ("uq_usuario_correo_lower", "uq_usuario_documento"):
        return ErrorNegocio(
            codigo="USUARIO_DUPLICADO",
            detail="Ya existe un usuario registrado con ese correo o documento.",
            status=409,
        )
    if restriccion and restriccion.startswith("ck_"):
        return ErrorNegocio(
            codigo="VALIDACION",
            detail="Los datos del usuario incumplen las restricciones del sistema.",
            status=422,
        )
    return ErrorNegocio(
        codigo="VALIDACION",
        detail="Error de integridad al guardar el usuario.",
        status=422,
    )


def listar_usuarios(
    db: Session,
    paginacion: Paginacion,
    *,
    rol: str | None = None,
    estado: str | None = None,
    q: str | None = None,
) -> tuple[list[Usuario], int]:
    """Lista usuarios ordenados por nombre e id con filtros opcionales."""
    filtros = []
    if rol is not None:
        filtros.append(Usuario.rol == rol)
    if estado is not None:
        filtros.append(Usuario.estado == estado)
    if q:
        q_norm = normalizar_texto(q)
        if q_norm:
            patron = f"%{_escapar_like(q_norm)}%"
            filtros.append(
                or_(
                    Usuario.nombre.ilike(patron, escape="\\"),
                    Usuario.correo.ilike(patron, escape="\\"),
                    Usuario.numero_documento.ilike(patron, escape="\\"),
                )
            )

    base = select(Usuario).where(*filtros)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    items = list(
        db.scalars(
            base.order_by(Usuario.nombre.asc(), Usuario.id.asc())
            .offset(paginacion.offset)
            .limit(paginacion.tamano)
        ).all()
    )
    return items, total


def obtener_usuario(db: Session, usuario_id: int) -> Usuario:
    """Obtiene el detalle de un usuario por id o responde 404."""
    usuario = db.get(Usuario, usuario_id)
    if usuario is None:
        raise ErrorNegocio(
            codigo="USUARIO_NO_ENCONTRADO",
            detail="Usuario no encontrado.",
            status=404,
        )
    return usuario


def crear_usuario(
    db: Session,
    datos: UsuarioAdminIn,
    *,
    actor_id: int | None = None,
) -> Usuario:
    """Crea un operador o administrador activo validando PAR-15 y unicidad."""
    longitud_minima = obtener_parametro(db, "password_longitud_min", int)
    try:
        validar_password(datos.password, longitud_minima)
    except ValueError as exc:
        raise ErrorNegocio(
            codigo="VALIDACION",
            detail=str(exc),
            status=422,
        ) from exc

    existe_duplicado = db.scalar(
        select(Usuario.id)
        .where(
            or_(
                func.lower(Usuario.correo) == datos.correo,
                (
                    (Usuario.tipo_documento == datos.tipo_documento)
                    & (Usuario.numero_documento == datos.numero_documento)
                ),
            )
        )
        .limit(1)
    )
    if existe_duplicado is not None:
        raise ErrorNegocio(
            codigo="USUARIO_DUPLICADO",
            detail="Ya existe un usuario registrado con ese correo o documento.",
            status=409,
        )

    usuario = Usuario(
        tipo_documento=datos.tipo_documento,
        numero_documento=datos.numero_documento,
        nombre=datos.nombre,
        correo=datos.correo,
        telefono=datos.telefono,
        password_hash=hash_password(datos.password),
        rol=datos.rol,
        estado="activo",
        intentos_fallidos=0,
        terminos_aceptados_en=ahora_utc(),
    )
    try:
        db.add(usuario)
        db.flush()
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="usuario",
            entidad_id=int(usuario.id),
            accion="crear_usuario",
            valores_nuevos={"rol": usuario.rol, "estado": usuario.estado},
        )
        db.commit()
        db.refresh(usuario)
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_usuario(error) from error

    return usuario


def editar_usuario(
    db: Session,
    usuario_id: int,
    datos: UsuarioAdminUpdate,
    *,
    actor_id: int | None = None,
) -> Usuario:
    """Edita parcialmente nombre y teléfono de un usuario existente."""
    usuario = db.scalar(
        select(Usuario).where(Usuario.id == usuario_id).with_for_update()
    )
    if usuario is None:
        raise ErrorNegocio(
            codigo="USUARIO_NO_ENCONTRADO",
            detail="Usuario no encontrado.",
            status=404,
        )

    anteriores = {"nombre": usuario.nombre, "telefono": usuario.telefono}
    if "nombre" in datos.model_fields_set and datos.nombre is not None:
        usuario.nombre = datos.nombre
    if "telefono" in datos.model_fields_set:
        usuario.telefono = datos.telefono
    usuario.actualizado_en = ahora_utc()

    registrar_auditoria(
        db,
        actor_tipo="usuario" if actor_id is not None else "sistema",
        usuario_id=actor_id,
        entidad="usuario",
        entidad_id=int(usuario.id),
        accion="editar_usuario",
        valores_anteriores=anteriores,
        valores_nuevos={"nombre": usuario.nombre, "telefono": usuario.telefono},
    )
    db.commit()
    db.refresh(usuario)
    return usuario


def cambiar_estado_usuario(
    db: Session,
    usuario_id: int,
    nuevo_estado: str,
    *,
    actor_id: int,
) -> Usuario:
    """Cambia estado entre activo e inactivo con bloqueo ordenado de administradores."""
    objetivo_preliminar = db.get(Usuario, usuario_id)
    if objetivo_preliminar is None:
        raise ErrorNegocio(
            codigo="USUARIO_NO_ENCONTRADO",
            detail="Usuario no encontrado.",
            status=404,
        )

    if nuevo_estado == "inactivo" and usuario_id == actor_id:
        raise ErrorNegocio(
            codigo="AUTO_DESACTIVACION_PROHIBIDA",
            detail="Un administrador no puede inactivar su propia cuenta.",
            status=409,
        )

    admins_activos_ids: list[int] = []
    if (
        nuevo_estado == "inactivo"
        and objetivo_preliminar.rol == "administrador"
        and objetivo_preliminar.estado == "activo"
    ):
        # Bloquear administradores activos en orden ascendente de id antes de tocar
        # la fila objetivo evita interbloqueos cuando dos admins se inactivan en paralelo.
        admins_activos_ids = list(
            db.scalars(
                select(Usuario.id)
                .where(
                    Usuario.rol == "administrador",
                    Usuario.estado == "activo",
                )
                .order_by(Usuario.id.asc())
                .with_for_update()
            ).all()
        )

    usuario = db.scalar(
        select(Usuario).where(Usuario.id == usuario_id).with_for_update()
    )
    if usuario is None:
        raise ErrorNegocio(
            codigo="USUARIO_NO_ENCONTRADO",
            detail="Usuario no encontrado.",
            status=404,
        )

    if usuario.estado == nuevo_estado:
        return usuario

    if nuevo_estado == "inactivo":
        if usuario.estado == "pendiente_verificacion":
            raise ErrorNegocio(
                codigo="TRANSICION_ESTADO_INVALIDA",
                detail="No se puede inactivar un usuario pendiente de verificación.",
                status=409,
            )
        if (
            usuario.rol == "administrador"
            and usuario.estado == "activo"
            and len(admins_activos_ids) <= 1
        ):
            raise ErrorNegocio(
                codigo="ULTIMO_ADMINISTRADOR_ACTIVO",
                detail="No se puede inactivar el único administrador activo.",
                status=409,
            )
    elif usuario.estado not in ("activo", "inactivo"):
        raise ErrorNegocio(
            codigo="TRANSICION_ESTADO_INVALIDA",
            detail=f"Transición no permitida desde el estado '{usuario.estado}'.",
            status=409,
        )

    estado_anterior = usuario.estado
    ahora = ahora_utc()
    usuario.estado = nuevo_estado
    usuario.actualizado_en = ahora
    if nuevo_estado == "inactivo":
        revocar_todas_sesiones(db, usuario.id, ahora=ahora)
    registrar_auditoria(
        db,
        actor_tipo="usuario",
        usuario_id=actor_id,
        entidad="usuario",
        entidad_id=int(usuario.id),
        accion="cambiar_estado_usuario",
        valores_anteriores={"estado": estado_anterior},
        valores_nuevos={"estado": nuevo_estado},
        creado_en=ahora,
    )
    db.commit()
    db.refresh(usuario)
    return usuario
