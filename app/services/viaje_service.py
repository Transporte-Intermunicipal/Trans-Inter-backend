from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio, traducir_error_db
from app.db.transacciones import ejecutar_en_contexto
from app.models import (
    Bus,
    Cancelacion,
    Compra,
    Conductor,
    DetalleReserva,
    Pago,
    ParametroSistema,
    Reembolso,
    ReprogramacionViaje,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Viaje,
)
from app.schemas.tiquetes_reembolsos import CancelarViajeResultadoOut
from app.schemas.viajes import (
    BusDisponibleOut,
    BusViajeOut,
    ConductorDisponibleOut,
    ConductorViajeOut,
    ReprogramacionOut,
    ReprogramarViajeIn,
    ReprogramarViajeOut,
    RutaViajeOut,
    TerminalResumenViajeOut,
    ViajeDetalleOut,
    ViajeIn,
    ViajeOut,
    ViajeUpdate,
)
from app.services.auditoria_service import registrar_auditoria
from app.services.notificacion_service import notificar_compradores_viaje
from app.services.parametros import obtener_parametro
from app.services.viaje_validaciones import (
    asegurar_utc,
    calcular_bloqueo_hasta,
    calcular_diferencia_min,
    calcular_retraso_min,
    es_reprogramacion_mayor,
    evaluar_en_riesgo,
    evaluar_venta_abierta,
    validar_horario_viaje,
    validar_horas_24h,
)
from app.services.vigencia import bus_documentos_vigentes, conductor_apto
from app.utils.fechas import ZONA_BOGOTA, ahora_utc
from app.utils.paginacion import Paginacion


def leer_parametro_entero(db: Session, clave: str, default: int) -> int:
    """Lee un parámetro entero desde BD o usa su valor semilla si no fue sembrado."""
    try:
        return obtener_parametro(db, clave, int)
    except ValueError:
        return default


def leer_parametro_horas_24h(db: Session) -> Decimal | None:
    """Lee PAR-16 (conduccion_max_horas_24h); None significa sin límite."""
    parametro = db.scalar(
        select(ParametroSistema).where(
            ParametroSistema.clave == "conduccion_max_horas_24h"
        )
    )
    if parametro is None or parametro.valor is None:
        return None
    return Decimal(parametro.valor)


def contar_ventas_y_reservas(db: Session, viaje_id: int) -> tuple[int, int]:
    """Cuenta tiquetes vigentes y reservas activas del viaje."""
    tiquetes_vigentes = int(
        db.scalar(
            select(func.count(Tiquete.id)).where(
                Tiquete.viaje_id == viaje_id,
                Tiquete.estado.in_(("emitido", "abordado", "no_presentado")),
            )
        )
        or 0
    )
    reservas_activas = int(
        db.scalar(
            select(func.count(Reserva.id))
            .join(Compra, Compra.id == Reserva.compra_id)
            .where(
                Compra.viaje_id == viaje_id,
                Reserva.estado == "activa",
            )
        )
        or 0
    )
    return tiquetes_vigentes, reservas_activas


def _evaluar_continuidad_bus(
    db: Session,
    bus: Bus,
    ruta: Ruta,
    salida_candidata: datetime,
    *,
    excluir_viaje_id: int | None = None,
) -> tuple[bool, int | None, int | None]:
    """Comprueba continuidad geográfica (RN-VIA-04) respecto a anterior y posterior."""
    filtros_base = [
        Viaje.bus_id == bus.id,
        Viaje.estado != "cancelado",
    ]
    if excluir_viaje_id is not None:
        filtros_base.append(Viaje.id != excluir_viaje_id)

    anterior = db.execute(
        select(Viaje.id, Ruta.terminal_destino_id)
        .join(Ruta, Ruta.id == Viaje.ruta_id)
        .where(*filtros_base, Viaje.salida_programada < salida_candidata)
        .order_by(Viaje.salida_programada.desc(), Viaje.id.desc())
        .limit(1)
    ).first()

    terminal_esperada = (
        int(anterior.terminal_destino_id)
        if anterior is not None
        else int(bus.terminal_actual_id)
    )
    if terminal_esperada != int(ruta.terminal_origen_id):
        return False, terminal_esperada, int(ruta.terminal_origen_id)

    posterior = db.execute(
        select(Viaje.id, Ruta.terminal_origen_id)
        .join(Ruta, Ruta.id == Viaje.ruta_id)
        .where(*filtros_base, Viaje.salida_programada > salida_candidata)
        .order_by(Viaje.salida_programada.asc(), Viaje.id.asc())
        .limit(1)
    ).first()

    if posterior is not None and int(posterior.terminal_origen_id) != int(
        ruta.terminal_destino_id
    ):
        return False, int(posterior.terminal_origen_id), int(ruta.terminal_destino_id)

    return True, None, None


