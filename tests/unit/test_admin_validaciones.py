from decimal import Decimal

import pytest

from app.core.errors import ErrorNegocio
from app.services.admin_validaciones import (
    normalizar_correo,
    normalizar_documento,
    normalizar_licencias,
    normalizar_nombre_usuario,
    validar_rangos_politica,
    validar_telefono_usuario,
    validar_valor_parametro,
)


def test_U01_normalizar_correo_documento_y_nombre():
    assert normalizar_correo("  Laura.Gomez@TransInter.CO  ") == "laura.gomez@transinter.co"
    assert normalizar_documento("  ab 123-45 ") == "AB123-45"
    assert normalizar_nombre_usuario("  Laura   María   Gómez  ") == "Laura María Gómez"

    with pytest.raises(ValueError):
        normalizar_correo("   ")
    with pytest.raises(ValueError):
        normalizar_documento("   ")
    with pytest.raises(ValueError):
        normalizar_nombre_usuario("A")


def test_U02_validar_telefono_opcional():
    assert validar_telefono_usuario(None) is None
    assert validar_telefono_usuario("   ") is None
    assert validar_telefono_usuario("  +57 (300) 123-4567 ") == "+57 (300) 123-4567"

    with pytest.raises(ValueError):
        validar_telefono_usuario("300abc1234")
    with pytest.raises(ValueError):
        validar_telefono_usuario("123456789012345678901")


def test_U03_validar_valor_parametro_entero():
    assert validar_valor_parametro("reserva_duracion_min", "entero", "15") == "15"
    assert validar_valor_parametro("reserva_duracion_min", "entero", " 020 ") == "20"

    for malo in ("0", "-1", "10.5", "abc"):
        with pytest.raises(ErrorNegocio) as exc:
            validar_valor_parametro("reserva_duracion_min", "entero", malo)
        assert exc.value.codigo == "PARAMETRO_VALOR_INVALIDO"


def test_U04_validar_valor_parametro_par16_conduccion():
    assert validar_valor_parametro("conduccion_max_horas_24h", "decimal", None) is None
    assert validar_valor_parametro("conduccion_max_horas_24h", "decimal", "10.5") == "10.5"
    assert validar_valor_parametro("conduccion_max_horas_24h", "decimal", "24") == "24"

    for malo in ("0", "-1", "24.5", "abc"):
        with pytest.raises(ErrorNegocio) as exc:
            validar_valor_parametro("conduccion_max_horas_24h", "decimal", malo)
        assert exc.value.codigo == "PARAMETRO_VALOR_INVALIDO"


def test_U05_validar_valor_parametro_requerido_y_cotas_par15_par05():
    for valor in (None, "", "   "):
        with pytest.raises(ErrorNegocio) as exc:
            validar_valor_parametro("reserva_duracion_min", "entero", valor)
        assert exc.value.codigo == "PARAMETRO_VALOR_REQUERIDO"

    for malo_par15 in ("7", "129"):
        with pytest.raises(ErrorNegocio) as exc:
            validar_valor_parametro("password_longitud_min", "entero", malo_par15)
        assert exc.value.codigo == "PARAMETRO_VALOR_INVALIDO"
    assert validar_valor_parametro("password_longitud_min", "entero", "8") == "8"
    assert validar_valor_parametro("password_longitud_min", "entero", "128") == "128"

    for malo_par05 in ("0", "51"):
        with pytest.raises(ErrorNegocio) as exc:
            validar_valor_parametro("compra_max_pasajeros", "entero", malo_par05)
        assert exc.value.codigo == "PARAMETRO_VALOR_INVALIDO"
    assert validar_valor_parametro("compra_max_pasajeros", "entero", "1") == "1"
    assert validar_valor_parametro("compra_max_pasajeros", "entero", "50") == "50"


def test_U06_normalizar_licencias():
    assert normalizar_licencias(" c2, c3 , c2 ") == "C2,C3"

    for mala in ("", "   ", "C2, @#", "C 2"):
        with pytest.raises(ErrorNegocio) as exc:
            normalizar_licencias(mala)
        assert exc.value.codigo == "PARAMETRO_VALOR_INVALIDO"


def test_U07_validar_rangos_politica_exige_rango_cero():
    with pytest.raises(ErrorNegocio) as exc:
        validar_rangos_politica([(1440, 90), (120, 50)])
    assert exc.value.codigo == "POLITICA_SIN_RANGO_CERO"

    resultado = validar_rangos_politica([(0, 0), (1440, 90), (120, 50)])
    assert resultado == [
        (1440, Decimal("90.00")),
        (120, Decimal("50.00")),
        (0, Decimal("0.00")),
    ]


def test_U08_validar_rangos_politica_rechaza_duplicados_y_negativos():
    with pytest.raises(ErrorNegocio) as exc_dup:
        validar_rangos_politica([(120, 50), (120, 60), (0, 0)])
    assert exc_dup.value.codigo == "POLITICA_RANGOS_DUPLICADOS"

    with pytest.raises(ErrorNegocio) as exc_neg:
        validar_rangos_politica([(-10, 0), (0, 0)])
    assert exc_neg.value.codigo == "VALIDACION"

    assert validar_rangos_politica([{"minutos_minimos": 0, "porcentaje": 10}]) == [
        (0, Decimal("10.00"))
    ]
    for rango_malo in ([(True, 0)], [(0, False)], [(0, "no_num")]):
        with pytest.raises(ErrorNegocio) as exc_tipo:
            validar_rangos_politica(rango_malo)
        assert exc_tipo.value.codigo == "VALIDACION"


def test_U09_validar_rangos_politica_rechaza_porcentaje_fuera_rango_y_mas_de_20():
    for pct in (-1, 101):
        with pytest.raises(ErrorNegocio) as exc_pct:
            validar_rangos_politica([(0, pct)])
        assert exc_pct.value.codigo == "VALIDACION"

    con_21 = [(i * 10, min(i * 4, 100)) for i in range(21)]
    with pytest.raises(ErrorNegocio) as exc_max:
        validar_rangos_politica(con_21)
    assert exc_max.value.codigo == "VALIDACION"


def test_U10_validar_rangos_politica_rechaza_porcentajes_decrecientes():
    with pytest.raises(ErrorNegocio) as exc:
        validar_rangos_politica([(1440, 40), (120, 60), (0, 0)])
    assert exc.value.codigo == "POLITICA_NO_MONOTONA"
