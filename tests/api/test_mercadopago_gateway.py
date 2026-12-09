import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.gateways import PasarelaMercadoPago, obtener_pasarela
from app.models import Compra, Pago, Reembolso, Tiquete
from app.utils.fechas import fijar_reloj
from app.workers.jobs.reintentar_reembolsos import ejecutar_reintentar_reembolsos
from tests.api.test_reembolsos_y_worker import (
    _crear_escenario_reembolso,
    _limpiar_escenario_reemb,
)
from tests.factories import (
    crear_bus_con_sillas,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


_REAL_HTTPX_CLIENT = httpx.Client


def _patch_httpx(monkeypatch, handler):
    transport = httpx.MockTransport(handler)

    class _MockClient(_REAL_HTTPX_CLIENT):
        def __init__(self, *args, **kwargs):
            kwargs.pop("transport", None)
            super().__init__(*args, transport=transport, **kwargs)

    monkeypatch.setattr("app.gateways.mercadopago.httpx.Client", _MockClient)


def test_MP01_config_y_factory_validan_provider_y_token(monkeypatch):
    with pytest.raises(ValueError, match="MERCADOPAGO_ACCESS_TOKEN"):
        Settings(
            _env_file=None,
            DATABASE_URL="postgresql+psycopg://u:p@localhost/db",
            SECRET_KEY="x" * 32,
            EMAIL_PROVIDER="smtp",
            PASARELA_PROVIDER="mercadopago",
            MERCADOPAGO_ACCESS_TOKEN=None,
        )

    with pytest.raises(ValueError, match="PASARELA_PROVIDER"):
        Settings(
            _env_file=None,
            DATABASE_URL="postgresql+psycopg://u:p@localhost/db",
            SECRET_KEY="x" * 32,
            EMAIL_PROVIDER="smtp",
            PASARELA_PROVIDER="stripe_invalido",
        )

    fake_settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg://u:p@localhost/db",
        SECRET_KEY="x" * 32,
        EMAIL_PROVIDER="smtp",
        PASARELA_PROVIDER="mercadopago",
        MERCADOPAGO_ACCESS_TOKEN="TEST-secret-token-123",
        MERCADOPAGO_SANDBOX=True,
        MERCADOPAGO_CURRENCY_ID="COP",
    )
    monkeypatch.setattr("app.gateways.factory.get_settings", lambda: fake_settings)
    try:
        gw = obtener_pasarela()
        assert isinstance(gw, PasarelaMercadoPago)
    finally:
        get_settings.cache_clear()


def test_MP02_iniciar_pago_crea_preferencia_sandbox_y_omite_auto_return_en_http(monkeypatch):
    capturado: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        capturado["url"] = str(request.url)
        capturado["auth"] = request.headers.get("authorization")
        capturado["idem"] = request.headers.get("x-idempotency-key")
        capturado["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            201,
            json={
                "id": "pref-998877",
                "init_point": "https://www.mercadopago.com.co/checkout/v1/redirect?pref_id=pref-998877",
                "sandbox_init_point": "https://sandbox.mercadopago.com.co/checkout/v1/redirect?pref_id=pref-998877",
            },
        )

    _patch_httpx(monkeypatch, handler)
    gw = PasarelaMercadoPago(
        access_token="TEST-token-super-secreto",
        frontend_url="http://localhost:5173",
        sandbox=True,
        currency_id="COP",
    )

    res = gw.iniciar_pago(
        compra_id=42,
        valor=85000,
        metodo="pse",
        referencia_externa="MP-20261208-TEST1",
    )

    assert capturado["url"] == "https://api.mercadopago.com/checkout/preferences"
    assert capturado["auth"] == "Bearer TEST-token-super-secreto"
    assert capturado["idem"] == "pref-MP-20261208-TEST1"
    body = capturado["body"]
    assert body["external_reference"] == "MP-20261208-TEST1"
    assert body["items"][0]["currency_id"] == "COP"
    assert body["items"][0]["unit_price"] == 85000
    assert "auto_return" not in body
    assert "notification_url" not in body
    assert body["back_urls"]["success"] == (
        "http://localhost:5173/reservas/42?mp_status=approved&ref=MP-20261208-TEST1"
    )
    assert res.referencia_externa == "MP-20261208-TEST1"
    assert res.url_pago == (
        "https://sandbox.mercadopago.com.co/checkout/v1/redirect?pref_id=pref-998877"
    )
    assert res.estado == "pendiente"
    assert res.respuesta_pasarela["preference_id"] == "pref-998877"


