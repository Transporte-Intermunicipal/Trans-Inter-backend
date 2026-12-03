import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password
from app.main import app
from app.models import ParametroSistema, Usuario


settings = get_settings()
database_url = make_url(settings.database_url)

assert database_url.database == "trans_inter", (
    "La base principal no es trans_inter. Se cancela la configuración."
)

TEST_DATABASE_URL = database_url.set(database="trans_inter_test")
assert TEST_DATABASE_URL.database == "trans_inter_test"


@pytest.fixture(scope="session")
def engine():
    test_engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def db(engine):
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(
        bind=connection,
        autoflush=False,
        autocommit=False,
        join_transaction_mode="create_savepoint",
    )

    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def security_parameters(db):
    parameters = {
        "password_longitud_min": "8",
        "login_intentos_max": "5",
        "login_bloqueo_min": "15",
        "token_acceso_min": "30",
        "token_recuperacion_min": "30",
    }

    for clave, valor in parameters.items():
        parametro = db.get(ParametroSistema, clave)

        if parametro is None:
            db.add(
                ParametroSistema(
                    clave=clave,
                    valor=valor,
                    tipo_dato="entero",
                    descripcion=f"Parámetro de pruebas: {clave}",
                )
            )
        else:
            parametro.valor = valor
            parametro.tipo_dato = "entero"

    db.flush()
    return parameters


@pytest.fixture
def correos_enviados(monkeypatch):
    enviados = []

    def correo_falso(destinatario, token):
        enviados.append({
            "destinatario": destinatario,
            "token": token,
        })

    monkeypatch.setattr(
        "app.api.v1.endpoints.auth.enviar_correo_recuperacion",
        correo_falso,
    )
    return enviados


@pytest.fixture
def client(db, security_parameters, correos_enviados):
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()


@pytest.fixture
def crear_usuario(db, security_parameters):
    def _crear_usuario(**datos):
        identificador = uuid.uuid4().hex[:12]

        valores = {
            "nombre": "Usuario de Prueba",
            "tipo_documento": "CC",
            "numero_documento": identificador.upper(),
            "correo": f"{identificador}@example.com",
            "telefono": "3001234567",
            "password_hash": hash_password("ClaveSegura123"),
            "rol": "pasajero",
            "estado": "activo",
            "intentos_fallidos": 0,
            "bloqueado_hasta": None,
            "ultimo_login_en": None,
            "terminos_aceptados_en": datetime.now(timezone.utc),
        }
        valores.update(datos)

        usuario = Usuario(**valores)
        db.add(usuario)
        db.flush()
        return usuario

    return _crear_usuario