def _validar_continuidad_o_error(
    db: Session,
    bus: Bus,
    ruta: Ruta,
    salida_candidata: datetime,
    *,
    excluir_viaje_id: int | None = None,
) -> None:
    ok, esperada, actual = _evaluar_continuidad_bus(
        db,
        bus,
        ruta,
        salida_candidata,
        excluir_viaje_id=excluir_viaje_id,
    )
    if not ok:
        raise ErrorNegocio(
            codigo="CONTINUIDAD_GEOGRAFICA_INVALIDA",
            detail="El viaje rompe la continuidad geográfica del bus.",
            status=409,
            detalles={
                "terminal_esperada_id": esperada,
                "terminal_origen_id": actual,
            },
        )


def _obtener_viajes_conductor_ventana(
    db: Session,
    conductor_id: int,
    salida: datetime,
    llegada: datetime,
    *,
    excluir_viaje_id: int | None = None,
) -> list[tuple[datetime, datetime]]:
    borde_inf = salida - timedelta(hours=24)
    borde_sup = llegada + timedelta(hours=24)
    filtros = [
        Viaje.conductor_id == conductor_id,
        Viaje.estado != "cancelado",
        Viaje.salida_programada < borde_sup,
        Viaje.llegada_estimada > borde_inf,
    ]
    if excluir_viaje_id is not None:
        filtros.append(Viaje.id != excluir_viaje_id)
    filas = db.execute(
        select(Viaje.salida_programada, Viaje.llegada_estimada).where(*filtros)
    ).all()
    return [(f.salida_programada, f.llegada_estimada) for f in filas]


def _tiene_cruce(
    db: Session,
    *,
    bus_id: int | None = None,
    conductor_id: int | None = None,
    salida: datetime,
    bloqueo: datetime,
    excluir_viaje_id: int | None = None,
) -> bool:
    filtros = [
        Viaje.estado != "cancelado",
        Viaje.salida_programada < bloqueo,
        Viaje.bloqueo_hasta > salida,
    ]
    if bus_id is not None:
        filtros.append(Viaje.bus_id == bus_id)
    if conductor_id is not None:
        filtros.append(Viaje.conductor_id == conductor_id)
    if excluir_viaje_id is not None:
        filtros.append(Viaje.id != excluir_viaje_id)
    return db.scalar(select(Viaje.id).where(*filtros).limit(1)) is not None


def _validar_entidades_y_disponibilidad(
    db: Session,
    *,
    ruta: Ruta,
    bus: Bus,
    conductor: Conductor,
    salida_utc: datetime,
    llegada_utc: datetime,
    bloqueo_hasta: datetime,
    excluir_viaje_id: int | None = None,
) -> None:
    vig_bus = bus_documentos_vigentes(db, bus.id, llegada_utc)
    if not vig_bus.vigente:
        raise ErrorNegocio(
            codigo="BUS_DOCUMENTOS_NO_VIGENTES",
            detail="El bus tiene documentos faltantes o vencidos para la fecha del viaje.",
            status=422,
            detalles={
                "fallos": [
                    {"tipo": p.tipo, "motivo": p.motivo} for p in vig_bus.problemas
                ]
            },
        )

    apt_cond = conductor_apto(db, conductor.id, llegada_utc)
    if not apt_cond.apto:
        raise ErrorNegocio(
            codigo="CONDUCTOR_NO_APTO",
            detail="El conductor no está habilitado para realizar el viaje.",
            status=422,
            detalles={"motivos": apt_cond.motivos},
        )

    max_horas_24h = leer_parametro_horas_24h(db)
    viajes_cond = _obtener_viajes_conductor_ventana(
        db,
        conductor.id,
        salida_utc,
        llegada_utc,
        excluir_viaje_id=excluir_viaje_id,
    )
    validar_horas_24h(viajes_cond, salida_utc, llegada_utc, max_horas_24h)

    if _tiene_cruce(
        db,
        bus_id=bus.id,
        salida=salida_utc,
        bloqueo=bloqueo_hasta,
        excluir_viaje_id=excluir_viaje_id,
    ):
        raise ErrorNegocio(
            codigo="CRUCE_HORARIO_BUS",
            detail="El bus ya tiene un viaje programado en ese horario.",
            status=409,
        )

    if _tiene_cruce(
        db,
        conductor_id=conductor.id,
        salida=salida_utc,
        bloqueo=bloqueo_hasta,
        excluir_viaje_id=excluir_viaje_id,
    ):
        raise ErrorNegocio(
            codigo="CRUCE_HORARIO_CONDUCTOR",
            detail="El conductor ya tiene un viaje programado en ese horario.",
            status=409,
        )

    _validar_continuidad_o_error(
        db,
        bus,
        ruta,
        salida_utc,
        excluir_viaje_id=excluir_viaje_id,
    )


