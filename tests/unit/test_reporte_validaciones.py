from datetime import UTC, date, datetime, timedelta

import pytest

from app.core.errors import ErrorNegocio
from app.services.reporte_validaciones import (
    calcular_ocupacion_pct,
    calcular_solapamiento_proyectado_min,
    es_viaje_a_tiempo,
    rango_fechas_bogota_utc,
    validar_rango_fechas,
)


def test_U01_validar_rango_fechas_acepta_mismo_dia_y_hasta_366_dias():
    desde = date(2024, 1, 1)
    assert validar_rango_fechas(desde, desde) == (desde, desde)

    # Año bisiesto completo: 366 días calendario inclusivos
    hasta_366 = date(2024, 12, 31)
    assert validar_rango_fechas(desde, hasta_366) == (desde, hasta_366)


def test_U02_validar_rango_fechas_rechaza_invertido_y_mas_de_366_dias():
    with pytest.raises(ErrorNegocio) as exc_inv:
        validar_rango_fechas(date(2026, 12, 10), date(2026, 12, 5))
    assert exc_inv.value.status == 422
    assert exc_inv.value.codigo == "RANGO_FECHAS_INVALIDO"

    # 367 días inclusivos: 2024-01-01 .. 2025-01-01
    with pytest.raises(ErrorNegocio) as exc_largo:
        validar_rango_fechas(date(2024, 1, 1), date(2025, 1, 1))
    assert exc_largo.value.status == 422
    assert exc_largo.value.codigo == "RANGO_FECHAS_INVALIDO"


def test_U03_rango_fechas_bogota_utc_convierte_semiabierto():
    inicio, fin = rango_fechas_bogota_utc(date(2026, 12, 1), date(2026, 12, 5))
    assert inicio == datetime(2026, 12, 1, 5, 0, tzinfo=UTC)
    assert fin == datetime(2026, 12, 6, 5, 0, tzinfo=UTC)


def test_U04_calcular_ocupacion_pct_casos_borde_y_redondeo():
    assert calcular_ocupacion_pct(0, 40) == 0.0
    assert calcular_ocupacion_pct(40, 40) == 100.0
    assert calcular_ocupacion_pct(1, 3) == 33.33
    assert calcular_ocupacion_pct(0, 0) == 0.0


def test_U05_clasificacion_puntualidad_umbral_5_min():
    assert es_viaje_a_tiempo(0) is True
    assert es_viaje_a_tiempo(5) is True
    assert es_viaje_a_tiempo(6) is False


def test_U06_solapamiento_proyectado_borde_h10_y_riesgo():
    bloqueo = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
    siguiente_exacta = bloqueo + timedelta(minutes=30)
    assert calcular_solapamiento_proyectado_min(bloqueo, 30, siguiente_exacta) == 0

    siguiente_antes = bloqueo + timedelta(minutes=29)
    assert calcular_solapamiento_proyectado_min(bloqueo, 30, siguiente_antes) == 1
