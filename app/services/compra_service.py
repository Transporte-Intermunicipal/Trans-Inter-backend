from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.core.errors import ErrorNegocio
from app.models import Compra, Reserva, Ruta, Terminal, Usuario, Viaje
from app.schemas.reservas import CompraDetalleOut, CompraOut, CompraViajeResumenOut
from app.services.reserva_service import construir_detalles_out, construir_reserva_out
from app.utils.fechas import ahora_utc, rango_dia_bogota_utc
from app.utils.paginacion import Paginacion


def _to_compra_out(compra: Compra) -> CompraOut:
    return CompraOut(
        id=compra.id,
        usuario_id=compra.usuario_id,
        viaje_id=compra.viaje_id,
        estado=compra.estado,
        total=int(compra.total),
        pagada_en=compra.pagada_en,
        creado_en=compra.creado_en,
        actualizado_en=compra.actualizado_en,
    )


def listar_mis_compras(
    db: Session,
    usuario_id: int,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
) -> tuple[list[CompraOut], int]:
    """Lista paginada de compras del usuario autenticado (creado_en DESC, id DESC)."""
    filtros = [Compra.usuario_id == usuario_id]
    if estado is not None:
        filtros.append(Compra.estado == estado)

    base = select(Compra).where(*filtros)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    filas = list(
        db.scalars(
            base.order_by(Compra.creado_en.desc(), Compra.id.desc())
            .offset(paginacion.offset)
            .limit(paginacion.tamano)
        ).all()
    )
    return [_to_compra_out(item) for item in filas], total


def detalle_compra(
    db: Session,
    compra_id: int,
    usuario_actual: Usuario,
    *,
    ahora: datetime | None = None,
) -> CompraDetalleOut:
    """Devuelve detalle de compra (viaje, reserva y detalles) a dueño o administrador."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    t_origen = aliased(Terminal)
    t_destino = aliased(Terminal)

    fila = db.execute(
        select(
            Compra,
            Viaje,
            Ruta,
            t_origen.ciudad.label("origen_ciudad"),
            t_destino.ciudad.label("destino_ciudad"),
        )
        .join(Viaje, Viaje.id == Compra.viaje_id)
        .join(Ruta, Ruta.id == Viaje.ruta_id)
        .join(t_origen, t_origen.id == Ruta.terminal_origen_id)
        .join(t_destino, t_destino.id == Ruta.terminal_destino_id)
        .where(Compra.id == compra_id)
    ).first()

    if fila is None:
        raise ErrorNegocio(
            codigo="COMPRA_NO_ENCONTRADA",
            detail="Compra no encontrada.",
            status=404,
        )

    compra, viaje, ruta, origen_ciudad, destino_ciudad = fila
    if compra.usuario_id != usuario_actual.id and usuario_actual.rol != "administrador":
        raise ErrorNegocio(
            codigo="COMPRA_NO_ENCONTRADA",
            detail="Compra no encontrada.",
            status=404,
        )

    reserva = db.scalar(select(Reserva).where(Reserva.compra_id == compra.id))
    reserva_out = (
        construir_reserva_out(db, reserva, compra, ahora=instante_actual)
        if reserva is not None
        else None
    )
    detalles = (
        construir_detalles_out(db, reserva.id)
        if reserva is not None
        else []
    )

    return CompraDetalleOut(
        id=compra.id,
        usuario_id=compra.usuario_id,
        viaje_id=compra.viaje_id,
        estado=compra.estado,
        total=int(compra.total),
        pagada_en=compra.pagada_en,
        creado_en=compra.creado_en,
        actualizado_en=compra.actualizado_en,
        viaje=CompraViajeResumenOut(
            id=viaje.id,
            ruta_id=ruta.id,
            origen_ciudad=origen_ciudad,
            destino_ciudad=destino_ciudad,
            salida_programada=viaje.salida_programada,
            llegada_estimada=viaje.llegada_estimada,
            estado=viaje.estado,
        ),
        reserva=reserva_out,
        detalles=detalles,
    )


def listar_admin_compras(
    db: Session,
    paginacion: Paginacion,
    *,
    usuario_id: int | None = None,
    viaje_id: int | None = None,
    estado: str | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
) -> tuple[list[CompraOut], int]:
    """Lista todas las compras para administrador con filtros."""
    if fecha_desde is not None and fecha_hasta is not None and fecha_desde > fecha_hasta:
        raise ErrorNegocio(
            codigo="VALIDACION",
            detail="fecha_desde no puede ser posterior a fecha_hasta.",
            status=422,
        )

    filtros = []
    if usuario_id is not None:
        filtros.append(Compra.usuario_id == usuario_id)
    if viaje_id is not None:
        filtros.append(Compra.viaje_id == viaje_id)
    if estado is not None:
        filtros.append(Compra.estado == estado)
    if fecha_desde is not None:
        inicio_utc, _ = rango_dia_bogota_utc(fecha_desde)
        filtros.append(Compra.creado_en >= inicio_utc)
    if fecha_hasta is not None:
        _, fin_utc = rango_dia_bogota_utc(fecha_hasta)
        filtros.append(Compra.creado_en < fin_utc)

    base = select(Compra).where(*filtros)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    filas = list(
        db.scalars(
            base.order_by(Compra.creado_en.desc(), Compra.id.desc())
            .offset(paginacion.offset)
            .limit(paginacion.tamano)
        ).all()
    )
    return [_to_compra_out(item) for item in filas], total