def test_MP03_iniciar_pago_https_agrega_auto_return_y_notification_url_y_error_no_filtra_token(
    monkeypatch,
):
    capturado: dict = {}

    def handler_https(request: httpx.Request) -> httpx.Response:
        capturado["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            201,
            json={
                "id": "pref-prod-1",
                "init_point": "https://www.mercadopago.com.co/checkout/v1/redirect?pref_id=pref-prod-1",
            },
        )

    _patch_httpx(monkeypatch, handler_https)
    gw = PasarelaMercadoPago(
        access_token="APP_USR-prod-token-999",
        frontend_url="https://via-transinter.app",
        notification_url="https://api.via-transinter.app/api/v1/webhooks/mercadopago",
        sandbox=False,
    )
    res = gw.iniciar_pago(compra_id=10, valor=50000, metodo="tarjeta", referencia_externa="MP-PROD-1")
    assert capturado["body"]["auto_return"] == "approved"
    assert capturado["body"]["notification_url"] == (
        "https://api.via-transinter.app/api/v1/webhooks/mercadopago?source_news=webhooks"
    )
    assert res.url_pago == (
        "https://www.mercadopago.com.co/checkout/v1/redirect?pref_id=pref-prod-1"
    )

    def handler_401(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "invalid_token"})

    _patch_httpx(monkeypatch, handler_401)
    with pytest.raises(ErrorNegocio) as exc_info:
        gw.iniciar_pago(compra_id=10, valor=50000, metodo="tarjeta")
    assert exc_info.value.status == 502
    assert "APP_USR-prod-token-999" not in exc_info.value.detail


@pytest.mark.parametrize(
    ("results", "esperado", "monto_esperado"),
    [
        (
            [
                {
                    "id": 123456789,
                    "status": "approved",
                    "status_detail": "accredited",
                    "transaction_amount": 60000,
                    "external_reference": "MP-20261208-A1",
                    "payment_method_id": "visa",
                    "authorization_code": "AUTH-99",
                }
            ],
            "aprobado",
            Decimal(60000),
        ),
        (
            [
                {
                    "id": 123456790,
                    "status": "rejected",
                    "status_detail": "cc_rejected_insufficient_amount",
                    "transaction_amount": 60000,
                    "external_reference": "MP-20261208-A1",
                }
            ],
            "rechazado",
            Decimal(60000),
        ),
        (
            [
                {
                    "id": 123456791,
                    "status": "in_process",
                    "transaction_amount": 60000,
                    "external_reference": "MP-20261208-A1",
                }
            ],
            "pendiente",
            Decimal(60000),
        ),
        ([], "no_aprobado", None),
    ],
)
def test_MP04_consultar_pago_mapea_estados(monkeypatch, results, esperado, monto_esperado):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": results})

    _patch_httpx(monkeypatch, handler)
    gw = PasarelaMercadoPago(access_token="TEST-token")
    res = gw.consultar_pago("MP-20261208-A1")

    assert res.referencia_externa == "MP-20261208-A1"
    assert res.estado == esperado
    assert res.monto_pasarela == monto_esperado


