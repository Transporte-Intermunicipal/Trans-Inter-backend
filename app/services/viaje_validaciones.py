from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.errors import ErrorNegocio

_MICROSEGUNDOS_HORA = 3_600 * 1_000_000


def asegurar_utc(instante: datetime) -> datetime:
    """Exige datetime con zona horaria y lo normaliza a UTC."""
    if instante.tzinfo is None or instante.utcoffset() is None:
        raise ErrorNegocio(
            codigo="HORARIO_INVALIDO",
            detail="La fecha y hora debe incluir zona horaria.",
            status=422,
        )
    return instante.astimezone(UTC)


def validar_horario_viaje(
    salida_programada: datetime,
    llegada_estimada: datetime | None,
    *,
    ahora: datetime,
    duracion_estimada_min: int | None = None,
) -> tuple[datetime, datetime]:
    """Valida que salida_programada sea futura y llegada_estimada posterior."""
    salida_utc = asegurar_utc(salida_programada)
    ahora_utc = asegurar_utc(ahora)

    if salida_utc <= ahora_utc:
        raise ErrorNegocio(
            codigo="HORARIO_INVALIDO",
            detail="La salida programada debe ser posterior al momento actual.",
            status=422,
        )

    if llegada_estimada is None:
        if duracion_estimada_min is None or duracion_estimada_min <= 0:
            raise ErrorNegocio(
                codigo="HORARIO_INVALIDO",
                detail="No se pudo calcular la llegada estimada sin duración de ruta.",
                status=422,
            )
        llegada_utc = salida_utc + timedelta(minutes=duracion_estimada_min)
    else:
        llegada_utc = asegurar_utc(llegada_estimada)

    if llegada_utc <= salida_utc:
        raise ErrorNegocio(
            codigo="HORARIO_INVALIDO",
            detail="La llegada estimada debe ser posterior a la salida programada.",
            status=422,
        )

    return salida_utc, llegada_utc


def calcular_bloqueo_hasta(llegada_estimada: datetime, margen_min: int) -> datetime:
    """Suma PAR-07 minutos a llegada_estimada para obtener bloqueo_hasta."""
    return asegurar_utc(llegada_estimada) + timedelta(minutes=margen_min)


def _microsegundos(td: timedelta) -> int:
    return (td.days * 86_400 + td.seconds) * 1_000_000 + td.microseconds


def _solapamiento_microsegundos(
    seg_inicio: datetime,
    seg_fin: datetime,
    ven_inicio: datetime,
    ven_fin: datetime,
) -> int:
    inicio = max(seg_inicio, ven_inicio)
    fin = min(seg_fin, ven_fin)
    if fin <= inicio:
        return 0
    return _microsegundos(fin - inicio)


def validar_horas_24h(
    viajes_existentes: Sequence[tuple[datetime, datetime]],
    inicio_candidato: datetime,
    fin_candidato: datetime,
    max_horas_24h: Decimal | float | None,
) -> Decimal:
    """Verifica que ninguna ventana móvil de 24 h supere PAR-16 horas de conducción."""
    if max_horas_24h is None:
        return Decimal(0)

    tope_dec = Decimal(str(max_horas_24h))
    tope_us = int(tope_dec * _MICROSEGUNDOS_HORA)

    segmentos = [
        (asegurar_utc(ini), asegurar_utc(fin))
        for ini, fin in list(viajes_existentes) + [(inicio_candidato, fin_candidato)]
    ]

    ventanas: list[tuple[datetime, datetime]] = []
    ventana = timedelta(hours=24)
    for ini, fin in segmentos:
        ventanas.append((ini, ini + ventana))
        ventanas.append((fin - ventana, fin))

    max_us = 0
    for w_ini, w_fin in ventanas:
        total_us = sum(
            _solapamiento_microsegundos(seg_ini, seg_fin, w_ini, w_fin)
            for seg_ini, seg_fin in segmentos
        )
        max_us = max(max_us, total_us)

    acumulado_horas = (Decimal(max_us) / Decimal(_MICROSEGUNDOS_HORA)).quantize(
        Decimal("0.01")
    )
    if max_us > tope_us:
        raise ErrorNegocio(
            codigo="HORAS_CONDUCCION_EXCEDIDAS",
            detail="El conductor excede el máximo de horas de conducción en 24 horas (PAR-16).",
            status=422,
            detalles={
                "max_horas_24h": float(tope_dec),
                "horas_acumuladas": float(acumulado_horas),
            },
        )
    return acumulado_horas


def calcular_retraso_min(
    salida_programada: datetime,
    salida_real: datetime | None,
    ahora: datetime,
) -> int:
    """Calcula minutos de retraso respecto a salida_real o respecto a ahora."""
    referencia = asegurar_utc(salida_real) if salida_real is not None else asegurar_utc(ahora)
    diff_seg = (referencia - asegurar_utc(salida_programada)).total_seconds()
    return max(0, int(diff_seg // 60))


def evaluar_en_riesgo(
    estado: str,
    bloqueo_hasta: datetime,
    retraso_min: int,
    siguiente_salida: datetime | None,
) -> bool:
    """Indica si el retraso proyectado invade el siguiente viaje no cancelado."""
    if estado not in ("programado", "en_curso") or retraso_min <= 0 or siguiente_salida is None:
        return False
    fin_proyectado = asegurar_utc(bloqueo_hasta) + timedelta(minutes=retraso_min)
    return fin_proyectado > asegurar_utc(siguiente_salida)


def evaluar_venta_abierta(
    estado: str,
    salida_programada: datetime,
    ahora: datetime,
    cierre_antes_min: int,
    anticipacion_max_dias: int,
) -> bool:
    """Evalúa si un viaje está en ventana activa de venta [ahora + PAR-03, ahora + PAR-04]."""
    if estado != "programado":
        return False
    salida_utc = asegurar_utc(salida_programada)
    ahora_utc = asegurar_utc(ahora)
    cierre = ahora_utc + timedelta(minutes=cierre_antes_min)
    anticipacion = ahora_utc + timedelta(days=anticipacion_max_dias)
    return cierre <= salida_utc <= anticipacion


def es_reprogramacion_mayor(
    salida_anterior: datetime,
    salida_nueva: datetime,
    umbral_min: int,
) -> bool:
    """Determina si el desplazamiento absoluto de horario alcanza o supera PAR-18."""
    delta_seg = abs(
        (asegurar_utc(salida_nueva) - asegurar_utc(salida_anterior)).total_seconds()
    )
    return delta_seg >= umbral_min * 60


def calcular_diferencia_min(salida_anterior: datetime, salida_nueva: datetime) -> int:
    """Devuelve la diferencia en minutos (con signo) entre salida_nueva y salida_anterior."""
    return int(
        (asegurar_utc(salida_nueva) - asegurar_utc(salida_anterior)).total_seconds() // 60
    )
