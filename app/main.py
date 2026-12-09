
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import registrar_manejadores_error
from app.workers.runner import EmbeddedWorkerHandle, iniciar_worker_embebido

settings = get_settings()


@asynccontextmanager
async def lifespan(app_instance: FastAPI):
    cfg = get_settings()
    worker_handle: EmbeddedWorkerHandle | None = None
    if cfg.embedded_worker_enabled:
        worker_handle = iniciar_worker_embebido(
            tick_segundos=cfg.embedded_worker_tick_seconds
        )
    app_instance.state.embedded_worker = worker_handle
    try:
        yield
    finally:
        if worker_handle is not None:
            worker_handle.detener()


app = FastAPI(
    title="Trans Inter API",
    description="API del sistema de transporte Trans Inter",
    version="1.0.0",
    lifespan=lifespan,
)

registrar_manejadores_error(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(
    api_router,
    prefix="/api/v1",
)


@app.get("/", tags=["Inicio"])
def inicio():
    return {
        "mensaje": "API Trans Inter funcionando correctamente"
    }


@app.get("/health", tags=["Salud"])
def health():
    return {
        "estado": "ok",
        "servicio": "Trans Inter API",
    }
