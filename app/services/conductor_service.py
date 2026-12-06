from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio, obtener_nombre_restriccion
from app.models import Conductor, Viaje
from app.schemas.flota import (
    ConductorDetalleOut,
    ConductorIn,
    ConductorOut,
    ConductorUpdate,
    LicenciaEstadoOut,
)
from app.services.auditoria_service import registrar_auditoria
from app.services.catalogo_validaciones import normalizar_texto
from app.services.flota_validaciones import categoria_habilitada, estado_documento
from app.services.parametros import obtener_parametro
from app.services.vigencia import obtener_categorias_habilitadas
from app.utils.fechas import hoy_bogota
from app.utils.paginacion import Paginacion


def _escapar_like(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _traducir_error_integridad_conductor(error: IntegrityError) -> ErrorNegocio:
    restriccion = obtener_nombre_restriccion(error)
    if restriccion == "uq_conductor_documento":
        return ErrorNegocio(
            codigo="CONDUCTOR_DUPLICADO",
            detail="Ya existe un conductor con ese tipo y número de documento.",
            status=409,
        )
    if restriccion and restriccion.startswith("ck_"):
        return ErrorNegocio(
            codigo="VALIDACION",
            detail="Los datos del conductor incumplen las restricciones del sistema.",
            status=422,
        )
    return ErrorNegocio(
        codigo="VALIDACION",
        detail="Error de integridad al guardar el conductor.",
        status=422,
    )


def _construir_detalle_conductor(
    db: Session,
    conductor: Conductor,
    *,
    hoy: date | None = None,
) -> ConductorDetalleOut:
    if hoy is None:
        hoy = hoy_bogota()
    alerta_dias = obtener_parametro(db, "documentos_alerta_dias", int)
    estado_lic, dias = estado_documento(conductor.vencimiento_licencia, hoy, alerta_dias)
    return ConductorDetalleOut(
        id=conductor.id,
        tipo_documento=conductor.tipo_documento,
        numero_documento=conductor.numero_documento,
        nombre=conductor.nombre,
        telefono=conductor.telefono,
        numero_licencia=conductor.numero_licencia,
        categoria_licencia=conductor.categoria_licencia,
        vencimiento_licencia=conductor.vencimiento_licencia,
        estado=conductor.estado,
        licencia=LicenciaEstadoOut(estado=estado_lic, dias_restantes=dias or 0),
    )


def _validar_categoria_par21(db: Session, categoria: str) -> None:
    habilitadas = obtener_categorias_habilitadas(db)
    if not categoria_habilitada(categoria, habilitadas):
        raise ErrorNegocio(
            codigo="CATEGORIA_NO_HABILITADA",
            detail="La categoría de licencia no está habilitada para el servicio.",
            status=422,
            detalles={"habilitadas": sorted(habilitadas)},
        )


def _verificar_duplicado_conductor(
    db: Session,
    tipo_documento: str,
    numero_documento: str,
    *,
    excluir_id: int | None = None,
) -> None:
    stmt = select(Conductor.id).where(
        Conductor.tipo_documento == tipo_documento,
        Conductor.numero_documento == numero_documento,
    )
    if excluir_id is not None:
        stmt = stmt.where(Conductor.id != excluir_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise ErrorNegocio(
            codigo="CONDUCTOR_DUPLICADO",
            detail="Ya existe un conductor con ese tipo y número de documento.",
            status=409,
        )


def listar_conductores(
    db: Session,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
    q: str | None = None,
    licencia_por_vencer: bool | None = None,
    hoy: date | None = None,
) -> tuple[list[ConductorOut], int]:
    """Lista conductores ordenados por nombre e id con filtros."""
    if hoy is None:
        hoy = hoy_bogota()

    filtros = []
    if estado is not None:
        filtros.append(Conductor.estado == estado)
    if q:
        q_norm = normalizar_texto(q)
        if q_norm:
            patron = f"%{_escapar_like(q_norm)}%"
            filtros.append(
                or_(
                    Conductor.nombre.ilike(patron, escape="\\"),
                    Conductor.numero_documento.ilike(patron, escape="\\"),
                )
            )
    if licencia_por_vencer is not None:
        alerta_dias = obtener_parametro(db, "documentos_alerta_dias", int)
        fecha_corte = hoy + timedelta(days=alerta_dias)
        if licencia_por_vencer:
            filtros.append(Conductor.vencimiento_licencia <= fecha_corte)
        else:
            filtros.append(Conductor.vencimiento_licencia > fecha_corte)

    total = db.scalar(select(func.count(Conductor.id)).where(*filtros)) or 0
    conductores = db.scalars(
        select(Conductor)
        .where(*filtros)
        .order_by(Conductor.nombre.asc(), Conductor.id.asc())
        .offset(paginacion.offset)
        .limit(paginacion.limit)
    ).all()
    return [ConductorOut.model_validate(c) for c in conductores], int(total)


def obtener_conductor(
    db: Session,
    conductor_id: int,
    *,
    hoy: date | None = None,
) -> ConductorDetalleOut:
    """Obtiene el detalle de un conductor y el estado actual de su licencia."""
    conductor = db.get(Conductor, conductor_id)
    if conductor is None:
        raise ErrorNegocio(
            codigo="CONDUCTOR_NO_ENCONTRADO",
            detail="Conductor no encontrado.",
            status=404,
        )
    return _construir_detalle_conductor(db, conductor, hoy=hoy)


def crear_conductor(
    db: Session,
    datos: ConductorIn,
    *,
    hoy: date | None = None,
    actor_id: int | None = None,
) -> ConductorDetalleOut:
    """Registra un conductor validando categoría PAR-21 y licencia vigente."""
    if hoy is None:
        hoy = hoy_bogota()

    _validar_categoria_par21(db, datos.categoria_licencia)
    if datos.vencimiento_licencia < hoy:
        raise ErrorNegocio(
            codigo="LICENCIA_VENCIDA",
            detail="La licencia de conducción está vencida.",
            status=422,
        )

    _verificar_duplicado_conductor(db, datos.tipo_documento, datos.numero_documento)

    conductor = Conductor(
        tipo_documento=datos.tipo_documento,
        numero_documento=datos.numero_documento,
        nombre=datos.nombre,
        telefono=datos.telefono,
        numero_licencia=datos.numero_licencia,
        categoria_licencia=datos.categoria_licencia,
        vencimiento_licencia=datos.vencimiento_licencia,
        estado="activo",
    )
    try:
        db.add(conductor)
        db.flush()
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="conductor",
            entidad_id=int(conductor.id),
            accion="crear_conductor",
            valores_nuevos={"nombre": conductor.nombre, "estado": conductor.estado},
        )
        db.commit()
        db.refresh(conductor)
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_conductor(error) from error

    return _construir_detalle_conductor(db, conductor, hoy=hoy)


def editar_conductor(
    db: Session,
    conductor_id: int,
    datos: ConductorUpdate,
    *,
    hoy: date | None = None,
    actor_id: int | None = None,
) -> ConductorDetalleOut:
    """Edita parcialmente los datos de un conductor."""
    if hoy is None:
        hoy = hoy_bogota()

    conductor = db.scalar(
        select(Conductor).where(Conductor.id == conductor_id).with_for_update()
    )
    if conductor is None:
        raise ErrorNegocio(
            codigo="CONDUCTOR_NO_ENCONTRADO",
            detail="Conductor no encontrado.",
            status=404,
        )

    if datos.categoria_licencia is not None:
        _validar_categoria_par21(db, datos.categoria_licencia)

    if datos.vencimiento_licencia is not None and datos.vencimiento_licencia < hoy:
        raise ErrorNegocio(
            codigo="LICENCIA_VENCIDA",
            detail="La licencia de conducción informada está vencida.",
            status=422,
        )

    nuevo_tipo = (
        datos.tipo_documento if datos.tipo_documento is not None else conductor.tipo_documento
    )
    nuevo_num = (
        datos.numero_documento
        if datos.numero_documento is not None
        else conductor.numero_documento
    )
    if (
        datos.tipo_documento is not None or datos.numero_documento is not None
    ) and (nuevo_tipo, nuevo_num) != (
        conductor.tipo_documento,
        conductor.numero_documento,
    ):
        _verificar_duplicado_conductor(
            db,
            nuevo_tipo,
            nuevo_num,
            excluir_id=conductor.id,
        )

    anteriores = {
        "nombre": conductor.nombre,
        "categoria_licencia": conductor.categoria_licencia,
    }
    if datos.tipo_documento is not None:
        conductor.tipo_documento = datos.tipo_documento
    if datos.numero_documento is not None:
        conductor.numero_documento = datos.numero_documento
    if datos.nombre is not None:
        conductor.nombre = datos.nombre
    if "telefono" in datos.model_fields_set:
        conductor.telefono = datos.telefono
    if datos.numero_licencia is not None:
        conductor.numero_licencia = datos.numero_licencia
    if datos.categoria_licencia is not None:
        conductor.categoria_licencia = datos.categoria_licencia
    if datos.vencimiento_licencia is not None:
        conductor.vencimiento_licencia = datos.vencimiento_licencia

    try:
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="conductor",
            entidad_id=int(conductor.id),
            accion="editar_conductor",
            valores_anteriores=anteriores,
            valores_nuevos={
                "nombre": conductor.nombre,
                "categoria_licencia": conductor.categoria_licencia,
            },
        )
        db.commit()
        db.refresh(conductor)
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_conductor(error) from error

    return _construir_detalle_conductor(db, conductor, hoy=hoy)


