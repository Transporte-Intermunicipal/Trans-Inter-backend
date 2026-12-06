import html
import logging
import smtplib
from datetime import datetime
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Compra, Notificacion, Ruta, Terminal, Tiquete, Usuario, Viaje

logger = logging.getLogger(__name__)

TIPOS_NOTIFICACION = frozenset(
    {
        "registro",
        "recuperacion",
        "compra_confirmada",
        "cancelacion",
        "reembolso",
        "viaje_cancelado",
        "viaje_reprogramado",
    }
)

TIPOS_CON_ENLACE_SENSIBLE = frozenset({"registro", "recuperacion"})

_CLAVES_PROHIBIDAS = frozenset(
    {
        "password",
        "password_hash",
        "contrasena",
        "refresh_token",
        "pan",
        "cvv",
        "cvc",
        "card_number",
        "numero_tarjeta",
        "token_tarjeta",
    }
)


def _sanitizar_carga(data: Any) -> Any:
    if isinstance(data, dict):
        limpio: dict[str, Any] = {}
        for clave, valor in data.items():
            norm = str(clave).strip().lower().replace("-", "_").replace(" ", "_")
            if norm in _CLAVES_PROHIBIDAS:
                continue
            limpio[str(clave)] = _sanitizar_carga(valor)
        return limpio
    if isinstance(data, list):
        return [_sanitizar_carga(item) for item in data]
    if isinstance(data, datetime):
        return data.isoformat()
    return data


def encolar_notificacion(
    db: Session,
    *,
    tipo: str,
    destinatario: str,
    carga: dict[str, Any],
    usuario_id: int | None = None,
) -> Notificacion:
    """Inserta una notificación pendiente dentro de la transacción de negocio (RN-NOT-01)."""
    if tipo not in TIPOS_NOTIFICACION:
        raise ValueError(f"Tipo de notificación no admitido: {tipo}")

    carga_limpia = _sanitizar_carga(dict(carga))
    notificacion = Notificacion(
        usuario_id=usuario_id,
        tipo=tipo,
        destinatario=destinatario.strip().lower(),
        carga=carga_limpia,
        estado="pendiente",
        intentos=0,
    )
    db.add(notificacion)
    db.flush()
    return notificacion