def test_MP05_solicitar_reembolso_parcial_y_error_api(monkeypatch):
    peticiones: list[dict] = []

    def handler_ok(request: httpx.Request) -> httpx.Response:
        peticiones.append(
            {
                "method": request.method,
                "url": str(request.url),
                "body": request.content.decode("utf-8"),
            }
        )
        if request.url.path == "/v1/payments/search":
            return httpx.Response(
                200,
                json={"results": [{"id": 987654321, "status": "approved", "transaction_amount": 100000}]},
            )
        if request.url.path == "/v1/payments/987654321/refunds":
            return httpx.Response(201, json={"id": 445566, "status": "approved", "amount": 90000})
        return httpx.Response(404)

    _patch_httpx(monkeypatch, handler_ok)
    gw = PasarelaMercadoPago(access_token="TEST-token")
    res_ok = gw.solicitar_reembolso(
        referencia_pago="MP-20261208-XYZ",
        valor=Decimal(90000),
        motivo="Cancelación pasajero 90%",
    )

    assert res_ok.estado == "aprobado"
    assert res_ok.referencia_externa == "MP-REM-445566"
    assert peticiones[1]["url"].endswith("/v1/payments/987654321/refunds")
    assert json.loads(peticiones[1]["body"]) == {"amount": 90000}

    def handler_fail(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/payments/search":
            return httpx.Response(200, json={"results": [{"id": 987654321, "status": "approved"}]})
        return httpx.Response(500, json={"message": "error"})

    _patch_httpx(monkeypatch, handler_fail)
    res_fail = gw.solicitar_reembolso(
        referencia_pago="MP-20261208-XYZ",
        valor=Decimal(50000),
        motivo="Cancelación 50%",
    )
    assert res_fail.estado == "fallido"
    assert res_fail.referencia_externa.startswith("MP-REM-ERR-")


def test_MP06_verificar_firma_notificacion_mp():
    secret = "mp-secret-demo-123"
    gw = PasarelaMercadoPago(access_token="TEST-token", webhook_secret=secret)
    manifest = "id:123456;request-id:req-abc-1;ts:1733600000;"
    v1 = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()

    assert gw.verificar_firma_notificacion_mp(
        data_id="123456",
        request_id="req-abc-1",
        signature_header=f"ts=1733600000,v1={v1}",
    )
    assert not gw.verificar_firma_notificacion_mp(
        data_id="123456",
        request_id="req-abc-1",
        signature_header="ts=1733600000,v1=0000deadbeef",
    )
    assert not gw.verificar_firma_notificacion_mp(
        data_id="123456",
        request_id="req-abc-1",
        signature_header=None,
    )

    manifest_lower = "id:abc-999;ts:1733600005;"
    v1_lower = hmac.new(
        secret.encode("utf-8"), manifest_lower.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    assert gw.verificar_firma_notificacion_mp(
        data_id="ABC-999",
        request_id=None,
        signature_header=f"ts=1733600005,v1={v1_lower}",
    )


def test_MP07_endpoint_verificar_pago_e2e_confirma_emite_tiquetes_y_es_idempotente(
    client, db, crear_usuario, monkeypatch
):
    ahora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    dueno = crear_usuario(rol="pasajero")
    otro = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, precio=70000)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=5))
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=dueno,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    gw = PasarelaMercadoPago(access_token="TEST-token", frontend_url="http://localhost:5173")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/checkout/preferences":
            return httpx.Response(
                201,
                json={
                    "id": "pref-e2e-1",
                    "sandbox_init_point": "https://sandbox.mercadopago.com.co/checkout/v1/redirect?pref_id=pref-e2e-1",
                },
            )
        if request.url.path == "/v1/payments/search":
            ref = request.url.params.get("external_reference")
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": 777111,
                            "status": "approved",
                            "status_detail": "accredited",
                            "transaction_amount": 70000,
                            "external_reference": ref,
                            "payment_method_id": "pse",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    _patch_httpx(monkeypatch, handler)
    monkeypatch.setattr("app.services.pago_service.obtener_pasarela", lambda *a, **k: gw)

    fijar_reloj(lambda: ahora)
    try:
        resp_ini = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "pse"},
            headers=_headers(dueno),
        )
        assert resp_ini.status_code == 201
        pago_data = resp_ini.json()
        assert pago_data["referencia_externa"].startswith("MP-")
        assert pago_data["url_pago"].startswith("https://sandbox.mercadopago.com.co")

        # Otro pasajero no puede verificar pago ajeno
        assert (
            client.post(f"/api/v1/pagos/{pago_data['id']}/verificar", headers=_headers(otro)).status_code
            == 404
        )

        # Verificación activa confirma pago y emite tiquete
        resp_ver = client.post(
            f"/api/v1/pagos/{pago_data['id']}/verificar",
            headers=_headers(dueno),
        )
        assert resp_ver.status_code == 200
        ver_data = resp_ver.json()
        assert ver_data["procesado"] is True
        assert ver_data["idempotente"] is False
        assert ver_data["pago_estado"] == "aprobado"
        assert ver_data["tiquetes_emitidos"] == 1

        # Segunda llamada es idempotente
        resp_idem = client.post(
            f"/api/v1/pagos/{pago_data['id']}/verificar",
            headers=_headers(dueno),
        )
        assert resp_idem.status_code == 200
        assert resp_idem.json()["idempotente"] is True
        assert resp_idem.json()["accion"] == "IDEMPOTENTE"
        assert resp_idem.json()["tiquetes_emitidos"] == 1

        db.expire_all()
        compra_db = db.get(Compra, compra.id)
        pago_db = db.get(Pago, pago_data["id"])
        assert compra_db.estado == "pagada"
        assert pago_db.estado == "aprobado"
        assert len(list(db.scalars(select(Tiquete).where(Tiquete.compra_id == compra.id)).all())) == 1
    finally:
        fijar_reloj(None)


def test_MP08_endpoint_verificar_devuelve_pendiente_si_mp_aun_no_confirma(
    client, db, crear_usuario, monkeypatch
):
    ahora = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    dueno = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=5))
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=dueno,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    gw = PasarelaMercadoPago(access_token="TEST-token")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/checkout/preferences":
            return httpx.Response(201, json={"id": "pref-p", "sandbox_init_point": "https://sandbox.mp/p"})
        return httpx.Response(200, json={"results": []})

    _patch_httpx(monkeypatch, handler)
    monkeypatch.setattr("app.services.pago_service.obtener_pasarela", lambda *a, **k: gw)

    fijar_reloj(lambda: ahora)
    try:
        resp_ini = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "tarjeta"},
            headers=_headers(dueno),
        )
        assert resp_ini.status_code == 201
        pago_id = resp_ini.json()["id"]

        resp_ver = client.post(f"/api/v1/pagos/{pago_id}/verificar", headers=_headers(dueno))
        assert resp_ver.status_code == 200
        data = resp_ver.json()
        assert data["procesado"] is False
        assert data["accion"] == "PENDIENTE_PASARELA"
        assert data["pago_estado"] == "pendiente"
    finally:
        fijar_reloj(None)