def construir_viaje_out(
    db: Session,
    viaje: Viaje,
    *,
    ahora: datetime | None = None,
    incluir_reprogramaciones: bool = False,
) -> ViajeOut | ViajeDetalleOut:
    """Construye la representación enriquecida con indicadores derivados del viaje."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()
    ruta = db.get(Ruta, viaje.ruta_id)
    origen = db.get(Terminal, ruta.terminal_origen_id)
    destino = db.get(Terminal, ruta.terminal_destino_id)
    bus = db.get(Bus, viaje.bus_id)
    conductor = db.get(Conductor, viaje.conductor_id)

    capacidad = int(
        db.scalar(select(func.count(Silla.id)).where(Silla.bus_id == bus.id)) or 0
    )
    sillas_libres = int(
        db.scalar(
            select(func.count(SillaViaje.id)).where(
                SillaViaje.viaje_id == viaje.id,
                SillaViaje.estado == "disponible",
            )
        )
        or 0
    )

    cierre_antes_min = leer_parametro_entero(db, "venta_cierre_antes_min", 30)
    anticipacion_max_dias = leer_parametro_entero(
        db, "venta_anticipacion_max_dias", 7
    )

    retraso_min = calcular_retraso_min(
        viaje.salida_programada,
        viaje.salida_real,
        instante_actual,
    )
    siguiente_salida = db.scalar(
        select(func.min(Viaje.salida_programada)).where(
            Viaje.id != viaje.id,
            Viaje.estado != "cancelado",
            or_(
                Viaje.bus_id == viaje.bus_id,
                Viaje.conductor_id == viaje.conductor_id,
            ),
            Viaje.salida_programada > viaje.salida_programada,
        )
    )
    en_riesgo = evaluar_en_riesgo(
        viaje.estado,
        viaje.bloqueo_hasta,
        retraso_min,
        siguiente_salida,
    )
    venta_abierta = evaluar_venta_abierta(
        viaje.estado,
        viaje.salida_programada,
        instante_actual,
        cierre_antes_min,
        anticipacion_max_dias,
    )

    base_kwargs = {
        "id": viaje.id,
        "estado": viaje.estado,
        "ruta": RutaViajeOut(
            id=ruta.id,
            origen=TerminalResumenViajeOut.model_validate(origen),
            destino=TerminalResumenViajeOut.model_validate(destino),
            duracion_estimada_min=ruta.duracion_estimada_min,
            precio=int(ruta.precio),
        ),
        "bus": BusViajeOut(
            id=bus.id,
            placa=bus.placa,
            modelo=bus.modelo,
            capacidad=capacidad,
        ),
        "conductor": ConductorViajeOut.model_validate(conductor),
        "salida_programada": viaje.salida_programada,
        "llegada_estimada": viaje.llegada_estimada,
        "bloqueo_hasta": viaje.bloqueo_hasta,
        "salida_real": viaje.salida_real,
        "llegada_real": viaje.llegada_real,
        "sillas_libres": sillas_libres,
        "capacidad": capacidad,
        "agotado": sillas_libres == 0,
        "venta_abierta": venta_abierta,
        "retraso_min": retraso_min,
        "en_riesgo": en_riesgo,
        "motivo_cancelacion": viaje.motivo_cancelacion,
    }

    if not incluir_reprogramaciones:
        return ViajeOut(**base_kwargs)

    reprogramaciones = list(
        db.scalars(
            select(ReprogramacionViaje)
            .where(ReprogramacionViaje.viaje_id == viaje.id)
            .order_by(
                ReprogramacionViaje.creado_en.desc(),
                ReprogramacionViaje.id.desc(),
            )
        ).all()
    )
    return ViajeDetalleOut(
        **base_kwargs,
        reprogramaciones=[
            ReprogramacionOut.model_validate(item) for item in reprogramaciones
        ],
    )


def _bloquear_y_validar_ruta(db: Session, ruta_id: int) -> Ruta:
    ruta = db.scalar(
        select(Ruta).where(Ruta.id == ruta_id).with_for_update(read=True)
    )
    if ruta is None:
        raise ErrorNegocio(
            codigo="RUTA_NO_ENCONTRADA",
            detail="La ruta indicada no existe.",
            status=422,
        )
    if ruta.estado != "activa":
        raise ErrorNegocio(
            codigo="RUTA_INACTIVA",
            detail="La ruta indicada no está activa.",
            status=422,
        )
    return ruta


def _bloquear_y_validar_bus(db: Session, bus_id: int) -> Bus:
    bus = db.scalar(
        select(Bus).where(Bus.id == bus_id).with_for_update(read=True)
    )
    if bus is None:
        raise ErrorNegocio(
            codigo="BUS_NO_ENCONTRADO",
            detail="El bus indicado no existe.",
            status=422,
        )
    if bus.estado != "activo":
        raise ErrorNegocio(
            codigo="BUS_NO_ACTIVO",
            detail="El bus indicado no está activo.",
            status=422,
        )
    return bus


def _bloquear_y_validar_conductor(db: Session, conductor_id: int) -> Conductor:
    conductor = db.scalar(
        select(Conductor)
        .where(Conductor.id == conductor_id)
        .with_for_update(read=True)
    )
    if conductor is None:
        raise ErrorNegocio(
            codigo="CONDUCTOR_NO_ENCONTRADO",
            detail="El conductor indicado no existe.",
            status=422,
        )
    return conductor


def programar_viaje(
    db: Session,
    datos: ViajeIn,
    *,
    actor_id: int,
    ahora: datetime | None = None,
) -> ViajeDetalleOut:
    """Programa un viaje validando vigencias, cruces, continuidad y creando sillas."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()
    db.execute(text("SET LOCAL lock_timeout = '5s'"))

    ruta = _bloquear_y_validar_ruta(db, datos.ruta_id)
    salida_utc, llegada_utc = validar_horario_viaje(
        datos.salida_programada,
        datos.llegada_estimada,
        ahora=instante_actual,
        duracion_estimada_min=ruta.duracion_estimada_min,
    )
    margen_min = leer_parametro_entero(db, "viaje_margen_min", 30)
    bloqueo_hasta = calcular_bloqueo_hasta(llegada_utc, margen_min)

    bus = _bloquear_y_validar_bus(db, datos.bus_id)
    conductor = _bloquear_y_validar_conductor(db, datos.conductor_id)

    _validar_entidades_y_disponibilidad(
        db,
        ruta=ruta,
        bus=bus,
        conductor=conductor,
        salida_utc=salida_utc,
        llegada_utc=llegada_utc,
        bloqueo_hasta=bloqueo_hasta,
    )

    sillas_ids = list(
        db.scalars(
            select(Silla.id).where(Silla.bus_id == bus.id).order_by(Silla.id.asc())
        ).all()
    )
    if not sillas_ids:
        raise ErrorNegocio(
            codigo="VALIDACION",
            detail="El bus no tiene sillas configuradas.",
            status=422,
        )

    viaje = Viaje(
        ruta_id=ruta.id,
        bus_id=bus.id,
        conductor_id=conductor.id,
        salida_programada=salida_utc,
        llegada_estimada=llegada_utc,
        bloqueo_hasta=bloqueo_hasta,
        estado="programado",
        creado_por_id=actor_id,
    )
    try:
        db.add(viaje)
        db.flush()
        db.add_all(
            [
                SillaViaje(viaje_id=viaje.id, silla_id=silla_id, estado="disponible")
                for silla_id in sillas_ids
            ]
        )
        registrar_auditoria(
            db,
            actor_tipo="usuario",
            usuario_id=actor_id,
            entidad="viaje",
            entidad_id=int(viaje.id),
            accion="programar_viaje",
            valores_nuevos={"estado": "programado", "ruta_id": int(viaje.ruta_id)},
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


def listar_viajes(
    db: Session,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
    ruta_id: int | None = None,
    bus_id: int | None = None,
    conductor_id: int | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    ahora: datetime | None = None,
) -> tuple[list[ViajeOut], int]:
    """Lista viajes administrativos con filtros y paginación."""
    if fecha_desde is not None and fecha_hasta is not None and fecha_desde > fecha_hasta:
        raise ErrorNegocio(
            codigo="VALIDACION",
            detail="fecha_desde no puede ser posterior a fecha_hasta.",
            status=422,
        )

    filtros = []
    if estado is not None:
        filtros.append(Viaje.estado == estado)
    if ruta_id is not None:
        filtros.append(Viaje.ruta_id == ruta_id)
    if bus_id is not None:
        filtros.append(Viaje.bus_id == bus_id)
    if conductor_id is not None:
        filtros.append(Viaje.conductor_id == conductor_id)
    if fecha_desde is not None:
        inicio_utc = datetime.combine(
            fecha_desde, time.min, tzinfo=ZONA_BOGOTA
        ).astimezone(UTC)
        filtros.append(Viaje.salida_programada >= inicio_utc)
    if fecha_hasta is not None:
        fin_utc = datetime.combine(
            fecha_hasta + timedelta(days=1), time.min, tzinfo=ZONA_BOGOTA
        ).astimezone(UTC)
        filtros.append(Viaje.salida_programada < fin_utc)

    base = select(Viaje).where(*filtros)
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


def obtener_viaje(
    db: Session,
    viaje_id: int,
    *,
    ahora: datetime | None = None,
) -> ViajeDetalleOut:
    """Obtiene detalle completo del viaje o responde 404."""
    viaje = db.get(Viaje, viaje_id)
    if viaje is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )
    return construir_viaje_out(
        db,
        viaje,
        ahora=ahora,
        incluir_reprogramaciones=True,
    )  # type: ignore[return-value]


