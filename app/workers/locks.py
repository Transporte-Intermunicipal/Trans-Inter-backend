import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)


def _clave_advisory(nombre_job: str) -> str:
    return f"trans_inter_worker:{nombre_job}"


@contextmanager
def advisory_lock_job(engine: Engine, nombre_job: str) -> Iterator[bool]:
    """Adquiere pg_try_advisory_lock no bloqueante para excluir corridas paralelas."""
    clave = _clave_advisory(nombre_job)
    conn = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    adquirido = False
    try:
        adquirido = bool(
            conn.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:clave))"),
                {"clave": clave},
            ).scalar()
        )
        if not adquirido:
            logger.info(
                "Job '%s' omitido: otra instancia mantiene el advisory lock.",
                nombre_job,
            )
            yield False
            return
        yield True
    finally:
        if adquirido:
            try:
                conn.execute(
                    text("SELECT pg_advisory_unlock(hashtext(:clave))"),
                    {"clave": clave},
                )
            except Exception:
                logger.exception(
                    "Error al liberar advisory lock del job '%s'.",
                    nombre_job,
                )
        conn.close()
