from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import app


def test_cors_origins_list_normaliza_comas_espacios_y_slash_final():
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg://u:p@localhost/db",
        SECRET_KEY="x" * 32,
        EMAIL_PROVIDER="smtp",
        CORS_ORIGINS="https://trans-inter-frontend.vercel.app/, http://localhost:5173 ",
    )
    assert cfg.cors_origins_list == [
        "https://trans-inter-frontend.vercel.app",
        "http://localhost:5173",
    ]

    mini = FastAPI()
    mini.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @mini.get("/health")
    def ok():
        return {"ok": True}

    cli = TestClient(mini)
    res = cli.options(
        "/health",
        headers={
            "Origin": "https://trans-inter-frontend.vercel.app",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert res.status_code == 200
    assert (
        res.headers.get("access-control-allow-origin")
        == "https://trans-inter-frontend.vercel.app"
    )


def test_app_principal_usa_lista_cors_origins():
    cors_mw = next(m for m in app.user_middleware if m.cls is CORSMiddleware)
    assert isinstance(cors_mw.kwargs["allow_origins"], list)
    assert "http://localhost:5173" in cors_mw.kwargs["allow_origins"]
