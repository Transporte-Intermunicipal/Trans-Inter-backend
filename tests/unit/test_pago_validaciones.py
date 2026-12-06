from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.config import get_settings
from app.gateways import PasarelaSimulador, ResultadoConsultaPago, obtener_pasarela
from app.schemas.pagos import IniciarPagoIn, WebhookPasarelaIn
from app.services.pago_validaciones import (
    calcular_expiracion_pago,
    generar_codigo_tiquete,
    monto_es_consistente,
    sanitizar_respuesta_pasarela,
)


def test_U01_calcular_expiracion_pago_toma_el_menor_entre_gracia_y_espera():
    creado = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)

    # Caso 1: reserva vence en 2 min (+10 min gracia = 10:12) > creado + 10 min espera (10:10) -> 10:10
    exp_res_cerca = creado + timedelta(minutes=2)
    assert calcular_expiracion_pago(
        creado,
        exp_res_cerca,
        gracia_min=10,
        espera_max_min=10,
    ) == datetime(2026, 12, 5, 10, 10, tzinfo=UTC)

    # Caso 2: reserva vence en 1 min (+5 min gracia = 10:06) < creado + 10 min espera (10:10) -> 10:06
    exp_res_inminente = creado + timedelta(minutes=1)
    assert calcular_expiracion_pago(
        creado,
        exp_res_inminente,
        gracia_min=5,
        espera_max_min=10,
    ) == datetime(2026, 12, 5, 10, 6, tzinfo=UTC)


def test_U02_sanitizar_respuesta_pasarela_elimina_claves_sensibles_recursivamente():
    crudo = {
        "referencia_externa": "SIM-1",
        "estado": "aprobado",
        "card_number": "4111111111111111",
        "cvv": "123",
        "detalle": {
            "pan": "4111********1111",
            "numero_tarjeta": "4111111111111111",
            "banco": "Bancolombia",
        },
        "items": [
            {"token_tarjeta": "tok_123", "cvc": "999", "metodo": "pse"},
        ],
    }

    limpio = sanitizar_respuesta_pasarela(crudo)
    assert limpio["referencia_externa"] == "SIM-1"
    assert limpio["estado"] == "aprobado"
    assert "card_number" not in limpio
    assert "cvv" not in limpio
    assert limpio["detalle"] == {"banco": "Bancolombia"}
    assert limpio["items"] == [{"metodo": "pse"}]


def test_U03_generar_codigo_tiquete_unicos_longitud_menor_igual_40():
    codigos = {generar_codigo_tiquete() for _ in range(200)}
    assert len(codigos) == 200
    assert all(16 <= len(c) <= 40 for c in codigos)


def test_U04_simulador_verificar_firma_webhook():
    pasarela = PasarelaSimulador("secreto-super-seguro")
    payload = b'{"referencia_externa":"SIM-1","estado":"aprobado","monto_pasarela":50000}'
    firma = pasarela.firmar_webhook(payload)

    assert firma.startswith("sha256=")
    assert pasarela.verificar_firma_webhook(payload, firma) is True
    assert pasarela.verificar_firma_webhook(payload, None) is False
    assert pasarela.verificar_firma_webhook(payload, "") is False
    assert pasarela.verificar_firma_webhook(payload, firma[:-1] + ("0" if firma[-1] != "0" else "1")) is False
    assert pasarela.verificar_firma_webhook(b"{}", firma) is False


def test_U05_iniciar_pago_in_solo_tarjeta_y_pse_con_extra_forbid():
    assert IniciarPagoIn(metodo="tarjeta").metodo == "tarjeta"
    assert IniciarPagoIn(metodo="pse").metodo == "pse"

    with pytest.raises(ValidationError):
        IniciarPagoIn(metodo="efectivo")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        IniciarPagoIn(metodo="pse", cuota=1)  # type: ignore[call-arg]


def test_U06_webhook_pasarela_in_valida_monto_positivo_y_estado():
    valido = WebhookPasarelaIn(
        referencia_externa="SIM-20261205-ABC",
        estado="aprobado",
        monto_pasarela=Decimal(50000),
    )
    assert valido.monto_pasarela == Decimal(50000)

    with pytest.raises(ValidationError):
        WebhookPasarelaIn(
            referencia_externa="SIM-1",
            estado="aprobado",
            monto_pasarela=Decimal(0),
        )

    with pytest.raises(ValidationError):
        WebhookPasarelaIn(
            referencia_externa="SIM-1",
            estado="pendiente",  # type: ignore[arg-type]
            monto_pasarela=Decimal(50000),
        )


def test_U07_monto_es_consistente_compara_con_centavos():
    assert monto_es_consistente(Decimal("50000.00"), Decimal(50000)) is True
    assert monto_es_consistente(50000, Decimal("50000.00")) is True
    assert monto_es_consistente(Decimal("50000.01"), Decimal(50000)) is False
    assert monto_es_consistente(Decimal("49999.99"), Decimal(50000)) is False


def test_U08_obtener_pasarela_instancia_simulador_y_rechaza_desconocido(monkeypatch):
    monkeypatch.setenv("PASARELA_PROVIDER", "simulador")
    monkeypatch.setenv("PASARELA_WEBHOOK_SECRET", "clave-test")
    get_settings.cache_clear()
    try:
        gw = obtener_pasarela()
        assert isinstance(gw, PasarelaSimulador)
        assert gw.consultar_pago("NO-REG").estado == "no_aprobado"
        gw.registrar_estado(
            "SIM-X",
            ResultadoConsultaPago(referencia_externa="SIM-X", estado="aprobado", monto_pasarela=Decimal(1000)),
        )
        assert gw.consultar_pago("SIM-X").estado == "aprobado"
        rem = gw.solicitar_reembolso(referencia_pago="SIM-X", valor=1000, motivo="pago_tardio")
        assert rem.estado == "aprobado"

        with pytest.raises(ValueError):
            PasarelaSimulador("")

        with pytest.raises(ValueError):
            obtener_pasarela("wompi_inexistente")
    finally:
        get_settings.cache_clear()
