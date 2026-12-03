from datetime import datetime, timezone
from decimal import Decimal
import re
import sys

from pwdlib import PasswordHash
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models import (
    ParametroSistema,
    PoliticaReembolso,
    Terminal,
    Usuario,
)


class SeedSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: str
    INITIAL_ADMIN_NOMBRE: str = "Administrador Inicial"
    INITIAL_ADMIN_CORREO: str = "admin@transinter.com"
    INITIAL_ADMIN_TIPO_DOCUMENTO: str = "CC"
    INITIAL_ADMIN_NUMERO_DOCUMENTO: str = "1000000000"
    INITIAL_ADMIN_PASSWORD: str


PARAMETROS_BASE = [
    ("reserva_duracion_min", "10", "entero", "PAR-01 Duracion de la reserva de sillas (minutos)"),
    ("pago_gracia_min", "10", "entero", "PAR-02 Gracia por pago pendiente al vencer la reserva (minutos)"),
    ("venta_cierre_antes_min", "30", "entero", "PAR-03 Cierre de venta antes de la salida (minutos)"),
    ("venta_anticipacion_max_dias", "7", "entero", "PAR-04 Anticipacion maxima de venta (dias)"),
    ("compra_max_pasajeros", "5", "entero", "PAR-05 Maximo de pasajeros por compra"),
    ("reservas_activas_max_usuario", "1", "entero", "PAR-06 Reservas activas simultaneas por usuario"),
    ("viaje_margen_min", "30", "entero", "PAR-07 Margen entre viajes de un mismo bus o conductor (minutos)"),
    ("abordaje_ventana_min", "60", "entero", "PAR-08 Ventana de abordaje antes de la salida (minutos)"),
    ("viaje_inicio_anticipado_max_min", "15", "entero", "PAR-09 Inicio anticipado maximo de un viaje (minutos)"),
    ("pago_intentos_max", "3", "entero", "PAR-10 Intentos de pago por reserva"),
    ("reembolso_reintentos_max", "3", "entero", "PAR-11 Reintentos de un reembolso fallido"),
    ("login_intentos_max", "5", "entero", "PAR-12 Intentos de login fallidos antes de bloquear"),
    ("login_bloqueo_min", "15", "entero", "PAR-12 Duracion del bloqueo de cuenta (minutos)"),
    ("token_recuperacion_min", "30", "entero", "PAR-13 Validez del token de recuperacion y de verificacion (minutos)"),
    ("token_acceso_min", "30", "entero", "PAR-14 Vigencia del token de acceso (minutos)"),
    ("token_refresh_dias", "7", "entero", "PAR-14 Vigencia del refresh token (dias)"),
    ("password_longitud_min", "8", "entero", "PAR-15 Longitud minima de contrasena"),
    ("conduccion_max_horas_24h", None, "decimal", "PAR-16 Maximo de horas de conduccion en 24 h. Sin valor por defecto: vacio = no se valida (RN-FLO-08)"),
    ("documentos_alerta_dias", "30", "entero", "PAR-17 Alerta de vencimiento de documentos (dias antes)"),
    ("reprogramacion_umbral_min", "30", "entero", "PAR-18 Cambio de horario que se considera reprogramacion (minutos)"),
    ("pasarela_espera_max_min", "10", "entero", "PAR-19 Espera maxima de la respuesta de la pasarela (minutos)"),
    ("parada_duracion_min", "20", "entero", "PAR-20 Duracion de cada parada de una ruta (minutos)"),
    ("licencias_habilitadas", "C2,C3", "texto", "PAR-21 Categorias de licencia habilitadas para conducir buses, separadas por coma"),
]

POLITICA_BASE = [
    {"minutos_minimos": 1440, "porcentaje": Decimal("90.00")},
    {"minutos_minimos": 120, "porcentaje": Decimal("50.00")},
    {"minutos_minimos": 0, "porcentaje": Decimal("0.00")},
]

TERMINALES_BASE = [
    {
        "nombre": "Terminal de Transporte Salitre",
        "ciudad": "Bogota",
        "departamento": "Cundinamarca",
        "direccion": "Diagonal 23 # 69A-55",
        "estado": "activa",
    },
    {
        "nombre": "Terminal del Norte",
        "ciudad": "Medellin",
        "departamento": "Antioquia",
        "direccion": "Carrera 64C # 78-580",
        "estado": "activa",
    },
    {
        "nombre": "Terminal del Sur",
        "ciudad": "Medellin",
        "departamento": "Antioquia",
        "direccion": "Carrera 65 # 8B-91",
        "estado": "activa",
    },
    {
        "nombre": "Terminal de Transportes de Cali",
        "ciudad": "Cali",
        "departamento": "Valle del Cauca",
        "direccion": "Calle 30N # 2AN-29",
        "estado": "activa",
    },
    {
        "nombre": "Terminal de Transportes de Bucaramanga",
        "ciudad": "Bucaramanga",
        "departamento": "Santander",
        "direccion": "Transversal Metropolitana # 68-115",
        "estado": "activa",
    },
    {
        "nombre": "Terminal Metropolitana de Transportes",
        "ciudad": "Barranquilla",
        "departamento": "Atlantico",
        "direccion": "Calle Murillo # 10 Sur-15",
        "estado": "activa",
    },
]


