import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.rate_limit import configurar_rate_limiter, resetear_rate_limiter
from app.core.security import hash_password
from app.main import app
from app.models import ParametroSistema, PoliticaReembolso, Usuario
from app.services import notificacion_service
from app.utils.fechas import ahora_utc, fijar_reloj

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
        "token_refresh_dias": ("7", "entero"),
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
def consulta_parameters(db):
    """Garantiza PAR-03 y PAR-04 dentro de la transacción de prueba."""
    return _asegurar_parametros(
        db,
        {
            "venta_cierre_antes_min": ("30", "entero"),
            "venta_anticipacion_max_dias": ("7", "entero"),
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
def reservas_parameters(db):
    """Garantiza PAR-01, PAR-02, PAR-05 y PAR-06 dentro de la transacción."""
    return _asegurar_parametros(
        db,
        {
            "reserva_duracion_min": ("10", "entero"),
            "pago_gracia_min": ("10", "entero"),
            "compra_max_pasajeros": ("5", "entero"),
            "reservas_activas_max_usuario": ("1", "entero"),
        },
    )


@pytest.fixture
def pagos_parameters(db):
    """Garantiza PAR-02, PAR-10 y PAR-19 dentro de la transacción."""
    return _asegurar_parametros(
        db,
        {
            "pago_gracia_min": ("10", "entero"),
            "pago_intentos_max": ("3", "entero"),
            "pasarela_espera_max_min": ("10", "entero"),
        },
    )


@pytest.fixture
def admin_parametros_semilla(db):
    """Garantiza las 23 claves sembradas (PAR-01 a PAR-21) dentro de la transacción."""
    semillas: dict[str, tuple[str | None, str]] = {
        "reserva_duracion_min": ("10", "entero"),
        "pago_gracia_min": ("10", "entero"),
        "venta_cierre_antes_min": ("30", "entero"),
        "venta_anticipacion_max_dias": ("7", "entero"),
        "compra_max_pasajeros": ("5", "entero"),
        "reservas_activas_max_usuario": ("1", "entero"),
        "viaje_margen_min": ("30", "entero"),
        "abordaje_ventana_min": ("60", "entero"),
        "viaje_inicio_anticipado_max_min": ("15", "entero"),
        "pago_intentos_max": ("3", "entero"),
        "reembolso_reintentos_max": ("3", "entero"),
        "login_intentos_max": ("5", "entero"),
        "login_bloqueo_min": ("15", "entero"),
        "token_recuperacion_min": ("30", "entero"),
        "token_acceso_min": ("30", "entero"),
        "token_refresh_dias": ("7", "entero"),
        "password_longitud_min": ("8", "entero"),
        "conduccion_max_horas_24h": (None, "decimal"),
        "documentos_alerta_dias": ("30", "entero"),
        "reprogramacion_umbral_min": ("30", "entero"),
        "pasarela_espera_max_min": ("10", "entero"),
        "parada_duracion_min": ("20", "entero"),
        "licencias_habilitadas": ("C2,C3", "texto"),
    }
    return _asegurar_parametros(db, semillas)


@pytest.fixture
def politica_semilla(db):
    """Garantiza la política vigente base 1440/90, 120/50, 0/0 dentro de la transacción."""
    vigentes = list(
        db.scalars(
            select(PoliticaReembolso)
            .where(PoliticaReembolso.vigente_hasta.is_(None))
            .order_by(PoliticaReembolso.minutos_minimos.desc())
        ).all()
    )
    esperada = [(1440, Decimal(90)), (120, Decimal(50)), (0, Decimal(0))]
    actual = [(fila.minutos_minimos, Decimal(fila.porcentaje)) for fila in vigentes]
    if actual == esperada:
        return vigentes

    max_desde = db.scalar(select(func.max(PoliticaReembolso.vigente_desde)))
    ahora = ahora_utc()
    if max_desde is not None and ahora <= max_desde:
        ahora = max_desde + timedelta(microseconds=1)

    if vigentes:
        db.execute(
            update(PoliticaReembolso)
            .where(PoliticaReembolso.vigente_hasta.is_(None))
            .values(vigente_hasta=ahora)
        )

    nuevas = [
        PoliticaReembolso(
            minutos_minimos=minutos,
            porcentaje=porcentaje,
            vigente_desde=ahora,
            vigente_hasta=None,
        )
        for minutos, porcentaje in esperada
    ]
    db.add_all(nuevas)
    db.flush()
    return nuevas


@pytest.fixture
def reloj_fijo():
    """Fija 'hoy' en Colombia al 2026-12-03 (mediodía en Bogotá) y restaura al salir."""
    fijo = datetime(2026, 12, 3, 17, 0, tzinfo=UTC)
    fijar_reloj(lambda: fijo)
    try:
        yield fijo.date()
    finally:
        fijar_reloj(None)


@pytest.fixture(autouse=True)
def reset_rate_limiter_por_prueba():
    """Aísla contadores de rate limit entre pruebas sin desactivar RN-CUE-15."""
    configurar_rate_limiter()
    resetear_rate_limiter()
    yield
    resetear_rate_limiter()
    configurar_rate_limiter()


@pytest.fixture
def correos_enviados(monkeypatch):
    enviados = []
    encolar_original = notificacion_service.encolar_notificacion

    def encolar_y_capturar(
        db,
        *,
        tipo: str,
        destinatario: str,
        carga: dict,
        usuario_id: int | None = None,
    ):
        notif = encolar_original(
            db,
            tipo=tipo,
            destinatario=destinatario,
            carga=carga,
            usuario_id=usuario_id,
        )
        enlace = str(carga.get("enlace") or "")
        token = enlace.split("#token=", 1)[1] if "#token=" in enlace else ""
        if tipo == "recuperacion":
            enviados.append(
                {
                    "destinatario": destinatario,
                    "token": token,
                    "tipo": tipo,
                }
            )
        return notif

    monkeypatch.setattr(
        "app.services.auth_service.encolar_notificacion",
        encolar_y_capturar,
    )
    return enviados


@pytest.fixture
def client(
    db,
    security_parameters,
    catalogo_parameters,
    flota_parameters,
    consulta_parameters,
    viajes_parameters,
    reservas_parameters,
    pagos_parameters,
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
