from datetime import date

from sqlalchemy import Integer, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio, obtener_nombre_restriccion
from app.models import Bus, Silla, Terminal, Viaje
from app.schemas.catalogo import TerminalResumen
from app.schemas.flota import BusDetalleOut, BusIn, BusOut, BusUpdate
from app.services import documento_bus_service
from app.services.auditoria_service import registrar_auditoria
from app.services.catalogo_validaciones import normalizar_texto
from app.services.flota_validaciones import generar_sillas
from app.utils.paginacion import Paginacion


def _escapar_like(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _traducir_error_integridad_bus(error: IntegrityError) -> ErrorNegocio:
    restriccion = obtener_nombre_restriccion(error)
    if restriccion == "uq_bus_placa":
        return ErrorNegocio(
            codigo="BUS_DUPLICADO",
            detail="Ya existe un bus registrado con esa placa.",
            status=409,
        )
    if restriccion and restriccion.startswith("ck_"):
        return ErrorNegocio(
            codigo="VALIDACION",
            detail="Los datos del bus incumplen las restricciones del sistema.",
            status=422,
        )
    return ErrorNegocio(
        codigo="VALIDACION",
        detail="Error de integridad al guardar el bus.",
        status=422,
    )


def _validar_terminal_activa(db: Session, terminal_id: int) -> Terminal:
    terminal = db.get(Terminal, terminal_id)
    if terminal is None:
        raise ErrorNegocio(
            codigo="TERMINAL_NO_ENCONTRADA",
            detail="La terminal indicada no existe.",
            status=422,
        )
    if terminal.estado != "activa":
        raise ErrorNegocio(
            codigo="TERMINAL_INACTIVA",
            detail="La terminal indicada está inactiva.",
            status=422,
        )
    return terminal


def _contar_viajes_pendientes_bus(db: Session, bus_id: int) -> tuple[int, int]:
    viajes_futuros = (
        db.scalar(
            select(func.count(Viaje.id)).where(
                Viaje.bus_id == bus_id,
                Viaje.estado == "programado",
                Viaje.salida_programada > func.now(),
            )
        )
        or 0
    )
    viajes_en_curso = (
        db.scalar(
            select(func.count(Viaje.id)).where(
                Viaje.bus_id == bus_id,
                Viaje.estado == "en_curso",
            )
        )
        or 0
    )
    return int(viajes_futuros), int(viajes_en_curso)


def _construir_bus_out(bus: Bus, terminal: Terminal, capacidad: int) -> BusOut:
    return BusOut(
        id=bus.id,
        placa=bus.placa,
        modelo=bus.modelo,
        estado=bus.estado,
        terminal_actual=TerminalResumen.model_validate(terminal),
        capacidad=int(capacidad),
    )


def _construir_bus_detalle(
    db: Session,
    bus: Bus,
    terminal: Terminal,
    capacidad: int,
    *,
    hoy: date | None = None,
) -> BusDetalleOut:
    documentos = documento_bus_service.estado_por_tipo(db, bus.id, hoy=hoy)
    return BusDetalleOut(
        id=bus.id,
        placa=bus.placa,
        modelo=bus.modelo,
        estado=bus.estado,
        terminal_actual=TerminalResumen.model_validate(terminal),
        capacidad=int(capacidad),
        documentos=documentos,
    )


def _capacidad_bus(db: Session, bus_id: int) -> int:
    return int(
        db.scalar(select(func.count(Silla.id)).where(Silla.bus_id == bus_id)) or 0
    )


def listar_buses(
    db: Session,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
    terminal_actual_id: int | None = None,
    q: str | None = None,
) -> tuple[list[BusOut], int]:
    """Lista buses ordenados de forma determinista por placa e id."""
    filtros = []
    if estado is not None:
        filtros.append(Bus.estado == estado)
    if terminal_actual_id is not None:
        filtros.append(Bus.terminal_actual_id == terminal_actual_id)
    if q:
        q_norm = normalizar_texto(q)
        if q_norm:
            patron = f"%{_escapar_like(q_norm)}%"
            filtros.append(
                or_(
                    Bus.placa.ilike(patron, escape="\\"),
                    Bus.modelo.ilike(patron, escape="\\"),
                )
            )

    total = db.scalar(select(func.count(Bus.id)).where(*filtros)) or 0

    capacidad_sub = (
        select(func.count(Silla.id))
        .where(Silla.bus_id == Bus.id)
        .correlate(Bus)
        .scalar_subquery()
    )

    filas = db.execute(
        select(Bus, Terminal, capacidad_sub.label("capacidad"))
        .join(Terminal, Bus.terminal_actual_id == Terminal.id)
        .where(*filtros)
        .order_by(Bus.placa.asc(), Bus.id.asc())
        .offset(paginacion.offset)
        .limit(paginacion.limit)
    ).all()

    items = [
        _construir_bus_out(bus, terminal, capacidad or 0)
        for bus, terminal, capacidad in filas
    ]
    return items, int(total)


def obtener_bus(
    db: Session,
    bus_id: int,
    *,
    hoy: date | None = None,
) -> BusDetalleOut:
    """Obtiene el detalle del bus con su capacidad y sus tres documentos."""
    fila = db.execute(
        select(Bus, Terminal)
        .join(Terminal, Bus.terminal_actual_id == Terminal.id)
        .where(Bus.id == bus_id)
    ).first()
    if fila is None:
        raise ErrorNegocio(
            codigo="BUS_NO_ENCONTRADO",
            detail="Bus no encontrado.",
            status=404,
        )
    bus, terminal = fila
    return _construir_bus_detalle(db, bus, terminal, _capacidad_bus(db, bus.id), hoy=hoy)


def _insertar_sillas(db: Session, bus_id: int, capacidad: int) -> None:
    sillas = [
        Silla(bus_id=bus_id, numero=item["numero"], tipo=item["tipo"])
        for item in generar_sillas(capacidad)
    ]
    db.add_all(sillas)


def crear_bus(
    db: Session,
    datos: BusIn,
    *,
    hoy: date | None = None,
    actor_id: int | None = None,
) -> BusDetalleOut:
    """Crea un bus y genera sus sillas atómicamente en una sola transacción."""
    terminal = _validar_terminal_activa(db, datos.terminal_actual_id)

    if db.scalar(select(Bus.id).where(Bus.placa == datos.placa).limit(1)) is not None:
        raise ErrorNegocio(
            codigo="BUS_DUPLICADO",
            detail="Ya existe un bus registrado con esa placa.",
            status=409,
        )

    bus = Bus(
        placa=datos.placa,
        modelo=datos.modelo,
        terminal_actual_id=datos.terminal_actual_id,
        estado="activo",
    )
    try:
        db.add(bus)
        db.flush()
        _insertar_sillas(db, bus.id, datos.capacidad)
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="bus",
            entidad_id=int(bus.id),
            accion="crear_bus",
            valores_nuevos={"placa": bus.placa, "estado": bus.estado},
        )
        db.commit()
        db.refresh(bus)
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_bus(error) from error
    except Exception:
        db.rollback()
        raise

    return _construir_bus_detalle(db, bus, terminal, datos.capacidad, hoy=hoy)


