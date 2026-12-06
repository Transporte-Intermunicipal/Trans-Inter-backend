from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio, traducir_error_db
from app.models import Bus, Ruta, Tiquete, Viaje
from app.schemas.viajes import ViajeDetalleOut, ViajeOut
from app.services.auditoria_service import registrar_auditoria
from app.services.viaje_service import construir_viaje_out, leer_parametro_entero
from app.services.viaje_validaciones import asegurar_utc
from app.utils.fechas import ZONA_BOGOTA, ahora_utc
from app.utils.paginacion import Paginacion


def listar_operacion(
    db: Session,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
    fecha: date | None = None,
    terminal_origen_id: int | None = None,
    ahora: datetime | None = None,
) -> tuple[list[ViajeOut], int]:
    """Lista el tablero operativo de viajes (programado y en_curso)."""
    estados = (estado,) if estado is not None else ("programado", "en_curso")
    filtros = [Viaje.estado.in_(estados)]

    if fecha is not None:
        inicio_utc = datetime.combine(
            fecha, time.min, tzinfo=ZONA_BOGOTA
        ).astimezone(UTC)
        fin_utc = datetime.combine(
            fecha + timedelta(days=1), time.min, tzinfo=ZONA_BOGOTA
        ).astimezone(UTC)
        filtros.append(Viaje.salida_programada >= inicio_utc)
        filtros.append(Viaje.salida_programada < fin_utc)

    base = select(Viaje)
    if terminal_origen_id is not None:
        base = base.join(Ruta, Ruta.id == Viaje.ruta_id)
        filtros.append(Ruta.terminal_origen_id == terminal_origen_id)

    base = base.where(*filtros)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    filas = list(
        db.scalars(
            base.order_by(Viaje.salida_programada.asc(), Viaje.id.asc())
            .offset(paginacion.offset)
            .limit(paginacion.tamano)
        ).all()
    )
    items = [construir_viaje_out(db, fila, ahora=ahora) for fila in filas]
    return items, total


def iniciar_viaje(
    db: Session,
    viaje_id: int,
    *,
    ahora: datetime | None = None,
    actor_id: int | None = None,
) -> ViajeDetalleOut:
    """Inicia un viaje programado (programado -> en_curso) validando PAR-09, origen e INV-10."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()

    viaje = db.scalar(select(Viaje).where(Viaje.id == viaje_id).with_for_update())
    if viaje is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    if viaje.estado != "programado":
        raise ErrorNegocio(
            codigo="VIAJE_ESTADO_INVALIDO",
            detail="Solo se pueden iniciar viajes en estado programado.",
            status=409,
        )

    ventana_min = leer_parametro_entero(db, "viaje_inicio_anticipado_max_min", 15)
    inicio_permitido = asegurar_utc(viaje.salida_programada) - timedelta(
        minutes=ventana_min
    )
    if instante_actual < inicio_permitido:
        raise ErrorNegocio(
            codigo="INICIO_MUY_ANTICIPADO",
            detail="Aún no abre la ventana permitida para iniciar el viaje (PAR-09).",
            status=409,
        )

    ruta = db.get(Ruta, viaje.ruta_id)
    bus = db.scalar(
        select(Bus).where(Bus.id == viaje.bus_id).with_for_update(read=True)
    )
    if int(bus.terminal_actual_id) != int(ruta.terminal_origen_id):
        raise ErrorNegocio(
            codigo="BUS_NO_EN_TERMINAL_ORIGEN",
            detail="El bus no se encuentra en la terminal de origen de la ruta.",
            status=409,
            detalles={
                "terminal_actual_id": bus.terminal_actual_id,
                "terminal_origen_id": ruta.terminal_origen_id,
            },
        )

    otro_bus = db.scalar(
        select(Viaje.id)
        .where(
            Viaje.bus_id == viaje.bus_id,
            Viaje.estado == "en_curso",
            Viaje.id != viaje.id,
        )
        .limit(1)
    )
    if otro_bus is not None:
        raise ErrorNegocio(
            codigo="BUS_EN_OTRO_VIAJE",
            detail="El bus ya tiene otro viaje en curso.",
            status=409,
        )

    otro_cond = db.scalar(
        select(Viaje.id)
        .where(
            Viaje.conductor_id == viaje.conductor_id,
            Viaje.estado == "en_curso",
            Viaje.id != viaje.id,
        )
        .limit(1)
    )
    if otro_cond is not None:
        raise ErrorNegocio(
            codigo="CONDUCTOR_EN_OTRO_VIAJE",
            detail="El conductor ya tiene otro viaje en curso.",
            status=409,
        )

    viaje.estado = "en_curso"
    viaje.salida_real = instante_actual

    try:
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="viaje",
            entidad_id=int(viaje.id),
            accion="iniciar_viaje",
            valores_anteriores={"estado": "programado"},
            valores_nuevos={"estado": "en_curso"},
            creado_en=instante_actual,
            flush=False,
        )
        db.commit()
        db.refresh(viaje)
    except DBAPIError as error:
        db.rollback()
        raise traducir_error_db(error) from error

    return construir_viaje_out(
        db,
        viaje,
        ahora=instante_actual,
        incluir_reprogramaciones=True,
    )  # type: ignore[return-value]


def finalizar_viaje(
    db: Session,
    viaje_id: int,
    *,
    ahora: datetime | None = None,
    actor_id: int | None = None,
) -> ViajeDetalleOut:
    """Finaliza un viaje en curso (E7): estado, tiquetes no_presentado y terminal_actual_id."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()

    viaje = db.scalar(select(Viaje).where(Viaje.id == viaje_id).with_for_update())
    if viaje is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    if viaje.estado != "en_curso":
        raise ErrorNegocio(
            codigo="VIAJE_ESTADO_INVALIDO",
            detail="Solo se pueden finalizar viajes en estado en_curso.",
            status=409,
        )

    llegada_real = max(instante_actual, asegurar_utc(viaje.salida_real))
    ruta = db.get(Ruta, viaje.ruta_id)

    viaje.estado = "finalizado"
    viaje.llegada_real = llegada_real

    try:
        # 1) Persistir viaje=finalizado primero para satisfacer trg_tiquete_estado_viaje
        db.flush()
        # 2) Marcar no_presentado los tiquetes que seguían emitidos
        db.execute(
            update(Tiquete)
            .where(
                Tiquete.viaje_id == viaje.id,
                Tiquete.estado == "emitido",
            )
            .values(estado="no_presentado")
        )
        # 3) Actualizar ubicación actual del bus al destino de la ruta
        db.execute(
            update(Bus)
            .where(Bus.id == viaje.bus_id)
            .values(terminal_actual_id=ruta.terminal_destino_id)
        )
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="viaje",
            entidad_id=int(viaje.id),
            accion="finalizar_viaje",
            valores_anteriores={"estado": "en_curso"},
            valores_nuevos={"estado": "finalizado"},
            creado_en=instante_actual,
            flush=False,
        )
        db.commit()
        db.refresh(viaje)
    except DBAPIError as error:
        db.rollback()
        raise traducir_error_db(error) from error

    return construir_viaje_out(
        db,
        viaje,
        ahora=instante_actual,
        incluir_reprogramaciones=True,
    )  # type: ignore[return-value]
