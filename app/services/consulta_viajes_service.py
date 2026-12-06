from datetime import UTC, date, datetime, timedelta

from sqlalchemy import and_, exists, func, select
from sqlalchemy.orm import Session, aliased

from app.core.errors import ErrorNegocio
from app.models import (
    Bus,
    DetalleReserva,
    Pago,
    ParadaRuta,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Viaje,
)
from app.schemas.consulta import (
    MapaSillasOut,
    ParadaItinerarioOut,
    SillaMapaOut,
    TerminalConsultaOut,
    ViajePublicoDetalleOut,
    ViajePublicoOut,
)
from app.services.parametros import obtener_parametro
from app.utils.fechas import ahora_utc, rango_dia_bogota_utc
from app.utils.paginacion import Paginacion


def _leer_parametro_entero(db: Session, clave: str, default: int) -> int:
    try:
        return obtener_parametro(db, clave, int)
    except ValueError:
        return default


def calcular_hora_estimada_paso(
    salida_programada: datetime,
    minutos_desde_origen: int,
) -> datetime:
    """Calcula la hora estimada de paso en UTC sumando minutos_desde_origen."""
    base = (
        salida_programada.replace(tzinfo=UTC)
        if salida_programada.tzinfo is None
        else salida_programada.astimezone(UTC)
    )
    return base + timedelta(minutes=minutos_desde_origen)


def clave_orden_silla(numero: str) -> tuple[int, int, str]:
    """Orden numérico natural para números de silla ('1', '2', ..., '10', '11')."""
    limpio = numero.strip()
    if limpio.isdigit():
        return (0, int(limpio), limpio)
    return (1, 0, limpio)


def venta_abierta_publica(
    estado: str,
    salida_programada: datetime,
    ahora: datetime,
    cierre_antes_min: int,
    anticipacion_max_dias: int,
) -> bool:
    """Evalúa RN-CON-03: viaje programado con salida en (ahora + PAR-03, ahora + PAR-04]."""
    if estado != "programado":
        return False
    salida_utc = (
        salida_programada.replace(tzinfo=UTC)
        if salida_programada.tzinfo is None
        else salida_programada.astimezone(UTC)
    )
    ahora_utc_val = (
        ahora.replace(tzinfo=UTC) if ahora.tzinfo is None else ahora.astimezone(UTC)
    )
    return (
        ahora_utc_val + timedelta(minutes=cierre_antes_min)
        < salida_utc
        <= ahora_utc_val + timedelta(days=anticipacion_max_dias)
    )


def _estado_efectivo_silla(
    estado_silla: str,
    reserva_estado: str | None,
    reserva_expiracion: datetime | None,
    tiene_pago_vigente: bool,
    ahora: datetime,
) -> str:
    """Calcula el estado efectivo aplicando RN-RES-09 y gracia PAR-02 (RN-RES-10)."""
    if estado_silla == "disponible":
        return "disponible"
    if estado_silla == "ocupada":
        return "ocupada"
    if reserva_estado != "activa" or reserva_expiracion is None:
        return "disponible"
    exp_utc = (
        reserva_expiracion.replace(tzinfo=UTC)
        if reserva_expiracion.tzinfo is None
        else reserva_expiracion.astimezone(UTC)
    )
    if exp_utc >= ahora or tiene_pago_vigente:
        return "reservada"
    return "disponible"


def _obtener_sillas_efectivas(
    db: Session,
    viaje_id: int,
    ahora: datetime,
) -> list[SillaMapaOut]:
    pago_pendiente_vigente = exists(
        select(Pago.id).where(
            Pago.compra_id == Reserva.compra_id,
            Pago.estado == "pendiente",
            Pago.fecha_expiracion > ahora,
        )
    )
    filas = db.execute(
        select(
            SillaViaje.id,
            Silla.numero,
            Silla.tipo,
            SillaViaje.estado,
            Reserva.estado.label("reserva_estado"),
            Reserva.fecha_expiracion.label("reserva_expiracion"),
            pago_pendiente_vigente.label("pago_vigente"),
        )
        .join(Silla, Silla.id == SillaViaje.silla_id)
        .outerjoin(
            DetalleReserva,
            and_(
                DetalleReserva.silla_viaje_id == SillaViaje.id,
                DetalleReserva.activo.is_(True),
            ),
        )
        .outerjoin(Reserva, Reserva.id == DetalleReserva.reserva_id)
        .where(SillaViaje.viaje_id == viaje_id)
    ).all()

    sillas = [
        SillaMapaOut(
            id=fila.id,
            numero=fila.numero,
            tipo=fila.tipo,
            estado=_estado_efectivo_silla(
                fila.estado,
                fila.reserva_estado,
                fila.reserva_expiracion,
                bool(fila.pago_vigente),
                ahora,
            ),
        )
        for fila in filas
    ]
    sillas.sort(key=lambda item: clave_orden_silla(item.numero))
    return sillas


