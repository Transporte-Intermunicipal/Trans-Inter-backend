import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.orm import Session

from app.services.auditoria_service import registrar_auditoria
from app.services.conciliacion_service import ejecutar_conciliacion
from app.utils.fechas import ahora_utc

logger = logging.getLogger(__name__)


def ejecutar_job_conciliacion(
    session_factory: Callable[[], Session],
    *,
    ahora: datetime | None = None,
) -> dict[str, int | str]:
    """Ejecuta C1 a C8 y registra alerta en auditoria si hay hallazgos (05 §10)."""
    instante = ahora if ahora is not None else ahora_utc()
    ses = session_factory()
    if ses is None:
        return {"estado_general": "ok", "total_hallazgos": 0}

    try:
        resultado = ejecutar_conciliacion(ses, ahora=instante)
        hallazgos = [item for item in resultado.consultas if item.cantidad > 0]
        total_hallazgos = sum(item.cantidad for item in hallazgos)

        if not hallazgos:
            logger.info("Conciliación horaria sin hallazgos (C1-C8 en cero).")
        else:
            resumen_hallazgos = [
                {
                    "codigo": item.codigo,
                    "cantidad": item.cantidad,
                    "ids": item.ids[:100],
                }
                for item in hallazgos
            ]
            logger.error(
                "Conciliación detectó %d hallazgos: %s",
                total_hallazgos,
                [(h["codigo"], h["cantidad"]) for h in resumen_hallazgos],
            )
            registrar_auditoria(
                ses,
                actor_tipo="sistema",
                usuario_id=None,
                entidad="conciliacion",
                entidad_id=0,
                accion="hallazgo_conciliacion",
                valores_nuevos={
                    "ejecutada_en": instante.isoformat(),
                    "hallazgos": resumen_hallazgos,
                },
                creado_en=instante,
            )
            ses.commit()
    finally:
        ses.close()

    return {
        "estado_general": resultado.estado_general,
        "total_hallazgos": total_hallazgos,
    }