def editar_bus(
    db: Session,
    bus_id: int,
    datos: BusUpdate,
    *,
    hoy: date | None = None,
    actor_id: int | None = None,
) -> BusDetalleOut:
    """Edita parcialmente placa y/o modelo del bus."""
    bus = db.scalar(select(Bus).where(Bus.id == bus_id).with_for_update())
    if bus is None:
        raise ErrorNegocio(
            codigo="BUS_NO_ENCONTRADO",
            detail="Bus no encontrado.",
            status=404,
        )

    anteriores = {"placa": bus.placa, "modelo": bus.modelo}
    if datos.placa is not None and datos.placa != bus.placa:
        duplicado = db.scalar(
            select(Bus.id).where(Bus.placa == datos.placa, Bus.id != bus.id).limit(1)
        )
        if duplicado is not None:
            raise ErrorNegocio(
                codigo="BUS_DUPLICADO",
                detail="Ya existe un bus registrado con esa placa.",
                status=409,
            )
        bus.placa = datos.placa

    if datos.modelo is not None:
        bus.modelo = datos.modelo

    try:
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="bus",
            entidad_id=int(bus.id),
            accion="editar_bus",
            valores_anteriores=anteriores,
            valores_nuevos={"placa": bus.placa, "modelo": bus.modelo},
        )
        db.commit()
        db.refresh(bus)
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_bus(error) from error

    terminal = db.get(Terminal, bus.terminal_actual_id)
    return _construir_bus_detalle(db, bus, terminal, _capacidad_bus(db, bus.id), hoy=hoy)


