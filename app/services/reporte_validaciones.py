import math
from datetime import date, datetime, timedelta

from app.core.errors import ErrorNegocio
from app.services.viaje_validaciones import asegurar_utc
from app.utils.fechas import rango_dia_bogota_utc

MAX_DIAS_RANGO = 366
UMBRAL_PUNTUALIDAD_MIN = 5


def validar_rango_fechas(fecha_desde: date, fecha_hasta: date) -> tuple[date, date]:
    """Valida orden y amplitud máxima de 366 días calendario para rangos de reporte."""
    if fecha_desde > fecha_hasta:
        raise ErrorNegocio(
            codigo="RANGO_FECHAS_INVALIDO",
            detail="La fecha inicial no puede ser posterior a la fecha final.",
            status=422,
        )
    dias = (fecha_hasta - fecha_desde).days + 1
    if dias > MAX_DIAS_RANGO:
        raise ErrorNegocio(
            codigo="RANGO_FECHAS_INVALIDO",
            detail=f"El rango de fechas no puede superar {MAX_DIAS_RANGO} días.",
            status=422,
        )
    return fecha_desde, fecha_hasta


def rango_fechas_bogota_utc(fecha_desde: date, fecha_hasta: date) -> tuple[datetime, datetime]:
    """Convierte [fecha_desde, fecha_hasta] en America/Bogota al intervalo semiabierto en UTC."""
    validar_rango_fechas(fecha_desde, fecha_hasta)
    inicio_utc, _ = rango_dia_bogota_utc(fecha_desde)
    _, fin_utc = rango_dia_bogota_utc(fecha_hasta)
    return inicio_utc, fin_utc


def calcular_ocupacion_pct(ocupadas: int, capacidad: int) -> float:
    """Calcula el porcentaje de ocupación redondeado a dos decimales."""
    if capacidad <= 0:
        return 0.0
    return round(100.0 * ocupadas / capacidad, 2)


def es_viaje_a_tiempo(retraso_min: int) -> bool:
    """Indica si un viaje finalizado salió dentro del umbral operativo de puntualidad."""
    return retraso_min <= UMBRAL_PUNTUALIDAD_MIN


def calcular_solapamiento_proyectado_min(
    bloqueo_hasta: datetime,
    retraso_min: int,
    siguiente_salida: datetime,
) -> int:
    """Devuelve minutos de invasión sobre el siguiente viaje (0 si cumple borde H10)."""
    if retraso_min <= 0:
        return 0
    bloqueo_proyectado = asegurar_utc(bloqueo_hasta) + timedelta(minutes=retraso_min)
    siguiente_utc = asegurar_utc(siguiente_salida)
    if bloqueo_proyectado <= siguiente_utc:
        return 0
    diff_seg = (bloqueo_proyectado - siguiente_utc).total_seconds()
    return math.ceil(diff_seg / 60)
