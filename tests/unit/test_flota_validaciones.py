from datetime import UTC, date, datetime

import pytest

from app.services.flota_validaciones import (
    categoria_habilitada,
    documento_vigente,
    estado_documento,
    generar_sillas,
    normalizar_documento_conductor,
    normalizar_licencia,
    normalizar_placa,
    normalizar_telefono,
    parsear_categorias,
    validar_placa,
)
from app.utils.fechas import fijar_reloj, hoy_bogota


def test_U01_normalizar_placa():
    assert normalizar_placa("abc 123") == "ABC123"
    assert normalizar_placa("  ABC-123  ") == "ABC123"


def test_U02_validar_placa_rechaza_longitud_y_simbolos():
    for mala in ("AB12", "ABCDEFGHIJK", "ABC@12", "AB 1!"):
        with pytest.raises(ValueError):
            validar_placa(mala)
    assert validar_placa("ab-123") == "AB123"


def test_U03_parsear_categorias():
    assert parsear_categorias("C2, c3 ") == {"C2", "C3"}
    assert parsear_categorias("") == set()
    assert parsear_categorias(None) == set()


def test_U04_categoria_habilitada_case_insensitive():
    assert categoria_habilitada("c2", {"C2", "C3"}) is True
    assert categoria_habilitada(" C3 ", {"C2", "C3"}) is True
    assert categoria_habilitada("B1", {"C2", "C3"}) is False


def test_U05_documento_vigente_borde_dia_exacto():
    assert documento_vigente(date(2026, 12, 10), date(2026, 12, 10)) is True
    assert documento_vigente(date(2026, 12, 9), date(2026, 12, 10)) is False


def test_U06_estado_documento_con_par17():
    hoy = date(2026, 12, 3)
    assert estado_documento(date(2027, 1, 3), hoy, 30) == ("vigente", 31)
    assert estado_documento(date(2027, 1, 2), hoy, 30) == ("por_vencer", 30)
    assert estado_documento(date(2026, 12, 3), hoy, 30) == ("por_vencer", 0)
    assert estado_documento(date(2026, 12, 2), hoy, 30) == ("vencido", -1)
    assert estado_documento(None, hoy, 30) == ("sin_registro", None)


def test_U07_generar_sillas_validas_y_errores():
    sillas = generar_sillas(40)
    assert len(sillas) == 40
    assert sillas[0] == {"numero": "1", "tipo": "estandar"}
    assert sillas[-1] == {"numero": "40", "tipo": "estandar"}

    for cap in (0, 101, -1, True):
        with pytest.raises(ValueError):
            generar_sillas(cap)


def test_U08_normalizacion_datos_conductor():
    assert normalizar_documento_conductor(" 1098 765 432 ") == "1098765432"
    assert normalizar_licencia(" lic - 55 44 ") == "LIC-5544"
    assert normalizar_telefono(" +57  300-123 4567 ") == "+57 300-123 4567"
    assert normalizar_telefono(None) is None
    with pytest.raises(ValueError):
        normalizar_telefono("300ABC1234")


def test_U09_hoy_bogota_cruce_fin_de_anio():
    # 04:30 UTC del 1 de enero equivale a 23:30 del 31 de diciembre en Bogotá
    fijar_reloj(lambda: datetime(2027, 1, 1, 4, 30, tzinfo=UTC))
    try:
        assert hoy_bogota() == date(2026, 12, 31)
    finally:
        fijar_reloj(None)


def test_U10_validacion_vencimiento_licencia_acepta_hoy_rechaza_ayer():
    hoy = date(2026, 12, 3)
    assert documento_vigente(date(2026, 12, 3), hoy) is True
    assert documento_vigente(date(2026, 12, 2), hoy) is False