def test_MP09_webhook_mercadopago_verifica_firma_y_confirma_por_id(
    client, db, crear_usuario, monkeypatch
):
    ahora = datetime(2026, 12, 8, 13, 0, tzinfo=UTC)
    dueno = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=4))
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=dueno,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    secret = "wh-mp-secret-777"
    gw = PasarelaMercadoPago(access_token="TEST-token", webhook_secret=secret)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/checkout/preferences":
            return httpx.Response(201, json={"id": "pref-wh", "sandbox_init_point": "https://sandbox.mp/wh"})
        if request.url.path == "/v1/payments/555444333":
            pago_db = db.scalar(select(Pago).where(Pago.compra_id == compra.id))
            return httpx.Response(
                200,
                json={
                    "id": 555444333,
                    "status": "approved",
                    "transaction_amount": int(pago_db.valor),
                    "external_reference": pago_db.referencia_externa,
                },
            )
        return httpx.Response(404)

    _patch_httpx(monkeypatch, handler)
    monkeypatch.setattr("app.services.pago_service.obtener_pasarela", lambda *a, **k: gw)
    monkeypatch.setattr("app.api.v1.endpoints.webhooks.obtener_pasarela", lambda *a, **k: gw)

    fijar_reloj(lambda: ahora)
    try:
        resp_ini = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "tarjeta"},
            headers=_headers(dueno),
        )
        assert resp_ini.status_code == 201

        bad = client.post(
            "/api/v1/webhooks/mercadopago",
            json={"type": "payment", "data": {"id": "555444333"}},
            headers={"x-signature": "ts=100,v1=invalida", "x-request-id": "req-1"},
        )
        assert bad.status_code == 401

        manifest = "id:555444333;request-id:req-1;ts:1733600001;"
        v1 = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()
        ok = client.post(
            "/api/v1/webhooks/mercadopago",
            json={"type": "payment", "data": {"id": "555444333"}},
            headers={"x-signature": f"ts=1733600001,v1={v1}", "x-request-id": "req-1"},
        )
        assert ok.status_code == 200
        assert ok.json()["procesado"] is True
        assert ok.json()["pago_estado"] == "aprobado"
        assert ok.json()["tiquetes_emitidos"] == 1
    finally:
        fijar_reloj(None)


def test_MP10_reintento_reembolso_mercadopago_usa_pasarela_real(engine, app_engine, monkeypatch):
    ids = _crear_escenario_reembolso(engine, estado_reemb="pendiente")
    try:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/payments/search":
                return httpx.Response(200, json={"results": [{"id": 321321, "status": "approved"}]})
            if request.url.path == "/v1/payments/321321/refunds":
                assert json.loads(request.content.decode("utf-8")) == {"amount": 25000}
                return httpx.Response(201, json={"id": 888999, "status": "approved"})
            return httpx.Response(404)

        _patch_httpx(monkeypatch, handler)
        gw = PasarelaMercadoPago(access_token="TEST-token")
        resumen = ejecutar_reintentar_reembolsos(lambda: Session(app_engine), pasarela=gw)
        assert resumen["procesados"] >= 1
        assert resumen["aprobados"] >= 1

        with Session(engine) as check_db:
            reemb = check_db.get(Reembolso, ids["reemb"])
            assert reemb.estado == "aprobado"
            assert reemb.referencia_externa == "MP-REM-888999"
    finally:
        _limpiar_escenario_reemb(engine, ids)


def test_MP11_webhook_mercadopago_acepta_query_params_e_ignora_merchant_order(
    client, monkeypatch
):
    secret = "wh-mp-secret-888"
    gw = PasarelaMercadoPago(access_token="TEST-token", webhook_secret=secret)
    monkeypatch.setattr("app.api.v1.endpoints.webhooks.obtener_pasarela", lambda *a, **k: gw)

    manifest = "id:998877;request-id:req-q-1;ts:1733600010;"
    v1 = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()

    resp = client.post(
        "/api/v1/webhooks/mercadopago?data.id=998877&type=merchant_order",
        headers={"x-signature": f"ts=1733600010,v1={v1}", "x-request-id": "req-q-1"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["procesado"] is False
    assert body["accion"] == "EVENTO_IGNORADO"
