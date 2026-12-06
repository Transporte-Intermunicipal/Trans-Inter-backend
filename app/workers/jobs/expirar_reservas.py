import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.models import Pago, Reserva
from app.services.reserva_service import expirar_reserva_por_id
from app.utils.fechas import ahora_utc

logger = logging.getLogger(__name__)

LOTE_EXPIRACION_RESERVAS = 100


def seleccionar_reservas_expirables(
    db: Session,
    ahora: datetime,
    *,
    limite: int = LOTE_EXPIRACION_RESERVAS,
) -> list[int]:
    """Selecciona sin bloquear reservas activas vencidas sin pago pendiente vigente."""
    pago_vigente = exists(
        select(Pago.id).where(
            Pago.compra_id == Reserva.compra_id,
            Pago.estado == "pendiente",
            Pago.fecha_expiracion > ahora,
        )
    )
    return list(
        db.scalars(
            select(Reserva.id)
            .where(
                Reserva.estado == "activa",
                Reserva.fecha_expiracion < ahora,
                ~pago_vigente,
            )
            .order_by(Reserva.fecha_expiracion.asc(), Reserva.id.asc())
            .limit(limite)
        ).all()
    )


def ejecutar_expirar_reservas(
    session_factory: Callable[[], Session],
    *,
    ahora: datetime | None = None,
    limite: int = LOTE_EXPIRACION_RESERVAS,
) -> dict[str, int]:
    """Ejecuta E4 por lotes procesando cada reserva expirada en su propia transacción."""
    instante_actual = ahora if ahora is not None else ahora_utc()

    ses = session_factory()
    if ses is None:
        return {"candidatas": 0, "expiradas": 0, "omitidas": 0}
    try:
        candidatos = seleccionar_reservas_expirables(
            ses,
            instante_actual,
            limite=limite,
        )
    finally:
        ses.close()

    expiradas = 0
    omitidas = 0
    for reserva_id in candidatos:
        try:
            cerrada = expirar_reserva_por_id(
                None,
                int(reserva_id),
                session_factory=session_factory,
                ahora=instante_actual,
            )
            if cerrada:
                expiradas += 1
            else:
                omitidas += 1
        except ErrorNegocio as exc:
            omitidas += 1
            logger.info(
                "Reserva %s omitida en expirar_reservas (%s).",
                reserva_id,
                exc.codigo,
            )
        except Exception:
            omitidas += 1
            logger.exception(
                "Error inesperado al expirar reserva %s en expirar_reservas.",
                reserva_id,
            )

    logger.info(
        "expirar_reservas finalizado: candidatas=%d expiradas=%d omitidas=%d",
        len(candidatos),
        expiradas,
        omitidas,
    )
    return {
        "candidatas": len(candidatos),
        "expiradas": expiradas,
        "omitidas": omitidas,
    }