def validar_password_admin(password: str) -> None:
    if (
        len(password) < 8
        or not re.search(r"[A-Z]", password)
        or not re.search(r"[a-z]", password)
        or not re.search(r"[0-9]", password)
    ):
        raise ValueError(
            "INITIAL_ADMIN_PASSWORD debe cumplir PAR-15: minimo 8 caracteres, "
            "al menos una mayuscula, una minuscula y un numero."
        )


def run_seed() -> None:
    settings = SeedSettings()
    validar_password_admin(settings.INITIAL_ADMIN_PASSWORD)

    password_hasher = PasswordHash.recommended()
    admin_hash = password_hasher.hash(settings.INITIAL_ADMIN_PASSWORD)

    engine = create_engine(settings.DATABASE_URL, future=True)

    with engine.begin() as conn:
        conn.execute(text("SET TIME ZONE 'UTC'"))

        # 1. Parametros del sistema (PAR-01 a PAR-21)
        stmt_params = (
            pg_insert(ParametroSistema)
            .values([
                {
                    "clave": clave,
                    "valor": valor,
                    "tipo_dato": tipo_dato,
                    "descripcion": descripcion,
                }
                for clave, valor, tipo_dato, descripcion in PARAMETROS_BASE
            ])
            .on_conflict_do_nothing(index_elements=["clave"])
        )
        res_params = conn.execute(stmt_params)

        # 2. Politica de reembolso base (en la misma transaccion por ctrg_politica_cobertura)
        stmt_politica = (
            pg_insert(PoliticaReembolso)
            .values(POLITICA_BASE)
            .on_conflict_do_nothing(
                index_elements=["minutos_minimos"],
                index_where=text("vigente_hasta IS NULL"),
            )
        )
        res_politica = conn.execute(stmt_politica)

        # 3. Administrador inicial (RN-CUE-06)
        stmt_admin = (
            pg_insert(Usuario)
            .values(
                tipo_documento=settings.INITIAL_ADMIN_TIPO_DOCUMENTO,
                numero_documento=settings.INITIAL_ADMIN_NUMERO_DOCUMENTO,
                nombre=settings.INITIAL_ADMIN_NOMBRE,
                correo=settings.INITIAL_ADMIN_CORREO.strip().lower(),
                password_hash=admin_hash,
                rol="administrador",
                estado="activo",
                terminos_aceptados_en=datetime.now(timezone.utc),
            )
            .on_conflict_do_nothing()
        )
        res_admin = conn.execute(stmt_admin)

        # 4. Terminales base
        stmt_terminales = (
            pg_insert(Terminal)
            .values(TERMINALES_BASE)
            .on_conflict_do_nothing(index_elements=["ciudad", "nombre"])
        )
        res_terminales = conn.execute(stmt_terminales)

        # Conteo actual en BD para verificacion
        total_params = conn.execute(select(func.count()).select_from(ParametroSistema)).scalar_one()
        total_politica = conn.execute(
            select(func.count()).select_from(PoliticaReembolso).where(PoliticaReembolso.vigente_hasta.is_(None))
        ).scalar_one()
        total_admins = conn.execute(
            select(func.count()).select_from(Usuario).where(Usuario.rol == "administrador", Usuario.estado == "activo")
        ).scalar_one()
        total_terminales = conn.execute(select(func.count()).select_from(Terminal)).scalar_one()

    print("Seed completado:")
    print(f"  - parametro_sistema : +{res_params.rowcount} insertados (total: {total_params})")
    print(f"  - politica_reembolso: +{res_politica.rowcount} insertados (vigentes: {total_politica})")
    print(f"  - admin inicial     : +{res_admin.rowcount} insertado  (admins activos: {total_admins})")
    print(f"  - terminal          : +{res_terminales.rowcount} insertados (total: {total_terminales})")


if __name__ == "__main__":
    try:
        run_seed()
    except Exception as exc:
        print(f"Error ejecutando seed: {exc}", file=sys.stderr)
        sys.exit(1)