def editar_viaje(
    db: Session,
    viaje_id: int,
    datos: ViajeUpdate,
    *,
    ahora: datetime | None = None,
) -> ViajeDetalleOut:
    """Edita bus, conductor o llegada_estimada de un viaje programado sin ventas."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()
    preliminar = db.get(Viaje, viaje_id)
    if preliminar is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    bus_obj_id = datos.bus_id if datos.bus_id is not None else preliminar.bus_id
    cond_obj_id = (
        datos.conductor_id
        if datos.conductor_id is not None
        else preliminar.conductor_id
    )

    ruta = db.scalar(
        select(Ruta).where(Ruta.id == preliminar.ruta_id).with_for_update(read=True)
    )
    bus = _bloquear_y_validar_bus(db, bus_obj_id)
    conductor = _bloquear_y_validar_conductor(db, cond_obj_id)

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
            detail="Solo se pueden editar viajes en estado programado.",
            status=409,
        )

    tiquetes, reservas = contar_ventas_y_reservas(db, viaje.id)
    if tiquetes > 0 or reservas > 0:
        raise ErrorNegocio(
            codigo="VIAJE_CON_VENTAS",
            detail="No se puede editar un viaje con tiquetes vigentes o reservas activas.",
            status=409,
            detalles={
                "tiquetes_vigentes": tiquetes,
                "reservas_activas": reservas,
            },
        )

    llegada_nueva = (
        asegurar_utc(datos.llegada_estimada)
        if datos.llegada_estimada is not None
        else asegurar_utc(viaje.llegada_estimada)
    )
    salida_actual = asegurar_utc(viaje.salida_programada)
    if llegada_nueva <= salida_actual:
        raise ErrorNegocio(
            codigo="HORARIO_INVALIDO",
            detail="La llegada estimada debe ser posterior a la salida programada.",
            status=422,
        )

    margen_min = leer_parametro_entero(db, "viaje_margen_min", 30)
    bloqueo_nuevo = calcular_bloqueo_hasta(llegada_nueva, margen_min)

    _validar_entidades_y_disponibilidad(
        db,
        ruta=ruta,
        bus=bus,
        conductor=conductor,
        salida_utc=salida_actual,
        llegada_utc=llegada_nueva,
        bloqueo_hasta=bloqueo_nuevo,
        excluir_viaje_id=viaje.id,
    )

    viaje.bus_id = bus.id
    viaje.conductor_id = conductor.id
    viaje.llegada_estimada = llegada_nueva
    viaje.bloqueo_hasta = bloqueo_nuevo

    try:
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


def reprogramar_viaje(
    db: Session,
    viaje_id: int,
    datos: ReprogramarViajeIn,
    *,
    actor_id: int,
    ahora: datetime | None = None,
) -> ReprogramarViajeOut:
    """Reprograma un viaje programado (E9) y registra el cambio en reprogramacion_viaje."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()
    preliminar = db.get(Viaje, viaje_id)
    if preliminar is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    ruta = db.scalar(
        select(Ruta).where(Ruta.id == preliminar.ruta_id).with_for_update(read=True)
    )
    bus = db.scalar(
        select(Bus).where(Bus.id == preliminar.bus_id).with_for_update(read=True)
    )
    conductor = db.scalar(
        select(Conductor)
        .where(Conductor.id == preliminar.conductor_id)
        .with_for_update(read=True)
    )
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
            detail="Solo se pueden reprogramar viajes en estado programado.",
            status=409,
        )

    salida_anterior = asegurar_utc(viaje.salida_programada)
    duracion_original = asegurar_utc(viaje.llegada_estimada) - salida_anterior

    salida_nueva, llegada_nueva = validar_horario_viaje(
        datos.salida_nueva,
        datos.llegada_estimada_nueva,
        ahora=instante_actual,
        duracion_estimada_min=max(1, int(duracion_original.total_seconds() // 60)),
    )
    if datos.llegada_estimada_nueva is None:
        llegada_nueva = salida_nueva + duracion_original

    if salida_nueva == salida_anterior:
        raise ErrorNegocio(
            codigo="HORARIO_INVALIDO",
            detail="La nueva salida debe ser distinta a la salida programada actual.",
            status=422,
        )

    margen_min = leer_parametro_entero(db, "viaje_margen_min", 30)
    bloqueo_nuevo = calcular_bloqueo_hasta(llegada_nueva, margen_min)

    _validar_entidades_y_disponibilidad(
        db,
        ruta=ruta,
        bus=bus,
        conductor=conductor,
        salida_utc=salida_nueva,
        llegada_utc=llegada_nueva,
        bloqueo_hasta=bloqueo_nuevo,
        excluir_viaje_id=viaje.id,
    )

    umbral_min = leer_parametro_entero(db, "reprogramacion_umbral_min", 30)
    habilita_reembolso = es_reprogramacion_mayor(
        salida_anterior,
        salida_nueva,
        umbral_min,
    )
    diferencia_min = calcular_diferencia_min(salida_anterior, salida_nueva)

    viaje.salida_programada = salida_nueva
    viaje.llegada_estimada = llegada_nueva
    viaje.bloqueo_hasta = bloqueo_nuevo

    try:
        db.flush()
        db.add(
            ReprogramacionViaje(
                viaje_id=viaje.id,
                salida_anterior=salida_anterior,
                salida_nueva=salida_nueva,
                motivo=datos.motivo,
                usuario_id=actor_id,
            )
        )
        registrar_auditoria(
            db,
            actor_tipo="usuario",
            usuario_id=actor_id,
            entidad="viaje",
            entidad_id=int(viaje.id),
            accion="reprogramar_viaje",
            valores_anteriores={"salida_programada": salida_anterior.isoformat()},
            valores_nuevos={"salida_programada": salida_nueva.isoformat()},
            creado_en=instante_actual,
            flush=False,
        )
        if habilita_reembolso:
            notificar_compradores_viaje(
                db,
                viaje=viaje,
                tipo="viaje_reprogramado",
                extra_carga={
                    "salida_anterior": salida_anterior.isoformat(),
                    "salida_nueva": salida_nueva.isoformat(),
                    "motivo": datos.motivo,
                },
            )
        db.commit()
        db.refresh(viaje)
    except DBAPIError as error:
        db.rollback()
        raise traducir_error_db(error) from error

    detalle = construir_viaje_out(
        db,
        viaje,
        ahora=instante_actual,
        incluir_reprogramaciones=True,
    )
    return ReprogramarViajeOut(
        **detalle.model_dump(),
        diferencia_min=diferencia_min,
        habilita_reembolso_cien=habilita_reembolso,
    )


def cancelar_viaje(
    db: Session | None,
    viaje_id: int,
    motivo: str,
    *,
    actor_id: int,
    ahora: datetime | None = None,
    session_factory: Callable[[], Session] | None = None,
) -> CancelarViajeResultadoOut:
    """Cancela un viaje programado (E6): libera reservas y reembolsa tiquetes al 100 %."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()

    def _unidad(ses: Session) -> CancelarViajeResultadoOut:
        viaje = ses.scalar(select(Viaje).where(Viaje.id == viaje_id).with_for_update())
        if viaje is None:
            raise ErrorNegocio(
                codigo="VIAJE_NO_ENCONTRADO",
                detail="Viaje no encontrado.",
                status=404,
            )

        if viaje.estado != "programado":
            raise ErrorNegocio(
                codigo="VIAJE_ESTADO_INVALIDO",
                detail="Solo se pueden cancelar viajes en estado programado.",
                status=409,
            )

        tiene_abordado = ses.scalar(
            select(Tiquete.id)
            .where(
                Tiquete.viaje_id == viaje.id,
                Tiquete.estado == "abordado",
            )
            .limit(1)
        )
        if tiene_abordado is not None:
            raise ErrorNegocio(
                codigo="VIAJE_CON_TIQUETES_ABORDADOS",
                detail="No se puede cancelar el viaje porque ya tiene pasajeros abordados.",
                status=409,
            )

        sillas = list(
            ses.scalars(
                select(SillaViaje)
                .where(SillaViaje.viaje_id == viaje.id)
                .order_by(SillaViaje.id.asc())
                .with_for_update()
            ).all()
        )
        sillas_map = {int(sv.id): sv for sv in sillas}

        compras = list(
            ses.scalars(
                select(Compra)
                .where(Compra.viaje_id == viaje.id)
                .order_by(Compra.id.asc())
                .with_for_update()
            ).all()
        )
        compras_map = {int(c.id): c for c in compras}

        reservas_activas = list(
            ses.scalars(
                select(Reserva)
                .join(Compra, Compra.id == Reserva.compra_id)
                .where(
                    Compra.viaje_id == viaje.id,
                    Reserva.estado == "activa",
                )
                .order_by(Reserva.id.asc())
                .with_for_update()
            ).all()
        )

        pagos_aprobados = list(
            ses.scalars(
                select(Pago)
                .join(Compra, Compra.id == Pago.compra_id)
                .where(
                    Compra.viaje_id == viaje.id,
                    Pago.estado == "aprobado",
                )
                .order_by(Pago.id.asc())
                .with_for_update()
            ).all()
        )
        pagos_por_compra = {int(p.compra_id): p for p in pagos_aprobados}

        tiquetes_emitidos = list(
            ses.scalars(
                select(Tiquete)
                .where(
                    Tiquete.viaje_id == viaje.id,
                    Tiquete.estado == "emitido",
                )
                .order_by(Tiquete.id.asc())
                .with_for_update()
            ).all()
        )

        # Notificar a compradores afectados mientras los tiquetes emitidos aún son visibles
        if tiquetes_emitidos:
            notificar_compradores_viaje(
                ses,
                viaje=viaje,
                tipo="viaje_cancelado",
                extra_carga={"motivo": motivo},
            )

        reservas_liberadas = 0
        for reserva in reservas_activas:
            detalles = list(
                ses.scalars(
                    select(DetalleReserva)
                    .where(
                        DetalleReserva.reserva_id == reserva.id,
                        DetalleReserva.activo.is_(True),
                    )
                    .order_by(DetalleReserva.id.asc())
                    .with_for_update()
                ).all()
            )
            for det in detalles:
                det.activo = False
                sv = sillas_map.get(int(det.silla_viaje_id))
                if sv is not None:
                    sv.estado = "disponible"
            reserva.estado = "liberada"
            reserva.motivo_cierre = "viaje_cancelado"
            reserva.cerrada_en = instante_actual
            compra_res = compras_map.get(int(reserva.compra_id))
            if compra_res is not None and compra_res.estado == "pendiente":
                compra_res.estado = "abandonada"
            reservas_liberadas += 1

        tiquetes_cancelados = 0
        reembolsos_creados = 0
        compras_tiquetes_ids: set[int] = set()
        for tiq in tiquetes_emitidos:
            tiq.estado = "cancelado_por_empresa"
            sv = sillas_map.get(int(tiq.silla_viaje_id))
            if sv is not None:
                sv.estado = "disponible"

            cancelacion = Cancelacion(
                tiquete_id=tiq.id,
                origen="empresa",
                regla_aplicada="cancelacion_viaje",
                solicitada_por_id=actor_id,
                minutos_antelacion=0,
                porcentaje_reembolso=Decimal(100),
                valor_reembolso=tiq.precio,
                creado_en=instante_actual,
            )
            ses.add(cancelacion)
            ses.flush()

            pago = pagos_por_compra.get(int(tiq.compra_id))
            if pago is None:
                raise ErrorNegocio(
                    codigo="ERROR_INTERNO_BD",
                    detail="No se encontró pago aprobado asociado al tiquete emitido.",
                    status=500,
                )

            reembolso = Reembolso(
                pago_id=pago.id,
                cancelacion_id=cancelacion.id,
                motivo="cancelacion_empresa",
                valor=tiq.precio,
                estado="pendiente",
                creado_en=instante_actual,
            )
            ses.add(reembolso)
            tiquetes_cancelados += 1
            reembolsos_creados += 1
            compras_tiquetes_ids.add(int(tiq.compra_id))

        for compra_id in compras_tiquetes_ids:
            compra = compras_map[compra_id]
            compra.estado = "cancelada"

        # Persistir sillas/reservas/tiquetes antes de cerrar el viaje (trg_viaje_cierre)
        ses.flush()

        viaje.estado = "cancelado"
        viaje.motivo_cancelacion = motivo
        viaje.cancelado_por_id = actor_id
        viaje.cancelado_en = instante_actual

        registrar_auditoria(
            ses,
            actor_tipo="usuario",
            usuario_id=actor_id,
            entidad="viaje",
            entidad_id=int(viaje.id),
            accion="cancelar_viaje",
            valores_anteriores={"estado": "programado"},
            valores_nuevos={
                "estado": "cancelado",
                "motivo": motivo,
                "reservas_liberadas": reservas_liberadas,
                "tiquetes_cancelados": tiquetes_cancelados,
                "reembolsos_creados": reembolsos_creados,
            },
            creado_en=instante_actual,
            flush=False,
        )

        return CancelarViajeResultadoOut(
            viaje_id=int(viaje.id),
            estado=viaje.estado,
            motivo_cancelacion=motivo,
            reservas_liberadas=reservas_liberadas,
            tiquetes_cancelados=tiquetes_cancelados,
            reembolsos_creados=reembolsos_creados,
        )

    return ejecutar_en_contexto(db, session_factory, _unidad)


def cambiar_conductor(
    db: Session,
    viaje_id: int,
    conductor_id: int,
    *,
    actor_id: int,
    ahora: datetime | None = None,
) -> ViajeDetalleOut:
    """Cambia el conductor de un viaje programado aun con ventas (RN-VIA-13)."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()
    preliminar = db.get(Viaje, viaje_id)
    if preliminar is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    conductor = _bloquear_y_validar_conductor(db, conductor_id)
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
            detail="Solo se puede cambiar el conductor de viajes en estado programado.",
            status=409,
        )

    salida_utc = asegurar_utc(viaje.salida_programada)
    llegada_utc = asegurar_utc(viaje.llegada_estimada)
    bloqueo_utc = asegurar_utc(viaje.bloqueo_hasta)

    apt_cond = conductor_apto(db, conductor.id, llegada_utc)
    if not apt_cond.apto:
        raise ErrorNegocio(
            codigo="CONDUCTOR_NO_APTO",
            detail="El conductor no está habilitado para realizar el viaje.",
            status=422,
            detalles={"motivos": apt_cond.motivos},
        )

    max_horas_24h = leer_parametro_horas_24h(db)
    viajes_cond = _obtener_viajes_conductor_ventana(
        db,
        conductor.id,
        salida_utc,
        llegada_utc,
        excluir_viaje_id=viaje.id,
    )
    validar_horas_24h(viajes_cond, salida_utc, llegada_utc, max_horas_24h)

    if _tiene_cruce(
        db,
        conductor_id=conductor.id,
        salida=salida_utc,
        bloqueo=bloqueo_utc,
        excluir_viaje_id=viaje.id,
    ):
        raise ErrorNegocio(
            codigo="CRUCE_HORARIO_CONDUCTOR",
            detail="El conductor ya tiene un viaje programado en ese horario.",
            status=409,
        )

    conductor_anterior_id = int(viaje.conductor_id)
    viaje.conductor_id = conductor.id

    try:
        registrar_auditoria(
            db,
            actor_tipo="usuario",
            usuario_id=actor_id,
            entidad="viaje",
            entidad_id=int(viaje.id),
            accion="cambiar_conductor",
            valores_anteriores={"conductor_id": conductor_anterior_id},
            valores_nuevos={"conductor_id": int(conductor.id)},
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


def listar_reprogramaciones(db: Session, viaje_id: int) -> list[ReprogramacionViaje]:
    """Lista historial de reprogramaciones del viaje ordenado por creado_en DESC."""
    if db.get(Viaje, viaje_id) is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )
    return list(
        db.scalars(
            select(ReprogramacionViaje)
            .where(ReprogramacionViaje.viaje_id == viaje_id)
            .order_by(
                ReprogramacionViaje.creado_en.desc(),
                ReprogramacionViaje.id.desc(),
            )
        ).all()
    )


def listar_buses_disponibles(
    db: Session,
    *,
    ruta_id: int,
    salida_programada: datetime,
    llegada_estimada: datetime | None = None,
    excluir_viaje_id: int | None = None,
    ahora: datetime | None = None,
) -> list[BusDisponibleOut]:
    """Devuelve buses activos sin cruce, con documentos vigentes y continuidad geográfica."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()
    ruta = db.get(Ruta, ruta_id)
    if ruta is None:
        raise ErrorNegocio(
            codigo="RUTA_NO_ENCONTRADA",
            detail="La ruta indicada no existe.",
            status=422,
        )
    if ruta.estado != "activa":
        raise ErrorNegocio(
            codigo="RUTA_INACTIVA",
            detail="La ruta indicada no está activa.",
            status=422,
        )

    salida_utc, llegada_utc = validar_horario_viaje(
        salida_programada,
        llegada_estimada,
        ahora=instante_actual,
        duracion_estimada_min=ruta.duracion_estimada_min,
    )
    margen_min = leer_parametro_entero(db, "viaje_margen_min", 30)
    bloqueo_hasta = calcular_bloqueo_hasta(llegada_utc, margen_min)

    cruce_filtros = [
        Viaje.bus_id == Bus.id,
        Viaje.estado != "cancelado",
        Viaje.salida_programada < bloqueo_hasta,
        Viaje.bloqueo_hasta > salida_utc,
    ]
    if excluir_viaje_id is not None:
        cruce_filtros.append(Viaje.id != excluir_viaje_id)

    buses = list(
        db.scalars(
            select(Bus)
            .where(
                Bus.estado == "activo",
                ~select(Viaje.id).where(and_(*cruce_filtros)).exists(),
            )
            .order_by(Bus.placa.asc(), Bus.id.asc())
        ).all()
    )

    disponibles: list[BusDisponibleOut] = []
    for bus in buses:
        if not bus_documentos_vigentes(db, bus.id, llegada_utc).vigente:
            continue
        ok_cont, _, _ = _evaluar_continuidad_bus(
            db,
            bus,
            ruta,
            salida_utc,
            excluir_viaje_id=excluir_viaje_id,
        )
        if not ok_cont:
            continue
        capacidad = int(
            db.scalar(select(func.count(Silla.id)).where(Silla.bus_id == bus.id)) or 0
        )
        disponibles.append(
            BusDisponibleOut(
                id=bus.id,
                placa=bus.placa,
                modelo=bus.modelo,
                capacidad=capacidad,
                terminal_actual_id=bus.terminal_actual_id,
            )
        )
    return disponibles


def listar_conductores_disponibles(
    db: Session,
    *,
    salida_programada: datetime,
    llegada_estimada: datetime,
    excluir_viaje_id: int | None = None,
    ahora: datetime | None = None,
) -> list[ConductorDisponibleOut]:
    """Devuelve conductores activos, aptos, sin cruce y dentro de PAR-16."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()
    salida_utc, llegada_utc = validar_horario_viaje(
        salida_programada,
        llegada_estimada,
        ahora=instante_actual,
    )
    margen_min = leer_parametro_entero(db, "viaje_margen_min", 30)
    bloqueo_hasta = calcular_bloqueo_hasta(llegada_utc, margen_min)
    max_horas_24h = leer_parametro_horas_24h(db)

    cruce_filtros = [
        Viaje.conductor_id == Conductor.id,
        Viaje.estado != "cancelado",
        Viaje.salida_programada < bloqueo_hasta,
        Viaje.bloqueo_hasta > salida_utc,
    ]
    if excluir_viaje_id is not None:
        cruce_filtros.append(Viaje.id != excluir_viaje_id)

    conductores = list(
        db.scalars(
            select(Conductor)
            .where(
                Conductor.estado == "activo",
                ~select(Viaje.id).where(and_(*cruce_filtros)).exists(),
            )
            .order_by(Conductor.nombre.asc(), Conductor.id.asc())
        ).all()
    )

    disponibles: list[ConductorDisponibleOut] = []
    for conductor in conductores:
        if not conductor_apto(db, conductor.id, llegada_utc).apto:
            continue
        if max_horas_24h is not None:
            viajes_cond = _obtener_viajes_conductor_ventana(
                db,
                conductor.id,
                salida_utc,
                llegada_utc,
                excluir_viaje_id=excluir_viaje_id,
            )
            try:
                validar_horas_24h(viajes_cond, salida_utc, llegada_utc, max_horas_24h)
            except ErrorNegocio:
                continue
        disponibles.append(ConductorDisponibleOut.model_validate(conductor))
    return disponibles