def cambiar_estado_bus(
    db: Session,
    bus_id: int,
    nuevo_estado: str,
    *,
    hoy: date | None = None,
    actor_id: int | None = None,
) -> BusDetalleOut:
    """Cambia el estado del bus protegiendo viajes futuros o en curso."""
    bus = db.scalar(select(Bus).where(Bus.id == bus_id).with_for_update())
    if bus is None:
        raise ErrorNegocio(
            codigo="BUS_NO_ENCONTRADO",
            detail="Bus no encontrado.",
            status=404,
        )

    if bus.estado != nuevo_estado:
        if bus.estado == "activo" and nuevo_estado != "activo":
            viajes_futuros, viajes_en_curso = _contar_viajes_pendientes_bus(db, bus_id)
            if viajes_futuros > 0 or viajes_en_curso > 0:
                raise ErrorNegocio(
                    codigo="BUS_CON_VIAJES_PENDIENTES",
                    detail="El bus tiene viajes futuros o en curso asignados.",
                    status=409,
                    detalles={
                        "viajes_futuros": viajes_futuros,
                        "viajes_en_curso": viajes_en_curso,
                    },
                )
        estado_anterior = bus.estado
        bus.estado = nuevo_estado
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="bus",
            entidad_id=int(bus.id),
            accion="cambiar_estado_bus",
            valores_anteriores={"estado": estado_anterior},
            valores_nuevos={"estado": nuevo_estado},
        )
        db.commit()
        db.refresh(bus)

    terminal = db.get(Terminal, bus.terminal_actual_id)
    return _construir_bus_detalle(db, bus, terminal, _capacidad_bus(db, bus.id), hoy=hoy)


def cambiar_ubicacion_bus(
    db: Session,
    bus_id: int,
    terminal_id: int,
    *,
    hoy: date | None = None,
) -> BusDetalleOut:
    """Corrige manualmente la terminal actual si el bus no tiene viajes pendientes."""
    bus = db.scalar(select(Bus).where(Bus.id == bus_id).with_for_update())
    if bus is None:
        raise ErrorNegocio(
            codigo="BUS_NO_ENCONTRADO",
            detail="Bus no encontrado.",
            status=404,
        )

    viajes_futuros, viajes_en_curso = _contar_viajes_pendientes_bus(db, bus_id)
    if viajes_futuros > 0 or viajes_en_curso > 0:
        raise ErrorNegocio(
            codigo="BUS_CON_VIAJES_PENDIENTES",
            detail="No se puede cambiar la ubicación con viajes futuros o en curso.",
            status=409,
            detalles={
                "viajes_futuros": viajes_futuros,
                "viajes_en_curso": viajes_en_curso,
            },
        )

    terminal = _validar_terminal_activa(db, terminal_id)
    bus.terminal_actual_id = terminal.id
    db.commit()
    db.refresh(bus)

    return _construir_bus_detalle(db, bus, terminal, _capacidad_bus(db, bus.id), hoy=hoy)


def listar_sillas_bus(db: Session, bus_id: int) -> list[Silla]:
    """Lista las sillas físicas del bus ordenadas numéricamente."""
    if db.get(Bus, bus_id) is None:
        raise ErrorNegocio(
            codigo="BUS_NO_ENCONTRADO",
            detail="Bus no encontrado.",
            status=404,
        )
    return list(
        db.scalars(
            select(Silla)
            .where(Silla.bus_id == bus_id)
            .order_by(cast(Silla.numero, Integer).asc(), Silla.id.asc())
        ).all()
    )
