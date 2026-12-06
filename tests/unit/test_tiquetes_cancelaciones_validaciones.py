from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.schemas.tiquetes_reembolsos import AbordajeIn, ResolverReembolsoIn
from app.services.cancelacion_validaciones import (
    calcular_valor_reembolso,
    es_elegible_reprogramacion,
    evaluar_ventana_abordaje,
    generar_qr_png,
)


def test_U01_generacion_qr_devuelve_png_valido():
    png = generar_qr_png("TIQ-ABC123XYZ")
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png) > 100


def test_U02_ventana_abordaje_borde_exacto_par08():
    salida = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    assert evaluar_ventana_abordaje(salida, salida - timedelta(minutes=60), 60) is True
    assert (
        evaluar_ventana_abordaje(salida, salida - timedelta(minutes=60, seconds=1), 60)
        is False
    )


def test_U03_calcular_valor_reembolso_redondeo_round_half_up_y_tope():
    # 50001 * 50% = 25000.5 -> ROUND_HALF_UP = 25001
    assert calcular_valor_reembolso(Decimal(50001), Decimal(50)) == Decimal(25001)
    assert calcular_valor_reembolso(Decimal(50000), Decimal(90)) == Decimal(45000)
    assert calcular_valor_reembolso(Decimal(50000), Decimal(150)) == Decimal(50000)


def test_U04_calcular_valor_reembolso_cero_y_cien_por_ciento():
    assert calcular_valor_reembolso(Decimal(45000), Decimal(0)) == Decimal(0)
    assert calcular_valor_reembolso(Decimal(45000), Decimal(100)) == Decimal(45000)


def test_U05_elegibilidad_reprogramacion_posterior_y_mayor_igual_par18():
    emision = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    salida_ant = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
    salida_nueva = salida_ant + timedelta(minutes=30)
    assert (
        es_elegible_reprogramacion(
            [(emision + timedelta(minutes=5), salida_ant, salida_nueva)],
            tiquete_creado_en=emision,
            umbral_min=30,
        )
        is True
    )


def test_U06_reprogramacion_anterior_a_emision_o_menor_par18_es_estandar():
    emision = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    salida_ant = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)
    assert (
        es_elegible_reprogramacion(
            [(emision - timedelta(minutes=1), salida_ant, salida_ant + timedelta(hours=2))],
            tiquete_creado_en=emision,
            umbral_min=30,
        )
        is False
    )
    assert (
        es_elegible_reprogramacion(
            [(emision + timedelta(minutes=5), salida_ant, salida_ant + timedelta(minutes=29))],
            tiquete_creado_en=emision,
            umbral_min=30,
        )
        is False
    )


def test_U07_resolver_reembolso_in_valida_acciones_observacion_y_extra():
    ok = ResolverReembolsoIn(accion="aprobar", observacion="  Transferencia   confirmada ")
    assert ok.accion == "aprobar"
    assert ok.observacion == "Transferencia confirmada"

    with pytest.raises(ValidationError):
        ResolverReembolsoIn(accion="pendiente", observacion="Motivo válido")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ResolverReembolsoIn(accion="anular", observacion="")
    with pytest.raises(ValidationError):
        ResolverReembolsoIn(accion="anular", observacion="Válida", extra_campo="x")  # type: ignore[call-arg]


def test_U08_abordaje_in_recorta_espacios_y_rechaza_vacio():
    ok = AbordajeIn(codigo="  TIQ-1234  ")
    assert ok.codigo == "TIQ-1234"
    with pytest.raises(ValidationError):
        AbordajeIn(codigo="   ")
