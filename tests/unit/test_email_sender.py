import json

import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import Notificacion
from app.services import notificacion_service
from app.services.email_sender import (
    BrevoEmailSender,
    SmtpEmailSender,
    obtener_enviador_correo,
)
from app.workers.jobs.enviar_notificaciones import ejecutar_enviar_notificaciones


def _settings_base(**overrides) -> Settings:
    data = {
        "DATABASE_URL": "postgresql+psycopg://u:p@localhost:5432/db",
        "SECRET_KEY": "clave_de_prueba_segura_con_suficiente_longitud_1234",
    }
    data.update(overrides)
    return Settings(_env_file=None, **data)


def test_EM01_configuracion_email_provider_smtp_y_brevo():
    cfg_smtp = _settings_base()
    assert cfg_smtp.email_provider == "smtp"
    assert cfg_smtp.remitente_correo == "noreply@transinter.com"
    assert isinstance(obtener_enviador_correo(settings=cfg_smtp), SmtpEmailSender)

    cfg_legacy = _settings_base(SMTP_FROM="legacy@transinter.com")
    assert cfg_legacy.remitente_correo == "legacy@transinter.com"

    cfg_brevo = _settings_base(
        EMAIL_PROVIDER="brevo",
        BREVO_API_KEY="xkeysib-prueba-sin-fuga",
        EMAIL_FROM="verificado@transinter.com",
    )
    sender = obtener_enviador_correo(settings=cfg_brevo)
    assert isinstance(sender, BrevoEmailSender)
    assert sender.remitente == "verificado@transinter.com"

    with pytest.raises(ValueError, match="BREVO_API_KEY"):
        _settings_base(EMAIL_PROVIDER="brevo", BREVO_API_KEY="  ")

    with pytest.raises(ValueError, match="EMAIL_PROVIDER"):
        _settings_base(EMAIL_PROVIDER="desconocido")


def test_EM02_brevo_sender_envia_payload_y_oculta_api_key_en_error(monkeypatch):
    capturado: dict[str, object] = {}

    def _handler_ok(request: httpx.Request) -> httpx.Response:
        capturado["url"] = str(request.url)
        capturado["api_key"] = request.headers.get("api-key")
        capturado["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(201, json={"messageId": "<abc@brevo.test>"})

    transport_ok = httpx.MockTransport(_handler_ok)
    real_client = httpx.Client
    monkeypatch.setattr(
        "app.services.email_sender.httpx.Client",
        lambda **kwargs: real_client(transport=transport_ok, **kwargs),
    )

    sender = BrevoEmailSender(
        api_key="xkeysib-secreto-real-999",
        remitente="remitente@ejemplo.com",
        remitente_nombre="Trans Inter",
    )
    sender.enviar(
        destinatario="pasajero@ejemplo.com",
        asunto="Verifica tu cuenta",
        cuerpo_texto="Hola mundo",
        cuerpo_html="<p>Hola mundo</p>",
    )

    assert capturado["url"] == "https://api.brevo.com/v3/smtp/email"
    assert capturado["api_key"] == "xkeysib-secreto-real-999"
    assert capturado["body"] == {
        "sender": {"name": "Trans Inter", "email": "remitente@ejemplo.com"},
        "to": [{"email": "pasajero@ejemplo.com"}],
        "subject": "Verifica tu cuenta",
        "textContent": "Hola mundo",
        "htmlContent": "<p>Hola mundo</p>",
    }

    def _handler_err(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Unauthorized"})

    transport_err = httpx.MockTransport(_handler_err)
    monkeypatch.setattr(
        "app.services.email_sender.httpx.Client",
        lambda **kwargs: real_client(transport=transport_err, **kwargs),
    )

    with pytest.raises(RuntimeError) as exc_info:
        sender.enviar(
            destinatario="pasajero@ejemplo.com",
            asunto="Falla",
            cuerpo_texto="Cuerpo",
        )
    assert "401" in str(exc_info.value)
    assert "xkeysib-secreto-real-999" not in str(exc_info.value)


def test_EM03_worker_despacha_via_brevo_cuando_esta_configurado(engine, app_engine, monkeypatch):
    correo = "em03_brevo@example.com"
    with Session(engine) as db:
        notif = notificacion_service.encolar_notificacion(
            db,
            tipo="registro",
            destinatario=correo,
            carga={"nombre": "Carlos", "enlace": "https://app.test/verificar#token=TOK_BREVO"},
        )
        db.commit()
        nid = notif.id

    enviados = []

    def _handler(request: httpx.Request) -> httpx.Response:
        enviados.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(201, json={"messageId": "<ok>"})

    real_client = httpx.Client
    monkeypatch.setenv("EMAIL_PROVIDER", "brevo")
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-worker-test")
    monkeypatch.setenv("EMAIL_FROM", "remitente@transinter.com")
    get_settings.cache_clear()
    monkeypatch.setattr(
        "app.services.email_sender.httpx.Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(_handler), **kwargs),
    )

    try:
        resumen = ejecutar_enviar_notificaciones(lambda: Session(app_engine))
        assert resumen["enviadas"] == 1
        assert len(enviados) == 1
        assert enviados[0]["to"] == [{"email": correo}]
        assert enviados[0]["sender"]["email"] == "remitente@transinter.com"

        with Session(engine) as check_db:
            fila = check_db.get(Notificacion, nid)
            assert fila.estado == "enviada"
            assert fila.carga == {"enviado": True}
    finally:
        get_settings.cache_clear()
        with Session(engine) as clean_db:
            clean_db.execute(delete(Notificacion).where(Notificacion.id == nid))
            clean_db.commit()