def _contar_capacidad_y_libres(
    db: Session,
    viaje_id: int,
    ahora: datetime,
) -> tuple[int, int]:
    sillas = _obtener_sillas_efectivas(db, viaje_id, ahora)
    capacidad = len(sillas)
    libres = sum(1 for silla in sillas if silla.estado == "disponible")
    return capacidad, libres


def buscar_viajes(
    db: Session,
    *,
    origen_id: int,
    destino_id: int,
    fecha: date,
    paginacion: Paginacion,
    ahora: datetime | None = None,
) -> tuple[list[ViajePublicoOut], int]:
    """Busca viajes programados en ventana de venta para origen, destino y fecha en Bogotá."""
    if origen_id == destino_id:
        raise ErrorNegocio(
            codigo="RUTA_TERMINAL_IGUAL",
            detail="La terminal de origen y destino deben ser diferentes.",
            status=422,
        )

    instante_actual = ahora if ahora is not None else ahora_utc()
    inicio_dia_utc, fin_dia_utc = rango_dia_bogota_utc(fecha)
    cierre_min = _leer_parametro_entero(db, "venta_cierre_antes_min", 30)
    anticipacion_dias = _leer_parametro_entero(db, "venta_anticipacion_max_dias", 7)

    limite_inf = max(
        inicio_dia_utc,
        instante_actual + timedelta(minutes=cierre_min),
    )
    limite_sup_ventana = instante_actual + timedelta(days=anticipacion_dias)

    t_origen = aliased(Terminal)
    t_destino = aliased(Terminal)

    condicion_ventana = (
        (Viaje.salida_programada > instante_actual + timedelta(minutes=cierre_min))
        & (Viaje.salida_programada >= inicio_dia_utc)
        & (Viaje.salida_programada < fin_dia_utc)
        & (Viaje.salida_programada <= limite_sup_ventana)
    )
    _ = limite_inf  # claridad de límites

    base = (
        select(
            Viaje,
            Ruta,
            t_origen,
            t_destino,
            Bus.modelo.label("bus_modelo"),
        )
        .join(Ruta, Ruta.id == Viaje.ruta_id)
        .join(t_origen, t_origen.id == Ruta.terminal_origen_id)
        .join(t_destino, t_destino.id == Ruta.terminal_destino_id)
        .join(Bus, Bus.id == Viaje.bus_id)
        .where(
            Viaje.estado == "programado",
            Ruta.estado == "activa",
            t_origen.estado == "activa",
            t_destino.estado == "activa",
            Ruta.terminal_origen_id == origen_id,
            Ruta.terminal_destino_id == destino_id,
            condicion_ventana,
        )
    )

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    filas = db.execute(
        base.order_by(Viaje.salida_programada.asc(), Viaje.id.asc())
        .offset(paginacion.offset)
        .limit(paginacion.tamano)
    ).all()

    items: list[ViajePublicoOut] = []
    for viaje, ruta, origen, destino, bus_modelo in filas:
        capacidad, libres = _contar_capacidad_y_libres(db, viaje.id, instante_actual)
        items.append(
            ViajePublicoOut(
                id=viaje.id,
                salida_programada=viaje.salida_programada,
                llegada_estimada=viaje.llegada_estimada,
                duracion_estimada_min=ruta.duracion_estimada_min,
                precio=int(ruta.precio),
                origen=TerminalConsultaOut.model_validate(origen),
                destino=TerminalConsultaOut.model_validate(destino),
                bus_modelo=bus_modelo,
                capacidad=capacidad,
                sillas_libres=libres,
                agotado=libres == 0,
            )
        )
    return items, total


