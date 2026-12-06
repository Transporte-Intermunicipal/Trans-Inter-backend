import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.db.transacciones import ejecutar_transaccion
from app.gateways import PasarelaPagos, obtener_pasarela
from app.models import Compra, Pago
from app.services.pago_service import procesar_confirmacion_pasarela
from app.services.pago_validaciones import sanitizar_respuesta_pasarela
from app.utils.fechas import ahora_utc

logger = logging.getLogger(__name__)

LOTE_EXPIRACION_PAGOS = 100


def seleccionar_pagos_expirables(
    db: Session,
    ahora: datetime,
    *,
    limite: int = LOTE_EXPIRACION_PAGOS,
) -> list[tuple[int, str]]:
    """Selecciona sin bloquear pagos pendientes cuyo vencimiento ya pasó (RN-PAG-13)."""
    filas = db.execute(
        select(Pago.id, Pago.referencia_externa)
        .where(
            Pago.estado == "pendiente",
            Pago.fecha_expiracion < ahora,
        )
        .order_by(Pago.fecha_expiracion.asc(), Pago.id.asc())
        .limit(limite)
    ).all()
    return [(int(pid), str(ref)) for pid, ref in filas]


def _marcar_pago_expirado(
    session_factory: Callable[[], Session],
    pago_id: int,
    *,
    respuesta_consulta: dict[str, Any] | None,
) -> bool:
    """Bloquea compra -> pago, revalida estado pendiente y marca expirado."""

    def _unidad(ses: Session) -> bool:
        ref = ses.get(Pago, pago_id)
        if ref is None or ref.estado != "pendiente":
            return False
        ses.scalar(
            select(Compra.id)
            .where(Compra.id == ref.compra_id)
            .with_for_update()
        )
        pago = ses.scalar(
            select(Pago)
            .where(Pago.id == pago_id)
            .with_for_update()
        )
        if pago is None or pago.estado != "pendiente":
            return False
        pago.estado = "expirado"
        if respuesta_consulta is not None:
            base = (
                dict(pago.respuesta_pasarela)
                if isinstance(pago.respuesta_pasarela, dict)
                else {}
            )
            limpio = sanitizar_respuesta_pasarela(respuesta_consulta)
            if isinstance(limpio, dict):
                base.update(limpio)
            pago.respuesta_pasarela = sanitizar_respuesta_pasarela(base)
        ses.flush()
        return True

    return ejecutar_transaccion(session_factory, _unidad)


def ejecutar_expirar_pagos(
    session_factory: Callable[[], Session],
    *,
    pasarela: PasarelaPagos | None = None,
    ahora: datetime | None = None,
    limite: int = LOTE_EXPIRACION_PAGOS,
) -> dict[str, int]:
    """Consulta a la pasarela fuera de lock y resuelve pagos vencidos (RN-PAG-13)."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    gateway = pasarela if pasarela is not None else obtener_pasarela()

    ses = session_factory()
    if ses is None:
        return {"candidatos": 0, "expirados": 0, "resueltos": 0, "omitidos": 0}
    try:
        candidatos = seleccionar_pagos_expirables(
            ses,
            instante_actual,
            limite=limite,
        )
    finally:
        ses.close()

    expirados = 0
    resueltos = 0
    omitidos = 0
    for pago_id, referencia_externa in candidatos:
        try:
            consulta = gateway.consultar_pago(referencia_externa)
        except Exception:
            omitidos += 1
            logger.warning(
                "No se pudo consultar pago %s (%s) en pasarela; permanece pendiente.",
                pago_id,
                referencia_externa,
                exc_info=True,
            )
            continue

        if consulta.estado == "pendiente":
            omitidos += 1
            continue

        try:
            if consulta.estado in ("aprobado", "rechazado"):
                resultado = procesar_confirmacion_pasarela(
                    None,
                    referencia_externa=referencia_externa,
                    estado_reportado=consulta.estado,
                    monto_pasarela=consulta.monto_pasarela,
                    payload_crudo=consulta.respuesta_pasarela,
                    session_factory=session_factory,
                    ahora=instante_actual,
                )
                if resultado.idempotente:
                    omitidos += 1
                else:
                    resueltos += 1
            elif consulta.estado == "no_aprobado":
                cerrado = _marcar_pago_expirado(
                    session_factory,
                    pago_id,
                    respuesta_consulta=consulta.respuesta_pasarela,
                )
                if cerrado:
                    expirados += 1
                else:
                    omitidos += 1
            else:
                omitidos += 1
        except ErrorNegocio as exc:
            omitidos += 1
            logger.info(
                "Pago %s omitido en expirar_pagos (%s).",
                pago_id,
                exc.codigo,
            )
        except Exception:
            omitidos += 1
            logger.exception(
                "Error inesperado al procesar pago %s en expirar_pagos.",
                pago_id,
            )

    logger.info(
        "expirar_pagos finalizado: candidatos=%d expirados=%d resueltos=%d omitidos=%d",
        len(candidatos),
        expirados,
        resueltos,
        omitidos,
    )
    return {
        "candidatos": len(candidatos),
        "expirados": expirados,
        "resueltos": resueltos,
        "omitidos": omitidos,
    }
