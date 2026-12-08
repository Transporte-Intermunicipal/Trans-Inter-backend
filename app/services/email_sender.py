import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Protocol, runtime_checkable

import httpx

from app.core.config import Settings, get_settings


@runtime_checkable
class EmailSender(Protocol):
    """Contrato común para envío de correos (SMTP local o Brevo API REST)."""

    def enviar(
        self,
        *,
        destinatario: str,
        asunto: str,
        cuerpo_texto: str,
        cuerpo_html: str | None = None,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class SmtpEmailSender:
    """Implementación SMTP para entornos locales con Mailpit u otro relay."""

    host: str
    port: int
    remitente: str
    timeout: float = 10.0
    smtp_factory: Any = smtplib.SMTP

    def enviar(
        self,
        *,
        destinatario: str,
        asunto: str,
        cuerpo_texto: str,
        cuerpo_html: str | None = None,
    ) -> None:
        mensaje = EmailMessage()
        mensaje["Subject"] = asunto
        mensaje["From"] = self.remitente
        mensaje["To"] = destinatario
        mensaje.set_content(cuerpo_texto)
        if cuerpo_html:
            mensaje.add_alternative(cuerpo_html, subtype="html")

        with self.smtp_factory(self.host, self.port, timeout=self.timeout) as servidor:
            servidor.send_message(mensaje)


@dataclass(frozen=True, slots=True)
class BrevoEmailSender:
    """Implementación HTTPS (puerto 443) sobre la API transaccional v3 de Brevo."""

    api_key: str
    remitente: str
    remitente_nombre: str = "VÍA · Trans-Inter"
    api_url: str = "https://api.brevo.com/v3/smtp/email"
    timeout: float = 15.0

    def __post_init__(self) -> None:
        if not self.api_key or not self.api_key.strip():
            raise ValueError("BREVO_API_KEY es obligatorio para BrevoEmailSender.")
        if not self.remitente or not self.remitente.strip():
            raise ValueError("EMAIL_FROM es obligatorio para BrevoEmailSender.")

    def enviar(
        self,
        *,
        destinatario: str,
        asunto: str,
        cuerpo_texto: str,
        cuerpo_html: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "sender": {
                "name": self.remitente_nombre.strip() or "VÍA · Trans-Inter",
                "email": self.remitente.strip(),
            },
            "to": [{"email": destinatario.strip()}],
            "subject": asunto,
            "textContent": cuerpo_texto,
        }
        if cuerpo_html:
            payload["htmlContent"] = cuerpo_html

        headers = {
            "accept": "application/json",
            "api-key": self.api_key.strip(),
            "content-type": "application/json",
        }

        with httpx.Client(timeout=self.timeout) as client:
            respuesta = client.post(self.api_url, json=payload, headers=headers)

        if respuesta.status_code >= 400:
            raise RuntimeError(
                f"Brevo API respondió con estado HTTP {respuesta.status_code}."
            )


def obtener_enviador_correo(
    provider: str | None = None,
    *,
    settings: Settings | None = None,
    smtp_factory: Any = smtplib.SMTP,
) -> EmailSender:
    """Instancia la implementación configurada de EmailSender (smtp | brevo)."""
    cfg = settings if settings is not None else get_settings()
    nombre = (provider if provider is not None else cfg.email_provider).strip().lower()
    remitente = cfg.remitente_correo

    if nombre == "smtp":
        return SmtpEmailSender(
            host=cfg.smtp_host,
            port=int(cfg.smtp_port),
            remitente=remitente,
            smtp_factory=smtp_factory,
        )

    if nombre == "brevo":
        return BrevoEmailSender(
            api_key=cfg.brevo_api_key or "",
            remitente=remitente,
            remitente_nombre=cfg.email_from_name,
            api_url=cfg.brevo_api_url,
        )

    raise ValueError(f"Proveedor de correo desconocido: {nombre!r}.")
