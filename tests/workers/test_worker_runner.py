import logging
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from app.workers.locks import advisory_lock_job
from app.workers.registry import (
    JOBS_REGISTRADOS,
    WorkerJob,
    listar_jobs,
    obtener_job,
)
from app.workers.runner import ejecutar_loop, ejecutar_una_vez, main


def test_WK01_registro_exacto_5_jobs_y_frecuencias():
    esperados = {
        "expirar_reservas": 60,
        "expirar_pagos": 60,
        "reintentar_reembolsos": 300,
        "enviar_notificaciones": 60,
        "conciliacion": 3600,
    }
    assert {k: v.intervalo_segundos for k, v in JOBS_REGISTRADOS.items()} == esperados
    assert {j.nombre for j in listar_jobs()} == set(esperados.keys())
    assert obtener_job("expirar_reservas") is not None
    assert obtener_job("no_existe") is None


def test_WK02_cli_once_expirar_reservas_retorna_0(app_engine):
    assert main(["--once", "expirar_reservas"]) == 0
    assert (
        ejecutar_una_vez(
            "expirar_reservas",
            db_engine=app_engine,
            session_factory=lambda: None,  # type: ignore[arg-type, return-value]
        )
        == 0
    )
    backend_root = Path(__file__).resolve().parents[2]
    res = subprocess.run(
        [sys.executable, "-m", "app.workers.runner", "--once", "expirar_reservas"],
        cwd=backend_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_WK03_cli_once_inexistente_falla_con_codigo_distinto_cero(app_engine):
    assert ejecutar_una_vez("job_inexistente", db_engine=app_engine) == 1
    catalogo_falla = {
        "falla": WorkerJob(
            nombre="falla",
            intervalo_segundos=60,
            handler=lambda _sf: (_ for _ in ()).throw(RuntimeError("boom")),
            descripcion="Falla controlada",
        )
    }
    assert (
        ejecutar_una_vez(
            "falla",
            db_engine=app_engine,
            session_factory=lambda: None,  # type: ignore[arg-type, return-value]
            jobs=catalogo_falla,
        )
        == 1
    )
    backend_root = Path(__file__).resolve().parents[2]
    res = subprocess.run(
        [sys.executable, "-m", "app.workers.runner", "--once", "job_inexistente"],
        cwd=backend_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert "desconocido" in res.stderr.lower()


@pytest.mark.concurrencia
def test_WK04_advisory_lock_job_dos_conexiones_reales_omite_sin_bloquear(app_engine):
    with advisory_lock_job(app_engine, "expirar_reservas") as primero:
        assert primero is True
        with advisory_lock_job(app_engine, "expirar_reservas") as segundo:
            assert segundo is False


def test_WK05_advisory_lock_se_libera_al_finalizar_y_re_adquiere(app_engine):
    with advisory_lock_job(app_engine, "expirar_pagos") as primero:
        assert primero is True

    with advisory_lock_job(app_engine, "expirar_pagos") as siguiente:
        assert siguiente is True


def test_WK06_excepcion_en_job_se_registra_y_no_derriba_runner(app_engine, caplog):
    ejecuciones: list[str] = []
    stop_event = threading.Event()

    def job_malo(_sf):
        ejecuciones.append("malo")
        raise RuntimeError("Fallo aislado")

    def job_bueno(_sf):
        ejecuciones.append("bueno")
        stop_event.set()

    catalogo = {
        "job_malo": WorkerJob(
            nombre="job_malo",
            intervalo_segundos=60,
            handler=job_malo,
            descripcion="Falla controlada",
        ),
        "job_bueno": WorkerJob(
            nombre="job_bueno",
            intervalo_segundos=60,
            handler=job_bueno,
            descripcion="Continúa tras fallo",
        ),
    }

    with caplog.at_level(logging.ERROR):
        ejecutar_loop(
            db_engine=app_engine,
            jobs=catalogo,
            stop_event=stop_event,
            tick_segundos=0.05,
        )

    assert ejecuciones == ["malo", "bueno"]
    assert any("job_malo" in rec.message for rec in caplog.records)


def test_WK07_stop_event_detiene_loop_limpiamente(app_engine, monkeypatch):
    stop_event = threading.Event()
    catalogo = {
        "job_rapido": WorkerJob(
            nombre="job_rapido",
            intervalo_segundos=300,
            handler=lambda _sf: None,
            descripcion="Espera señal",
        )
    }
    hilo = threading.Thread(
        target=ejecutar_loop,
        kwargs={
            "db_engine": app_engine,
            "jobs": catalogo,
            "stop_event": stop_event,
            "tick_segundos": 5.0,
            "ejecutar_al_inicio": False,
        },
    )
    hilo.start()
    stop_event.set()
    hilo.join(timeout=2.0)
    assert not hilo.is_alive()

    # Cubrir main() en modo daemon sin bloquear
    monkeypatch.setattr(
        "app.workers.runner.ejecutar_loop",
        lambda *, stop_event, **_kw: stop_event.set(),
    )
    assert main([]) == 0


def test_WK08_docker_compose_define_servicio_worker():
    compose_path = Path(__file__).resolve().parents[3] / "Trans-Inter-infra" / "docker-compose.yml"
    contenido = compose_path.read_text(encoding="utf-8")
    assert "worker:" in contenido
    assert "app.workers.runner" in contenido
    assert "trans_inter_app" in contenido
