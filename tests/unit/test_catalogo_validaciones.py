import pytest

from app.core.errors import ErrorNegocio
from app.services.catalogo_validaciones import (
    duracion_minima_para_paradas,
    normalizar_texto,
    validar_paradas,
)


def _parada(
    *,
    tipo: str = "descanso",
    nombre: str = "Parada intermedia",
    terminal_id: int | None = None,
    minutos_desde_origen: int = 60,
) -> dict:
    return {
        "tipo": tipo,
        "nombre": nombre,
        "terminal_id": terminal_id,
        "minutos_desde_origen": minutos_desde_origen,
    }


def test_V01_lista_paradas_vacia_es_valida():
    validar_paradas(
        [],
        duracion_ruta_min=180,
        parada_duracion_min=20,
        terminal_origen_id=1,
        terminal_destino_id=2,
        terminales_por_id={},
    )


def test_V02_lista_valida_dos_paradas_pasa():
    paradas = [
        _parada(tipo="planilla", nombre="Terminal Intermedia", terminal_id=3, minutos_desde_origen=60),
        _parada(tipo="descanso", nombre="Restaurante Km 80", terminal_id=None, minutos_desde_origen=120),
    ]
    validar_paradas(
        paradas,
        duracion_ruta_min=180,
        parada_duracion_min=20,
        terminal_origen_id=1,
        terminal_destino_id=2,
        terminales_por_id={3: "activa"},
    )


def test_V03_minutos_que_no_crecen_falla():
    paradas = [
        _parada(minutos_desde_origen=100),
        _parada(minutos_desde_origen=90),
    ]
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            paradas,
            duracion_ruta_min=300,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={},
        )
    assert exc.value.codigo == "PARADAS_INVALIDAS"
    assert exc.value.detalles[0]["posicion"] == 2
    assert exc.value.detalles[0]["motivo"] == "SEPARACION_INSUFICIENTE"


def test_V04_separacion_exacta_par20_falla_y_mas_uno_pasa():
    paradas_fallan = [
        _parada(minutos_desde_origen=60),
        _parada(minutos_desde_origen=80),
    ]
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            paradas_fallan,
            duracion_ruta_min=200,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={},
        )
    assert exc.value.detalles[0]["motivo"] == "SEPARACION_INSUFICIENTE"

    paradas_pasan = [
        _parada(minutos_desde_origen=60),
        _parada(minutos_desde_origen=81),
    ]
    validar_paradas(
        paradas_pasan,
        duracion_ruta_min=200,
        parada_duracion_min=20,
        terminal_origen_id=1,
        terminal_destino_id=2,
        terminales_por_id={},
    )


def test_V05_primera_parada_con_minutos_no_positivos_falla():
    for minutos in (0, -10):
        with pytest.raises(ErrorNegocio) as exc:
            validar_paradas(
                [_parada(minutos_desde_origen=minutos)],
                duracion_ruta_min=180,
                parada_duracion_min=20,
                terminal_origen_id=1,
                terminal_destino_id=2,
                terminales_por_id={},
            )
        assert exc.value.detalles[0]["motivo"] == "MINUTOS_INVALIDOS"


def test_V06_ultima_parada_mas_par20_borde_duracion():
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            [_parada(minutos_desde_origen=160)],
            duracion_ruta_min=180,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={},
        )
    assert exc.value.detalles[0]["motivo"] == "EXCEDE_DURACION"

    validar_paradas(
        [_parada(minutos_desde_origen=159)],
        duracion_ruta_min=180,
        parada_duracion_min=20,
        terminal_origen_id=1,
        terminal_destino_id=2,
        terminales_por_id={},
    )


def test_V07_tipo_invalido_falla():
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            [_parada(tipo="comida")],
            duracion_ruta_min=180,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={},
        )
    assert exc.value.detalles[0]["motivo"] == "TIPO_INVALIDO"


def test_V08_terminal_igual_a_origen_o_destino_falla():
    for terminal_id in (1, 2):
        with pytest.raises(ErrorNegocio) as exc:
            validar_paradas(
                [_parada(terminal_id=terminal_id)],
                duracion_ruta_min=180,
                parada_duracion_min=20,
                terminal_origen_id=1,
                terminal_destino_id=2,
                terminales_por_id={1: "activa", 2: "activa"},
            )
        assert exc.value.detalles[0]["motivo"] == "TERMINAL_ES_ORIGEN_O_DESTINO"


def test_V09_terminal_inactiva_falla():
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            [_parada(terminal_id=3)],
            duracion_ruta_min=180,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={3: "inactiva"},
        )
    assert exc.value.detalles[0]["motivo"] == "TERMINAL_INACTIVA"


def test_V10_duracion_minima_para_paradas():
    paradas = [
        _parada(minutos_desde_origen=60),
        _parada(minutos_desde_origen=300),
    ]
    assert duracion_minima_para_paradas(paradas, 20) == 321
    assert duracion_minima_para_paradas([], 20) == 1


def test_V11_normalizar_texto_colapsa_espacios():
    assert normalizar_texto("  Terminal   Central\t Norte \n ") == "Terminal Central Norte"
    assert normalizar_texto("   ") == ""


def test_V12_mas_de_50_paradas_falla():
    paradas = [
        _parada(minutos_desde_origen=i * 30, nombre=f"Parada {i}")
        for i in range(1, 52)
    ]
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            paradas,
            duracion_ruta_min=5000,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={},
        )
    assert exc.value.codigo == "PARADAS_INVALIDAS"
    assert any(d["motivo"] == "MAXIMO_PARADAS_EXCEDIDO" for d in exc.value.detalles)


def test_V13_misma_terminal_en_dos_paradas_falla():
    paradas = [
        _parada(terminal_id=3, minutos_desde_origen=50),
        _parada(terminal_id=3, minutos_desde_origen=100),
    ]
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            paradas,
            duracion_ruta_min=200,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={3: "activa"},
        )
    assert any(
        d["posicion"] == 2 and d["motivo"] == "TERMINAL_REPETIDA"
        for d in exc.value.detalles
    )


def test_V14_nombre_vacio_tras_normalizar_falla():
    with pytest.raises(ErrorNegocio) as exc:
        validar_paradas(
            [_parada(nombre="   \t\n  ")],
            duracion_ruta_min=180,
            parada_duracion_min=20,
            terminal_origen_id=1,
            terminal_destino_id=2,
            terminales_por_id={},
        )
    assert exc.value.detalles[0]["motivo"] == "NOMBRE_VACIO"
