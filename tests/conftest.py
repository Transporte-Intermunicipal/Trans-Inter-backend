import uuid
from datetime import UTC, datetime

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
from app.utils.fechas import fijar_reloj

settings = get_settings()
database_url = make_url(settings.database_url)

if settings.test_database_url:
    TEST_DATABASE_URL = make_url(settings.test_database_url)
else:
    assert database_url.database == "trans_inter", (
        "La base principal no es trans_inter. Se cancela la configuración."
    )
    TEST_DATABASE_URL = database_url.set(database="trans_inter_test")

assert TEST_DATABASE_URL.database == "trans_inter_test", (
    "TEST_DATABASE_URL debe apuntar a trans_inter_test."
)

TEST_DATABASE_URL_APP = (
    make_url(settings.test_database_url_app)
    if settings.test_database_url_app
    else None
)
if TEST_DATABASE_URL_APP is not None:
    assert TEST_DATABASE_URL_APP.database == "trans_inter_test", (
        "TEST_DATABASE_URL_APP debe apuntar a trans_inter_test."
    )


@pytest.fixture(scope="session")
def engine():
    """Motor dueño de trans_inter_test para esquema, semillas y limpieza."""
    test_engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    yield test_engine
    test_engine.dispose()


@pytest.fixture(scope="session")
def app_engine(engine):
    """Motor de aplicación (trans_inter_app si está configurado; sino dueño)."""
    if TEST_DATABASE_URL_APP is None:
        yield engine
        return

    restricted_engine = create_engine(TEST_DATABASE_URL_APP, pool_pre_ping=True)
    yield restricted_engine
    restricted_engine.dispose()


@pytest.fixture
def db(app_engine):
    connection = app_engine.connect()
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


def _asegurar_parametros(
    db: Session,
    parameters: dict[str, tuple[str | None, str] | str],
) -> dict[str, str | None]:
    resultado: dict[str, str | None] = {}
    for clave, raw in parameters.items():
        if isinstance(raw, tuple):
            valor, tipo_dato = raw
        else:
            valor, tipo_dato = raw, "entero"

        parametro = db.get(ParametroSistema, clave)

        if parametro is None:
            db.add(
                ParametroSistema(
                    clave=clave,
                    valor=valor,
                    tipo_dato=tipo_dato,
                    descripcion=f"Parámetro de pruebas: {clave}",
                )
            )
        else:
            parametro.valor = valor
            parametro.tipo_dato = tipo_dato
        resultado[clave] = valor

    db.flush()
    return resultado


@pytest.fixture
def security_parameters(db):
    parameters = {
        "password_longitud_min": ("8", "entero"),
        "login_intentos_max": ("5", "entero"),
        "login_bloqueo_min": ("15", "entero"),
        "token_acceso_min": ("30", "entero"),
        "token_recuperacion_min": ("30", "entero"),
    }
    return _asegurar_parametros(db, parameters)


@pytest.fixture
def catalogo_parameters(db):
    """Garantiza parada_duracion_min = 20 (PAR-20) dentro de la transacción."""
    return _asegurar_parametros(db, {"parada_duracion_min": ("20", "entero")})


@pytest.fixture
def flota_parameters(db):
    """Garantiza PAR-17 y PAR-21 dentro de la transacción de prueba."""
    return _asegurar_parametros(
        db,
        {
            "licencias_habilitadas": ("C2,C3", "texto"),
            "documentos_alerta_dias": ("30", "entero"),
        },
    )


@pytest.fixture
def viajes_parameters(db):
    """Garantiza PAR-03, PAR-04, PAR-07, PAR-09, PAR-16 y PAR-18 dentro de la transacción."""
    return _asegurar_parametros(
        db,
        {
            "venta_cierre_antes_min": ("30", "entero"),
            "venta_anticipacion_max_dias": ("7", "entero"),
            "viaje_margen_min": ("30", "entero"),
            "viaje_inicio_anticipado_max_min": ("15", "entero"),
            "conduccion_max_horas_24h": (None, "decimal"),
            "reprogramacion_umbral_min": ("30", "entero"),
        },
    )


@pytest.fixture
def reloj_fijo():
    """Fija 'hoy' en Colombia al 2026-12-03 (mediodía en Bogotá) y restaura al salir."""
    fijo = datetime(2026, 12, 3, 17, 0, tzinfo=UTC)
    fijar_reloj(lambda: fijo)
    try:
        yield fijo.date()
    finally:
        fijar_reloj(None)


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
def client(
    db,
    security_parameters,
    catalogo_parameters,
    flota_parameters,
    viajes_parameters,
    correos_enviados,
):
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
            "terminos_aceptados_en": datetime.now(UTC),
        }
        valores.update(datos)

        usuario = Usuario(**valores)
        db.add(usuario)
        db.flush()
        return usuario

    return _crear_usuario
