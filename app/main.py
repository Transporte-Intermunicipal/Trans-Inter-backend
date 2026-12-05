
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import registrar_manejadores_error


settings = get_settings()

app = FastAPI(
    title="Trans Inter API",
    description="API del sistema de transporte Trans Inter",
    version="1.0.0",
)

registrar_manejadores_error(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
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
