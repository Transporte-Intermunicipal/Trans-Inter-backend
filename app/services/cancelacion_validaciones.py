import io
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import segno

from app.services.viaje_validaciones import asegurar_utc, es_reprogramacion_mayor


def generar_qr_png(codigo: str) -> bytes:
    """Genera un PNG en memoria con el código único del tiquete (RN-TIQ-03)."""
    qr = segno.make(codigo, error="m")
    buffer = io.BytesIO()
    qr.save(buffer, kind="png", scale=6, border=2)
    return buffer.getvalue()


def evaluar_ventana_abordaje(
    salida_programada: datetime,
    ahora: datetime,
    ventana_min: int,
) -> bool:
    """Indica si el instante actual está dentro de [salida_programada - PAR-08, ...)."""
    inicio_ventana = asegurar_utc(salida_programada) - timedelta(minutes=ventana_min)
    return asegurar_utc(ahora) >= inicio_ventana


def calcular_valor_reembolso(
    precio: Decimal | int,
    porcentaje: Decimal | float,
) -> Decimal:
    """Calcula el valor entero en COP (ROUND_HALF_UP) sin exceder el precio del tiquete."""
    precio_dec = Decimal(precio)
    pct_dec = Decimal(str(porcentaje))
    if pct_dec <= 0:
        return Decimal(0)
    if pct_dec >= 100:
        return precio_dec.quantize(Decimal(1), rounding=ROUND_HALF_UP)
    calculado = (precio_dec * pct_dec / Decimal(100)).quantize(
        Decimal(1),
        rounding=ROUND_HALF_UP,
    )
    return min(calculado, precio_dec)


def es_elegible_reprogramacion(
    reprogramaciones: Sequence[tuple[datetime, datetime, datetime]],
    *,
    tiquete_creado_en: datetime,
    umbral_min: int,
) -> bool:
    """Verifica RN-CVE-05: reprogramación posterior al tiquete y desplazamiento >= PAR-18."""
    emision_utc = asegurar_utc(tiquete_creado_en)
    for creado_en, salida_anterior, salida_nueva in reprogramaciones:
        if asegurar_utc(creado_en) > emision_utc and es_reprogramacion_mayor(
            salida_anterior,
            salida_nueva,
            umbral_min,
        ):
            return True
    return False
