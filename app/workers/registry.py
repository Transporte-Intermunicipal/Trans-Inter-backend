import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.workers.jobs.conciliacion import ejecutar_job_conciliacion
from app.workers.jobs.enviar_notificaciones import ejecutar_enviar_notificaciones
from app.workers.jobs.expirar_pagos import ejecutar_expirar_pagos
from app.workers.jobs.expirar_reservas import ejecutar_expirar_reservas

logger = logging.getLogger(__name__)

JobHandler = Callable[[Callable[[], Session]], Any]


@dataclass
class WorkerJob:
    nombre: str
    intervalo_segundos: int
    handler: JobHandler
    descripcion: str


def _crear_stub(nombre: str) -> JobHandler:
    def _stub(session_factory: Callable[[], Session]) -> None:
        logger.info("Job '%s' ejecutado (stub sin operaciones pendientes).", nombre)

    return _stub


JOBS_REGISTRADOS: dict[str, WorkerJob] = {
    "expirar_reservas": WorkerJob(
        nombre="expirar_reservas",
        intervalo_segundos=60,
        handler=ejecutar_expirar_reservas,
        descripcion="Marca como expiradas las reservas vencidas sin pago vigente (E4).",
    ),
    "expirar_pagos": WorkerJob(
        nombre="expirar_pagos",
        intervalo_segundos=60,
        handler=ejecutar_expirar_pagos,
        descripcion="Consulta pasarela y cierra pagos pendientes vencidos (RN-PAG-13).",
    ),
    "reintentar_reembolsos": WorkerJob(
        nombre="reintentar_reembolsos",
        intervalo_segundos=300,
        handler=_crear_stub("reintentar_reembolsos"),
        descripcion="Reintenta reembolsos pendientes/fallidos (RN-CAN-10).",
    ),
    "enviar_notificaciones": WorkerJob(
        nombre="enviar_notificaciones",
        intervalo_segundos=60,
        handler=ejecutar_enviar_notificaciones,
        descripcion="Despacha correos pendientes de notificación (RN-NOT-02).",
    ),
    "conciliacion": WorkerJob(
        nombre="conciliacion",
        intervalo_segundos=3600,
        handler=ejecutar_job_conciliacion,
        descripcion="Ejecuta consultas de conciliación C1 a C8 (05 §10).",
    ),
}


def obtener_job(nombre: str) -> WorkerJob | None:
    """Obtiene un job registrado por nombre."""
    return JOBS_REGISTRADOS.get(nombre)


def listar_jobs() -> list[WorkerJob]:
    """Devuelve la lista ordenada de jobs registrados."""
    return list(JOBS_REGISTRADOS.values())