def detalle_viaje(
    db: Session,
    viaje_id: int,
    *,
    ahora: datetime | None = None,
) -> ViajePublicoDetalleOut:
    """Devuelve detalle público del viaje programado con itinerario de paradas estimadas."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    t_origen = aliased(Terminal)
    t_destino = aliased(Terminal)

    fila = db.execute(
        select(
            Viaje,
            Ruta,
            t_origen,
            t_destino,
            Bus.modelo.label("bus_modelo"),
        )
        .join(Ruta, Ruta.id == Viaje.ruta_id)
        .join(t_origen, t_origen.id == Ruta.terminal_origen_id)
        .join(t_destino, t_destino.id == Ruta.terminal_destino_id)
        .join(Bus, Bus.id == Viaje.bus_id)
        .where(
            Viaje.id == viaje_id,
            Viaje.estado == "programado",
        )
    ).first()

    if fila is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    viaje, ruta, origen, destino, bus_modelo = fila
    capacidad, libres = _contar_capacidad_y_libres(db, viaje.id, instante_actual)
    cierre_min = _leer_parametro_entero(db, "venta_cierre_antes_min", 30)
    anticipacion_dias = _leer_parametro_entero(db, "venta_anticipacion_max_dias", 7)
    duracion_parada_min = _leer_parametro_entero(db, "parada_duracion_min", 20)

    paradas_db = list(
        db.scalars(
            select(ParadaRuta)
            .where(ParadaRuta.ruta_id == ruta.id)
            .order_by(ParadaRuta.orden.asc())
        ).all()
    )
    paradas_out = [
        ParadaItinerarioOut(
            orden=parada.orden,
            tipo=parada.tipo,
            nombre=parada.nombre,
            minutos_desde_origen=parada.minutos_desde_origen,
            hora_estimada_paso=calcular_hora_estimada_paso(
                viaje.salida_programada,
                parada.minutos_desde_origen,
            ),
            es_estimada=True,
        )
        for parada in paradas_db
    ]

    return ViajePublicoDetalleOut(
        id=viaje.id,
        salida_programada=viaje.salida_programada,
        llegada_estimada=viaje.llegada_estimada,
        duracion_estimada_min=ruta.duracion_estimada_min,
        precio=int(ruta.precio),
        origen=TerminalConsultaOut.model_validate(origen),
        destino=TerminalConsultaOut.model_validate(destino),
        bus_modelo=bus_modelo,
        capacidad=capacidad,
        sillas_libres=libres,
        agotado=libres == 0,
        venta_abierta=venta_abierta_publica(
            viaje.estado,
            viaje.salida_programada,
            instante_actual,
            cierre_min,
            anticipacion_dias,
        ),
        duracion_parada_min=duracion_parada_min,
        paradas=paradas_out,
    )


def mapa_sillas(
    db: Session,
    viaje_id: int,
    *,
    ahora: datetime | None = None,
) -> MapaSillasOut:
    """Devuelve el mapa público de sillas del viaje programado sin PII."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    viaje = db.scalar(
        select(Viaje).where(
            Viaje.id == viaje_id,
            Viaje.estado == "programado",
        )
    )
    if viaje is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    cierre_min = _leer_parametro_entero(db, "venta_cierre_antes_min", 30)
    anticipacion_dias = _leer_parametro_entero(db, "venta_anticipacion_max_dias", 7)
    sillas = _obtener_sillas_efectivas(db, viaje.id, instante_actual)
    capacidad = len(sillas)
    libres = sum(1 for s in sillas if s.estado == "disponible")

    return MapaSillasOut(
        viaje_id=viaje.id,
        capacidad=capacidad,
        sillas_libres=libres,
        venta_abierta=venta_abierta_publica(
            viaje.estado,
            viaje.salida_programada,
            instante_actual,
            cierre_min,
            anticipacion_dias,
        ),
        sillas=sillas,
    )
