from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.errors import ErrorNegocio
from app.schemas.reservas import PasajeroReservaIn, ReservaIn
from app.services.reserva_validaciones import (
    calcular_fecha_expiracion_reserva,
    calcular_segundos_restantes,
    calcular_total_reserva,
    normalizar_documento_pasajero,
    normalizar_nombre_pasajero,
    validar_cantidad_pasajeros,
    validar_unicidad_en_solicitud,
)


def test_U01_normalizar_nombre_y_documento_pasajero():
    assert normalizar_nombre_pasajero("  Ana   María   Torres ") == "Ana María Torres"
    assert normalizar_documento_pasajero("  ab 1098-111  ") == "AB1098-111"

    with pytest.raises(ValueError):
        normalizar_nombre_pasajero("A")
    with pytest.raises(ValueError):
        normalizar_documento_pasajero("12")


def test_U02_acepta_5_tipos_documento_y_rechaza_otros():
    for tipo in ("CC", "TI", "CE", "PAS", "RC"):
        p = PasajeroReservaIn(
            silla_viaje_id=1,
            pasajero_nombre="Ana Torres",
            pasajero_tipo_documento=tipo,  # type: ignore[arg-type]
            pasajero_numero_documento="123456",
        )
        assert p.pasajero_tipo_documento == tipo

    with pytest.raises(ValidationError):
        PasajeroReservaIn(
            silla_viaje_id=1,
            pasajero_nombre="Ana Torres",
            pasajero_tipo_documento="NIT",  # type: ignore[arg-type]
            pasajero_numero_documento="123456",
        )


def test_U03_rechaza_lista_vacia_y_mas_de_par05():
    for cantidad in (0, 6):
        with pytest.raises(ErrorNegocio) as exc:
            validar_cantidad_pasajeros(cantidad, 5)
        assert exc.value.status == 422
        assert exc.value.codigo == "MAXIMO_PASAJEROS_EXCEDIDO"
        assert exc.value.detalles == {"maximo": 5, "recibidos": cantidad}

    validar_cantidad_pasajeros(5, 5)


def test_U04_rechaza_silla_viaje_id_repetida_en_solicitud():
    p1 = PasajeroReservaIn(
        silla_viaje_id=10,
        pasajero_nombre="Pasajero Uno",
        pasajero_tipo_documento="CC",
        pasajero_numero_documento="1001",
    )
    p2 = PasajeroReservaIn(
        silla_viaje_id=10,
        pasajero_nombre="Pasajero Dos",
        pasajero_tipo_documento="CC",
        pasajero_numero_documento="1002",
    )
    with pytest.raises(ErrorNegocio) as exc:
        validar_unicidad_en_solicitud([p1, p2])
    assert exc.value.status == 422
    assert exc.value.codigo == "SILLA_INVALIDA"


def test_U05_rechaza_documento_repetido_en_solicitud():
    p1 = PasajeroReservaIn(
        silla_viaje_id=10,
        pasajero_nombre="Pasajero Uno",
        pasajero_tipo_documento="CC",
        pasajero_numero_documento="1001",
    )
    p2 = PasajeroReservaIn(
        silla_viaje_id=11,
        pasajero_nombre="Pasajero Clon",
        pasajero_tipo_documento="CC",
        pasajero_numero_documento="1001",
    )
    with pytest.raises(ErrorNegocio) as exc:
        validar_unicidad_en_solicitud([p1, p2])
    assert exc.value.status == 422
    assert exc.value.codigo == "DOCUMENTO_DUPLICADO_EN_RESERVA"


def test_U06_fecha_expiracion_y_segundos_restantes():
    creado = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    exp = calcular_fecha_expiracion_reserva(creado, 10)
    assert exp == datetime(2026, 12, 5, 10, 10, tzinfo=UTC)
    assert calcular_segundos_restantes(exp, creado + timedelta(seconds=2)) == 598
    assert calcular_segundos_restantes(exp, exp + timedelta(seconds=30)) == 0


def test_U07_total_entero_exacto_sin_decimales():
    total = calcular_total_reserva(Decimal("25000.00"), 3)
    assert isinstance(total, int)
    assert total == 75000


def test_U08_schemas_extra_forbid():
    with pytest.raises(ValidationError):
        PasajeroReservaIn(
            silla_viaje_id=1,
            pasajero_nombre="Ana Torres",
            pasajero_tipo_documento="CC",
            pasajero_numero_documento="123456",
            campo_extra="no",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        ReservaIn(
            viaje_id=1,
            pasajeros=[],
            otro="no",  # type: ignore[call-arg]
        )
