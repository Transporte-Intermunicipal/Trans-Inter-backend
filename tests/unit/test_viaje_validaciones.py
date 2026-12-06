from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.errors import ErrorNegocio
from app.services.viaje_validaciones import (
    calcular_bloqueo_hasta,
    calcular_retraso_min,
    es_reprogramacion_mayor,
    evaluar_en_riesgo,
    evaluar_venta_abierta,
    validar_horario_viaje,
    validar_horas_24h,
)


def test_U01_calcular_bloqueo_hasta_suma_par07():
    llegada = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    assert calcular_bloqueo_hasta(llegada, 30) == datetime(2026, 12, 10, 15, 30, tzinfo=UTC)
    assert calcular_bloqueo_hasta(llegada, 0) == llegada


def test_U02_validar_horas_24h_none_siempre_aprueba():
    base = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
    existentes = [(base, base + timedelta(hours=18))]
    assert validar_horas_24h(
        existentes,
        base + timedelta(hours=18),
        base + timedelta(hours=23),
        None,
    ) == Decimal(0)


def test_U03_validar_horas_24h_tope_exacto_10_y_rechaza_10_5():
    base = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
    existentes = [(base, base + timedelta(hours=6))]

    acumulado = validar_horas_24h(
        existentes,
        base + timedelta(hours=8),
        base + timedelta(hours=12),
        Decimal(10),
    )
    assert acumulado == Decimal("10.00")

    with pytest.raises(ErrorNegocio) as exc:
        validar_horas_24h(
            existentes,
            base + timedelta(hours=8),
            base + timedelta(hours=12, minutes=30),
            Decimal(10),
        )
    assert exc.value.codigo == "HORAS_CONDUCCION_EXCEDIDAS"
    assert exc.value.detalles["horas_acumuladas"] == 10.5


def test_U04_validar_horas_24h_solapamiento_parcial_borde_ventana():
    # Viaje previo de 00:00 a 08:00 (8 h) y segundo de 20:00 a 04:00 (+24 h = 8 h totales)
    # Ventana [00:00, 24:00]: toma 8 h del primero + 4 h parciales del segundo = 12 h
    base = datetime(2026, 12, 10, 0, 0, tzinfo=UTC)
    existentes = [(base, base + timedelta(hours=8))]

    with pytest.raises(ErrorNegocio) as exc:
        validar_horas_24h(
            existentes,
            base + timedelta(hours=20),
            base + timedelta(hours=28),
            Decimal(10),
        )
    assert exc.value.codigo == "HORAS_CONDUCCION_EXCEDIDAS"
    assert exc.value.detalles["horas_acumuladas"] == 12.0

    # Con candidato 22:00 a 04:00 día siguiente (solo 2 h dentro de [00:00, 24:00]): 8 + 2 = 10 h
    ok = validar_horas_24h(
        existentes,
        base + timedelta(hours=22),
        base + timedelta(hours=28),
        Decimal(10),
    )
    assert ok == Decimal("10.00")


def test_U05_calcular_retraso_min_antes_o_con_salida_real():
    salida_prog = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert calcular_retraso_min(
        salida_prog,
        None,
        salida_prog - timedelta(minutes=10),
    ) == 0
    assert calcular_retraso_min(
        salida_prog,
        salida_prog - timedelta(minutes=5),
        salida_prog + timedelta(minutes=30),
    ) == 0
    assert calcular_retraso_min(
        salida_prog,
        salida_prog + timedelta(minutes=17),
        salida_prog + timedelta(minutes=30),
    ) == 17


def test_U06_calcular_retraso_min_sin_salida_real_usa_ahora():
    salida_prog = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    ahora = salida_prog + timedelta(minutes=23, seconds=40)
    assert calcular_retraso_min(salida_prog, None, ahora) == 23


def test_U07_evaluar_en_riesgo_semiabierto():
    bloqueo = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    siguiente = datetime(2026, 12, 10, 15, 20, tzinfo=UTC)

    # Coincide exacto con siguiente salida (semiabierto): false
    assert evaluar_en_riesgo("en_curso", bloqueo, 20, siguiente) is False
    # Invade 1 minuto la siguiente salida: true
    assert evaluar_en_riesgo("en_curso", bloqueo, 21, siguiente) is True
    # Estado finalizado o cancelado nunca está en riesgo
    assert evaluar_en_riesgo("finalizado", bloqueo, 30, siguiente) is False


def test_U08_es_reprogramacion_mayor_par18():
    salida = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert es_reprogramacion_mayor(salida, salida + timedelta(minutes=29), 30) is False
    assert es_reprogramacion_mayor(salida, salida + timedelta(minutes=30), 30) is True
    assert es_reprogramacion_mayor(salida, salida - timedelta(minutes=30), 30) is True


def test_U09_evaluar_venta_abierta_ventana_y_estado():
    ahora = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert evaluar_venta_abierta("programado", ahora + timedelta(minutes=30), ahora, 30, 7) is True
    assert evaluar_venta_abierta("programado", ahora + timedelta(days=7), ahora, 30, 7) is True
    assert evaluar_venta_abierta("programado", ahora + timedelta(minutes=29), ahora, 30, 7) is False
    assert evaluar_venta_abierta("programado", ahora + timedelta(days=7, seconds=1), ahora, 30, 7) is False
    assert evaluar_venta_abierta("en_curso", ahora + timedelta(hours=2), ahora, 30, 7) is False


def test_U10_validar_horario_viaje_zona_pasado_y_llegada():
    ahora = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    with pytest.raises(ErrorNegocio) as exc_naive:
        validar_horario_viaje(
            datetime(2026, 12, 10, 14, 0),
            None,
            ahora=ahora,
            duracion_estimada_min=60,
        )
    assert exc_naive.value.codigo == "HORARIO_INVALIDO"

    with pytest.raises(ErrorNegocio) as exc_pasado:
        validar_horario_viaje(
            ahora - timedelta(minutes=1),
            None,
            ahora=ahora,
            duracion_estimada_min=60,
        )
    assert exc_pasado.value.codigo == "HORARIO_INVALIDO"

    with pytest.raises(ErrorNegocio) as exc_llegada:
        validar_horario_viaje(
            ahora + timedelta(hours=2),
            ahora + timedelta(hours=2),
            ahora=ahora,
        )
    assert exc_llegada.value.codigo == "HORARIO_INVALIDO"