def cambiar_estado_conductor(
    db: Session,
    conductor_id: int,
    nuevo_estado: str,
    *,
    hoy: date | None = None,
    actor_id: int | None = None,
) -> ConductorDetalleOut:
    """Cambia el estado del conductor protegiendo viajes pendientes."""
    conductor = db.scalar(
        select(Conductor).where(Conductor.id == conductor_id).with_for_update()
    )
    if conductor is None:
        raise ErrorNegocio(
            codigo="CONDUCTOR_NO_ENCONTRADO",
            detail="Conductor no encontrado.",
            status=404,
        )

    if conductor.estado != nuevo_estado:
        if conductor.estado == "activo" and nuevo_estado != "activo":
            viajes_futuros = (
                db.scalar(
                    select(func.count(Viaje.id)).where(
                        Viaje.conductor_id == conductor_id,
                        Viaje.estado == "programado",
                        Viaje.salida_programada > func.now(),
                    )
                )
                or 0
            )
            viajes_en_curso = (
                db.scalar(
                    select(func.count(Viaje.id)).where(
                        Viaje.conductor_id == conductor_id,
                        Viaje.estado == "en_curso",
                    )
                )
                or 0
            )
            if viajes_futuros > 0 or viajes_en_curso > 0:
                raise ErrorNegocio(
                    codigo="CONDUCTOR_CON_VIAJES_PENDIENTES",
                    detail="El conductor tiene viajes futuros o en curso asignados.",
                    status=409,
                    detalles={
                        "viajes_futuros": int(viajes_futuros),
                        "viajes_en_curso": int(viajes_en_curso),
                    },
                )
        estado_anterior = conductor.estado
        conductor.estado = nuevo_estado
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="conductor",
            entidad_id=int(conductor.id),
            accion="cambiar_estado_conductor",
            valores_anteriores={"estado": estado_anterior},
            valores_nuevos={"estado": nuevo_estado},
        )
        db.commit()
        db.refresh(conductor)

    return _construir_detalle_conductor(db, conductor, hoy=hoy)
