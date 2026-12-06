import logging
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.core.errors import TI_MENSAJES, ErrorNegocio, traducir_error_db
from app.db.transacciones import ejecutar_transaccion
from app.schemas.consulta import SillaMapaOut
from app.services.consulta_viajes_service import (
    calcular_hora_estimada_paso,
    clave_orden_silla,
    venta_abierta_publica,
)
from app.utils.fechas import rango_dia_bogota_utc


def _fake_dbapi_error(sqlstate: str, constraint: str | None = None) -> DBAPIError:
    orig = SimpleNamespace(
        sqlstate=sqlstate,
        diag=SimpleNamespace(constraint_name=constraint),
    )
    return DBAPIError("SELECT 1", {}, orig)  # type: ignore[arg-type]


def test_U01_rango_dia_bogota_utc():
    inicio, fin = rango_dia_bogota_utc(date(2026, 12, 5))
    assert inicio == datetime(2026, 12, 5, 5, 0, tzinfo=UTC)
    assert fin == datetime(2026, 12, 6, 5, 0, tzinfo=UTC)


def test_U02_calcular_hora_estimada_paso_utc():
    salida = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    assert calcular_hora_estimada_paso(salida, 55) == datetime(
        2026, 12, 5, 13, 55, tzinfo=UTC
    )


def test_U03_orden_numerico_natural_sillas():
    desordenadas = ["10", "2", "11", "1", "A1"]
    assert sorted(desordenadas, key=clave_orden_silla) == [
        "1",
        "2",
        "10",
        "11",
        "A1",
    ]


def test_U04_ventana_venta_abierta_limites():
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    assert venta_abierta_publica("programado", ahora + timedelta(minutes=30), ahora, 30, 7) is False
    assert (
        venta_abierta_publica(
            "programado",
            ahora + timedelta(minutes=30, seconds=1),
            ahora,
            30,
            7,
        )
        is True
    )
    assert venta_abierta_publica("programado", ahora + timedelta(days=7), ahora, 30, 7) is True
    assert (
        venta_abierta_publica(
            "programado",
            ahora + timedelta(days=7, seconds=1),
            ahora,
            30,
            7,
        )
        is False
    )


def test_U05_silla_mapa_out_no_admite_campos_pasajero():
    assert set(SillaMapaOut.model_fields.keys()) == {"id", "numero", "tipo", "estado"}
    with pytest.raises(ValidationError):
        SillaMapaOut(
            id=1,
            numero="1",
            tipo="estandar",
            estado="ocupada",
            pasajero_nombre="Secreto",  # type: ignore[call-arg]
        )


@pytest.mark.parametrize(
    ("restriccion", "codigo_esperado"),
    [
        ("uq_detalle_reserva_silla_activa", "SILLA_NO_DISPONIBLE"),
        ("uq_tiquete_documento_viaje_vigente", "PASAJERO_YA_TIENE_TIQUETE"),
        ("uq_pago_compra_pendiente", "PAGO_EN_CURSO"),
        ("uq_ruta_origen_destino_activa", "RUTA_DUPLICADA"),
        ("uq_viaje_bus_en_curso", "BUS_EN_OTRO_VIAJE"),
        ("uq_viaje_conductor_en_curso", "CONDUCTOR_EN_OTRO_VIAJE"),
    ],
)
def test_U06_traducir_error_db_23505_por_restriccion(restriccion, codigo_esperado):
    err = traducir_error_db(_fake_dbapi_error("23505", restriccion))
    assert isinstance(err, ErrorNegocio)
    assert err.status == 409
    assert err.codigo == codigo_esperado

    generico = traducir_error_db(_fake_dbapi_error("23505", "uq_desconocida"))
    assert generico.status == 409
    assert generico.codigo == "CONFLICTO_UNICIDAD"


def test_U07_traducir_error_db_23P01_bus_y_conductor():
    err_bus = traducir_error_db(_fake_dbapi_error("23P01", "ex_viaje_bus_sin_cruce"))
    assert err_bus.status == 409
    assert err_bus.codigo == "CRUCE_HORARIO_BUS"

    err_cond = traducir_error_db(_fake_dbapi_error("23P01", "ex_viaje_conductor_sin_cruce"))
    assert err_cond.status == 409
    assert err_cond.codigo == "CRUCE_HORARIO_CONDUCTOR"


def test_U08_traducir_error_db_23514_23503_y_55P03():
    err_check = traducir_error_db(_fake_dbapi_error("23514", "ck_ruta_precio"))
    assert err_check.status == 422
    assert err_check.codigo == "VALIDACION"

    err_fk = traducir_error_db(_fake_dbapi_error("23503", "fk_viaje_ruta_id"))
    assert err_fk.status == 422
    assert err_fk.codigo == "REFERENCIA_INVALIDA"

    err_lock = traducir_error_db(_fake_dbapi_error("55P03"))
    assert err_lock.status == 503
    assert err_lock.codigo == "BLOQUEO_AGOTADO"

    err_otro = traducir_error_db(_fake_dbapi_error("XX000"))
    assert err_otro.status == 500
    assert err_otro.codigo == "ERROR_INTERNO_BD"


def test_U09_traducir_error_db_ti001_ti021_a_500_y_log_error(caplog):
    with caplog.at_level(logging.ERROR):
        for i in range(1, 22):
            codigo_ti = f"TI{i:03d}"
            assert codigo_ti in TI_MENSAJES
            err = traducir_error_db(_fake_dbapi_error(codigo_ti))
            if codigo_ti == "TI014":
                assert err.status == 409
                assert err.codigo == "REEMBOLSO_SUPERA_COBRADO"
            else:
                assert err.status == 500
                assert err.codigo == "ERROR_INTERNO_BD"
                assert err.detalles == {"sqlstate": codigo_ti}
    assert len(caplog.records) == 20


def test_U10_ejecutar_transaccion_reintenta_3_veces_y_propaga_en_3er_fallo():
    intentos = 0

    class _FakeSession:
        def execute(self, *_args, **_kwargs):
            return None

        def commit(self):
            return None

        def rollback(self):
            return None

        def close(self):
            return None

    def fn(_db):
        nonlocal intentos
        intentos += 1
        raise _fake_dbapi_error("40P01")

    with pytest.raises(ErrorNegocio) as exc:
        ejecutar_transaccion(
            _FakeSession,  # type: ignore[arg-type]
            fn,
            backoff_segundos=(0.0, 0.0, 0.0),
        )
    assert intentos == 3
    assert exc.value.status == 503
    assert exc.value.codigo == "CONFLICTO_CONCURRENCIA"

    with pytest.raises(ValueError):
        ejecutar_transaccion(_FakeSession, fn, lock_timeout_ms=0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ejecutar_transaccion(_FakeSession, fn, max_reintentos=0)  # type: ignore[arg-type]

    def fn_negocio(_db):
        raise ErrorNegocio(codigo="PROPIO", detail="Error de negocio", status=400)

    with pytest.raises(ErrorNegocio) as exc_neg:
        ejecutar_transaccion(_FakeSession, fn_negocio)  # type: ignore[arg-type]
    assert exc_neg.value.codigo == "PROPIO"
