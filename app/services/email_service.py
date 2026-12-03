
import logging
import smtplib
from email.message import EmailMessage

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def enviar_correo_recuperacion(destinatario: str, token: str) -> None:
    """Envía el enlace de recuperación sin registrar el token en los logs."""

    settings = get_settings()

    try:
        mensaje = EmailMessage()
        mensaje["Subject"] = "Recuperación de contraseña - Trans Inter"
        mensaje["From"] = settings.smtp_from
        mensaje["To"] = destinatario

        frontend_url = settings.frontend_url.rstrip("/")
        enlace = f"{frontend_url}/restablecer-password#token={token}"

        mensaje.set_content(
            "Hola,\n\n"
            "Recibimos una solicitud para restablecer tu contraseña.\n"
            "Abre el siguiente enlace para continuar:\n\n"
            f"{enlace}\n\n"
            "Si no solicitaste este cambio, ignora este mensaje.\n"
            "Este enlace tiene una vigencia limitada.\n"
        )

        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as servidor:
            servidor.send_message(mensaje)

    except Exception:
        logger.exception(
            "No fue posible enviar el correo de recuperación a un destinatario."
        )

