import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Notificacion
from app.services.notificacion_service import (
    TIPOS_CON_ENLACE_SENSIBLE,
    enviar_correo_smtp,
    renderizar_plantilla_correo,
)
from app.utils.fechas import ahora_utc

logger = logging.getLogger(__name__)

LOTE_NOTIFICACIONES = 50
MAX_INTENTOS_NOTIFICACION = 3


def ejecutar_enviar_notificaciones(
    session_factory: Callable[[], Session],
    *,
    enviador: Callable[[str, str, str, str], None] = enviar_correo_smtp,
    ahora: datetime | None = None,
    limite: int = LOTE_NOTIFICACIONES,
) -> dict[str, int]:
    """Despacha en español notificaciones pendientes con SKIP LOCKED y reintentos."""
    instante = ahora if ahora is not None else ahora_utc()
    ses = session_factory()
    if ses is None:
        return {"procesadas": 0, "enviadas": 0, "reintentos": 0, "fallidas": 0}

    enviadas = 0
    reintentos = 0
    fallidas = 0
    procesadas = 0
    try:
        lote = list(
            ses.scalars(
                select(Notificacion)
                .where(Notificacion.estado == "pendiente")
                .order_by(Notificacion.creado_en.asc(), Notificacion.id.asc())
                .limit(limite)
                .with_for_update(skip_locked=True)
            ).all()
        )
        for notif in lote:
            procesadas += 1
            try:
                carga = dict(notif.carga) if isinstance(notif.carga, dict) else {}
                asunto, texto, cuerpo_html = renderizar_plantilla_correo(
                    notif.tipo,
                    carga,
                )
                enviador(notif.destinatario, asunto, texto, cuerpo_html)
            except Exception:  # noqa: BLE001 — fallos SMTP incrementan reintentos sin abortar lote
                notif.intentos = int(notif.intentos) + 1
                notif.actualizado_en = instante
                if notif.intentos >= MAX_INTENTOS_NOTIFICACION:
                    notif.estado = "fallida"
                    if notif.tipo in TIPOS_CON_ENLACE_SENSIBLE:
                        notif.carga = {"enviado": False}
                    fallidas += 1
                else:
                    reintentos += 1
                logger.warning(
                    "Fallo al enviar notificacion id=%s tipo=%s intento=%s.",
                    notif.id,
                    notif.tipo,
                    notif.intentos,
                )
            else:
                notif.estado = "enviada"
                notif.enviada_en = instante
                notif.actualizado_en = instante
                if notif.tipo in TIPOS_CON_ENLACE_SENSIBLE:
                    notif.carga = {"enviado": True}
                enviadas += 1
                logger.info(
                    "Notificacion id=%s tipo=%s enviada correctamente.",
                    notif.id,
                    notif.tipo,
                )
        ses.commit()
    finally:
        ses.close()

    return {
        "procesadas": procesadas,
        "enviadas": enviadas,
        "reintentos": reintentos,
        "fallidas": fallidas,
    }