def renderizar_plantilla_correo(
    tipo: str,
    carga: dict[str, Any],
) -> tuple[str, str, str]:
    """Genera asunto, texto plano y HTML en español para los 7 tipos de correo (RN-NOT-04)."""
    nombre = str(carga.get("nombre") or "pasajero").strip()
    nombre_html = html.escape(nombre)

    if tipo == "registro":
        enlace = str(carga.get("enlace") or "")
        asunto = "Verifica tu correo electrónico - Trans-Inter"
        texto = (
            f"Hola {nombre},\n\n"
            "Gracias por registrarte en Trans-Inter.\n"
            "Para activar tu cuenta y poder iniciar sesión, abre el siguiente enlace:\n\n"
            f"{enlace}\n\n"
            "Este enlace tiene vigencia limitada."
        )
        cuerpo_html = (
            f"<p>Hola <strong>{nombre_html}</strong>,</p>"
            "<p>Gracias por registrarte en Trans-Inter. "
            "Confirma tu correo electrónico haciendo clic en el siguiente enlace:</p>"
            f"<p><a href=\"{html.escape(enlace)}\">Verificar mi correo</a></p>"
        )
    elif tipo == "recuperacion":
        enlace = str(carga.get("enlace") or "")
        asunto = "Recuperación de contraseña - Trans-Inter"
        texto = (
            f"Hola {nombre},\n\n"
            "Recibimos una solicitud para restablecer tu contraseña.\n"
            "Abre el siguiente enlace para continuar:\n\n"
            f"{enlace}\n\n"
            "Si no solicitaste este cambio, puedes ignorar este mensaje."
        )
        cuerpo_html = (
            f"<p>Hola <strong>{nombre_html}</strong>,</p>"
            "<p>Recibimos una solicitud para restablecer tu contraseña.</p>"
            f"<p><a href=\"{html.escape(enlace)}\">Restablecer contraseña</a></p>"
        )
    elif tipo == "compra_confirmada":
        codigos = ", ".join(str(c) for c in (carga.get("codigos_tiquete") or []))
        total = carga.get("total", "")
        ruta = str(carga.get("ruta") or "tu viaje programado")
        asunto = "Confirmación de compra y tiquetes - Trans-Inter"
        texto = (
            f"Hola {nombre},\n\n"
            f"Tu compra para {ruta} por valor de {total} COP fue confirmada.\n"
            f"Códigos de tiquete emitidos: {codigos}.\n"
            "¡Buen viaje!"
        )
        cuerpo_html = (
            f"<p>Hola <strong>{nombre_html}</strong>,</p>"
            f"<p>Tu compra para <strong>{html.escape(ruta)}</strong> por "
            f"<strong>{html.escape(str(total))} COP</strong> fue confirmada.</p>"
            f"<p>Códigos de tiquete: <code>{html.escape(codigos)}</code></p>"
        )
    elif tipo == "cancelacion":
        codigo = str(carga.get("codigo_tiquete") or "")
        valor = carga.get("valor_reembolso", 0)
        asunto = "Confirmación de cancelación de tiquete - Trans-Inter"
        texto = (
            f"Hola {nombre},\n\n"
            f"Tu tiquete {codigo} fue cancelado correctamente.\n"
            f"Valor de reembolso calculado: {valor} COP."
        )
        cuerpo_html = (
            f"<p>Hola <strong>{nombre_html}</strong>,</p>"
            f"<p>Tu tiquete <code>{html.escape(codigo)}</code> fue cancelado.</p>"
            f"<p>Reembolso calculado: <strong>{html.escape(str(valor))} COP</strong>.</p>"
        )
    elif tipo == "reembolso":
        valor = carga.get("valor", 0)
        motivo = str(carga.get("motivo") or "reembolso")
        asunto = "Reembolso aprobado - Trans-Inter"
        texto = (
            f"Hola {nombre},\n\n"
            f"Tu reembolso por {valor} COP ({motivo}) fue aprobado por la pasarela."
        )
        cuerpo_html = (
            f"<p>Hola <strong>{nombre_html}</strong>,</p>"
            f"<p>Tu reembolso por <strong>{html.escape(str(valor))} COP</strong> "
            f"({html.escape(motivo)}) fue aprobado.</p>"
        )
    elif tipo == "viaje_cancelado":
        ruta = str(carga.get("ruta") or "tu viaje")
        motivo = str(carga.get("motivo") or "motivos operativos")
        asunto = "Aviso importante: viaje cancelado - Trans-Inter"
        texto = (
            f"Hola {nombre},\n\n"
            f"Lamentamos informarte que el viaje {ruta} fue cancelado ({motivo}).\n"
            "Se gestionará el reembolso del 100 % cuando aplique."
        )
        cuerpo_html = (
            f"<p>Hola <strong>{nombre_html}</strong>,</p>"
            f"<p>El viaje <strong>{html.escape(ruta)}</strong> fue cancelado "
            f"({html.escape(motivo)}).</p>"
        )
    elif tipo == "viaje_reprogramado":
        ruta = str(carga.get("ruta") or "tu viaje")
        salida_nueva = str(carga.get("salida_nueva") or "")
        asunto = "Aviso importante: cambio de horario de viaje - Trans-Inter"
        texto = (
            f"Hola {nombre},\n\n"
            f"Tu viaje {ruta} fue reprogramado. Nueva salida programada: {salida_nueva}.\n"
            "Puedes conservar tus tiquetes o solicitar cancelación sin costo si aplica."
        )
        cuerpo_html = (
            f"<p>Hola <strong>{nombre_html}</strong>,</p>"
            f"<p>Tu viaje <strong>{html.escape(ruta)}</strong> fue reprogramado "
            f"para <strong>{html.escape(salida_nueva)}</strong>.</p>"
        )
    else:
        raise ValueError(f"Tipo de notificación desconocido: {tipo}")

    return asunto, texto, cuerpo_html


def enviar_correo_smtp(
    destinatario: str,
    asunto: str,
    cuerpo_texto: str,
    cuerpo_html: str,
) -> None:
    """Despacha un correo por SMTP; propaga la excepción si falla para reintentos."""
    settings = get_settings()
    mensaje = EmailMessage()
    mensaje["Subject"] = asunto
    mensaje["From"] = settings.smtp_from
    mensaje["To"] = destinatario
    mensaje.set_content(cuerpo_texto)
    mensaje.add_alternative(cuerpo_html, subtype="html")

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as servidor:
        servidor.send_message(mensaje)


def notificar_compradores_viaje(
    db: Session,
    *,
    viaje: Viaje,
    tipo: str,
    extra_carga: dict[str, Any],
) -> int:
    """Encola un correo por cada comprador único con tiquetes vigentes en el viaje."""
    ruta = db.get(Ruta, viaje.ruta_id)
    ruta_texto = f"Viaje #{viaje.id}"
    if ruta is not None:
        origen = db.get(Terminal, ruta.terminal_origen_id)
        destino = db.get(Terminal, ruta.terminal_destino_id)
        if origen is not None and destino is not None:
            ruta_texto = f"{origen.ciudad} - {destino.ciudad}"

    comprador_ids = list(
        db.scalars(
            select(Compra.usuario_id)
            .join(Tiquete, Tiquete.compra_id == Compra.id)
            .where(
                Tiquete.viaje_id == viaje.id,
                Tiquete.estado.in_(("emitido", "abordado", "no_presentado")),
            )
            .distinct()
        ).all()
    )
    if not comprador_ids:
        return 0

    compradores = list(
        db.scalars(select(Usuario).where(Usuario.id.in_(comprador_ids))).all()
    )
    for usuario in compradores:
        carga = {
            "nombre": usuario.nombre,
            "viaje_id": int(viaje.id),
            "ruta": ruta_texto,
            **extra_carga,
        }
        encolar_notificacion(
            db,
            tipo=tipo,
            destinatario=usuario.correo,
            usuario_id=int(usuario.id),
            carga=carga,
        )
    return len(compradores)
