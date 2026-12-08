import threading

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.main import app
from app.workers.registry import WorkerJob
from app.workers.runner import (
    EmbeddedWorkerHandle,
    ejecutar_ciclo_jobs,
    iniciar_worker_embebido,
)


def _settings_base(**overrides) -> Settings:
    data = {
        "DATABASE_URL": "postgresql+psycopg://u:p@localhost:5432/db",
        "SECRET_KEY": "clave_de_prueba_segura_con_suficiente_longitud_1234",
    }
    data.update(overrides)
    return Settings(_env_file=None, **data)


def test_EMB01_config_worker_embebido_y_cron_validacion():
    cfg = _settings_base()
    assert cfg.embedded_worker_enabled is False
    assert cfg.embedded_worker_tick_seconds == 5.0
    assert cfg.cron_secret is None

    cfg_render = _settings_base(
        EMBEDDED_WORKER_ENABLED=True,
        EMBEDDED_WORKER_TICK_SECONDS=10.0,
        CRON_SECRET="cron-secreto-largo",
    )
    assert cfg_render.embedded_worker_enabled is True
    assert cfg_render.embedded_worker_tick_seconds == 10.0
    assert cfg_render.cron_secret == "cron-secreto-largo"

    with pytest.raises(ValueError, match="EMBEDDED_WORKER_TICK_SECONDS"):
        _settings_base(EMBEDDED_WORKER_TICK_SECONDS=0)


def test_EMB02_ejecutar_ciclo_jobs_aisla_errores_y_valida_nombres(app_engine):
    corridas: list[str] = []

    def job_ok(_sf):
        corridas.append("ok")

    def job_fail(_sf):
        corridas.append("fail")
        raise RuntimeError("Fallo simulado en ciclo")

    catalogo = {
        "uno": WorkerJob(
            nombre="uno",
            intervalo_segundos=60,
            handler=job_ok,
            descripcion="Ok",
        ),
        "dos": WorkerJob(
            nombre="dos",
            intervalo_segundos=60,
            handler=job_fail,
            descripcion="Fail",
        ),
    }

    res = ejecutar_ciclo_jobs(
        db_engine=app_engine,
        session_factory=lambda: None,  # type: ignore[arg-type, return-value]
        jobs=catalogo,
    )
    assert res == {"uno": "ok", "dos": "error"}
    assert corridas == ["ok", "fail"]

    solo_uno = ejecutar_ciclo_jobs(
        nombres=["uno"],
        db_engine=app_engine,
        session_factory=lambda: None,  # type: ignore[arg-type, return-value]
        jobs=catalogo,
    )
    assert solo_uno == {"uno": "ok"}

    with pytest.raises(ValueError, match="Job desconocido"):
        ejecutar_ciclo_jobs(nombres=["no_existe"], jobs=catalogo)


def test_EMB03_iniciar_y_detener_worker_embebido_con_advisory_lock(app_engine):
    evento = threading.Event()

    def job_rapido(_sf):
        evento.set()

    catalogo = {
        "rapido": WorkerJob(
            nombre="rapido",
            intervalo_segundos=60,
            handler=job_rapido,
            descripcion="Señaliza ejecución",
        )
    }

    handle = iniciar_worker_embebido(
        db_engine=app_engine,
        session_factory=lambda: None,  # type: ignore[arg-type, return-value]
        jobs=catalogo,
        tick_segundos=0.05,
        ejecutar_al_inicio=True,
    )
    try:
        assert evento.wait(timeout=3.0) is True
        assert handle.thread.is_alive() is True
    finally:
        handle.detener(timeout=3.0)
    assert handle.thread.is_alive() is False


def test_EMB04_lifespan_inicia_y_detiene_worker_solo_cuando_esta_habilitado(
    monkeypatch,
):
    eventos: list[str] = []

    class _FakeHandle(EmbeddedWorkerHandle):
        def detener(self, timeout: float = 5.0) -> None:
            eventos.append("detenido")

    def _fake_iniciar(*, tick_segundos: float = 5.0, **_kwargs):
        eventos.append(f"iniciado:{tick_segundos}")
        return _FakeHandle(
            stop_event=threading.Event(),
            thread=threading.current_thread(),
        )

    monkeypatch.setattr("app.main.iniciar_worker_embebido", _fake_iniciar)

    monkeypatch.setenv("EMBEDDED_WORKER_ENABLED", "false")
    get_settings.cache_clear()
    with TestClient(app) as c_off:
        assert c_off.get("/health").status_code == 200
        assert app.state.embedded_worker is None
    assert eventos == []

    monkeypatch.setenv("EMBEDDED_WORKER_ENABLED", "true")
    monkeypatch.setenv("EMBEDDED_WORKER_TICK_SECONDS", "2.5")
    get_settings.cache_clear()
    try:
        with TestClient(app) as c_on:
            assert c_on.get("/health").status_code == 200
            assert app.state.embedded_worker is not None
        assert eventos == ["iniciado:2.5", "detenido"]
    finally:
        get_settings.cache_clear()


def test_EMB05_endpoint_cron_tick_protegido_y_funcional(client, monkeypatch):
    # Sin CRON_SECRET configurado -> 503 CRON_NO_CONFIGURADO
    monkeypatch.delenv("CRON_SECRET", raising=False)
    get_settings.cache_clear()
    try:
        r_no_cfg = client.post("/api/v1/internal/cron/tick")
        assert r_no_cfg.status_code == 503
        assert r_no_cfg.json()["codigo"] == "CRON_NO_CONFIGURADO"

        # Con CRON_SECRET configurado pero header faltante o inválido -> 401
        monkeypatch.setenv("CRON_SECRET", "secreto-render-cron-2026")
        get_settings.cache_clear()

        assert client.post("/api/v1/internal/cron/tick").status_code == 401
        r_bad = client.post(
            "/api/v1/internal/cron/tick",
            headers={"X-Cron-Secret": "incorrecto"},
        )
        assert r_bad.status_code == 401
        assert r_bad.json()["codigo"] == "CRON_SECRET_INVALIDO"

        # Job inexistente -> 404
        r_404 = client.post(
            "/api/v1/internal/cron/tick?job=no_existe",
            headers={"X-Cron-Secret": "secreto-render-cron-2026"},
        )
        assert r_404.status_code == 404
        assert r_404.json()["codigo"] == "JOB_NO_ENCONTRADO"

        # Ejecución válida de un job específico -> 200
        r_ok = client.post(
            "/api/v1/internal/cron/tick?job=expirar_reservas",
            headers={"X-Cron-Secret": "secreto-render-cron-2026"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json() == {
            "ejecutado": True,
            "jobs": {"expirar_reservas": "ok"},
        }
    finally:
        get_settings.cache_clear()
