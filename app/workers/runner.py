import argparse
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, engine
from app.workers.locks import advisory_lock_job
from app.workers.registry import JOBS_REGISTRADOS, WorkerJob

logger = logging.getLogger(__name__)


def _ejecutar_job_seguro(
    job: WorkerJob,
    *,
    db_engine: Engine,
    session_factory: Callable[[], Session],
) -> bool:
    """Ejecuta un job protegido por advisory lock y aislando excepciones."""
    with advisory_lock_job(db_engine, job.nombre) as adquirido:
        if not adquirido:
            return True
        try:
            job.handler(session_factory)
            return True
        except Exception:
            logger.exception("Fallo en ejecución del job '%s'.", job.nombre)
            return False


def ejecutar_una_vez(
    nombre_job: str,
    *,
    db_engine: Engine | None = None,
    session_factory: Callable[[], Session] | None = None,
    jobs: dict[str, WorkerJob] | None = None,
) -> int:
    """Ejecuta una sola corrida del job indicado y devuelve código de salida."""
    catalogo = JOBS_REGISTRADOS if jobs is None else jobs
    job = catalogo.get(nombre_job)
    if job is None:
        disponibles = ", ".join(sorted(catalogo.keys()))
        print(
            f"Error: job desconocido '{nombre_job}'. Disponibles: {disponibles}",
            file=sys.stderr,
        )
        return 1

    target_engine = engine if db_engine is None else db_engine
    factory = SessionLocal if session_factory is None else session_factory
    ok = _ejecutar_job_seguro(
        job,
        db_engine=target_engine,
        session_factory=factory,
    )
    return 0 if ok else 1


def ejecutar_ciclo_jobs(
    *,
    nombres: Sequence[str] | None = None,
    db_engine: Engine | None = None,
    session_factory: Callable[[], Session] | None = None,
    jobs: dict[str, WorkerJob] | None = None,
) -> dict[str, str]:
    """Ejecuta una pasada secuencial de los jobs indicados (o todos) con advisory lock."""
    catalogo = JOBS_REGISTRADOS if jobs is None else jobs
    if nombres is None:
        objetivos = list(catalogo.values())
    else:
        objetivos = []
        for nombre in nombres:
            job = catalogo.get(nombre)
            if job is None:
                disponibles = ", ".join(sorted(catalogo.keys()))
                raise ValueError(
                    f"Job desconocido '{nombre}'. Disponibles: {disponibles}"
                )
            objetivos.append(job)

    target_engine = engine if db_engine is None else db_engine
    factory = SessionLocal if session_factory is None else session_factory
    resultados: dict[str, str] = {}
    for job in objetivos:
        ok = _ejecutar_job_seguro(
            job,
            db_engine=target_engine,
            session_factory=factory,
        )
        resultados[job.nombre] = "ok" if ok else "error"
    return resultados


@dataclass(slots=True)
class EmbeddedWorkerHandle:
    """Controlador del hilo embebido del worker dentro de la API."""

    stop_event: threading.Event
    thread: threading.Thread

    def detener(self, timeout: float = 5.0) -> None:
        self.stop_event.set()
        self.thread.join(timeout=timeout)


def iniciar_worker_embebido(
    *,
    db_engine: Engine | None = None,
    session_factory: Callable[[], Session] | None = None,
    jobs: dict[str, WorkerJob] | None = None,
    tick_segundos: float = 5.0,
    ejecutar_al_inicio: bool = True,
) -> EmbeddedWorkerHandle:
    """Inicia ejecutar_loop en un hilo daemon protegido por advisory locks."""
    stop_event = threading.Event()
    hilo = threading.Thread(
        target=ejecutar_loop,
        name="trans-inter-embedded-worker",
        daemon=True,
        kwargs={
            "db_engine": db_engine,
            "session_factory": session_factory,
            "jobs": jobs,
            "stop_event": stop_event,
            "tick_segundos": tick_segundos,
            "ejecutar_al_inicio": ejecutar_al_inicio,
        },
    )
    hilo.start()
    logger.info("Worker embebido iniciado (tick=%.1fs).", tick_segundos)
    return EmbeddedWorkerHandle(stop_event=stop_event, thread=hilo)


def ejecutar_loop(
    *,
    db_engine: Engine | None = None,
    session_factory: Callable[[], Session] | None = None,
    jobs: dict[str, WorkerJob] | None = None,
    stop_event: threading.Event | None = None,
    tick_segundos: float = 1.0,
    ejecutar_al_inicio: bool = True,
) -> None:
    """Bucle principal del worker con planificación periódica y apagado limpio."""
    catalogo = JOBS_REGISTRADOS if jobs is None else jobs
    evento = threading.Event() if stop_event is None else stop_event
    target_engine = engine if db_engine is None else db_engine
    factory = SessionLocal if session_factory is None else session_factory

    ahora_mono = time.monotonic()
    proxima = {
        nombre: ahora_mono if ejecutar_al_inicio else ahora_mono + job.intervalo_segundos
        for nombre, job in catalogo.items()
    }

    while not evento.is_set():
        ahora_mono = time.monotonic()
        for nombre, job in catalogo.items():
            if evento.is_set():
                break
            if ahora_mono >= proxima[nombre]:
                _ejecutar_job_seguro(
                    job,
                    db_engine=target_engine,
                    session_factory=factory,
                )
                proxima[nombre] = time.monotonic() + job.intervalo_segundos

        if evento.is_set():
            break

        if proxima:
            siguiente = min(proxima.values())
            espera = max(0.0, min(tick_segundos, siguiente - time.monotonic()))
        else:
            espera = tick_segundos
        evento.wait(timeout=espera)


def _construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Runner de tareas periódicas Trans-Inter")
    parser.add_argument(
        "--once",
        metavar="JOB",
        help="Ejecuta una única vez el job indicado y termina.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    args = _construir_parser().parse_args(argv)
    if args.once is not None:
        return ejecutar_una_vez(args.once)

    stop_event = threading.Event()

    def _manejar_senal(_signum: int, _frame: object) -> None:
        logger.info("Señal de parada recibida; finalizando ciclo actual del worker.")
        stop_event.set()

    for senal in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(senal, _manejar_senal)
        except (ValueError, OSError):
            pass

    ejecutar_loop(stop_event=stop_event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
