
import logging

from app.core.config import get_settings
from app.services.email_sender import obtener_enviador_correo

logger = logging.getLogger(__name__)


def enviar_correo_recuperacion(destinatario: str, token: str) -> None:
    """Envía el enlace de recuperación sin registrar el token en los logs."""

    settings = get_settings()

    try:
        frontend_url = settings.frontend_url.rstrip("/")
        enlace = f"{frontend_url}/restablecer-password#token={token}"
        cuerpo_texto = (
            "Hola,\n\n"
            "Recibimos una solicitud para restablecer tu contraseña.\n"
            "Abre el siguiente enlace para continuar:\n\n"
            f"{enlace}\n\n"
            "Si no solicitaste este cambio, ignora este mensaje.\n"
            "Este enlace tiene una vigencia limitada.\n"
        )
        obtener_enviador_correo().enviar(
            destinatario=destinatario,
            asunto="Recuperación de contraseña - Trans Inter",
            cuerpo_texto=cuerpo_texto,
        )

    except Exception:
        logger.exception(
            "No fue posible enviar el correo de recuperación a un destinatario."
        )

