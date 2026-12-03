
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ParametroSistema


def obtener_parametro(
    db: Session,
    clave: str,
    tipo: type = int,
):
    """Lee un parámetro de configuración desde PostgreSQL."""

    parametro = db.scalar(
        select(ParametroSistema).where(
            ParametroSistema.clave == clave
        )
    )

    if parametro is None or parametro.valor is None:
        raise ValueError(f"No existe el parámetro del sistema: {clave}")

    try:
        return tipo(parametro.valor)
    except (ValueError, TypeError):
        raise ValueError(f"El parámetro {clave} tiene un valor inválido")


def obtener_parametros_seguridad(db: Session) -> dict:
    """Obtiene los parámetros de seguridad definidos en la base de datos."""

    claves = (
        "login_intentos_max",
        "login_bloqueo_min",
        "token_recuperacion_min",
        "token_acceso_min",
        "password_longitud_min",
    )

    return {
        clave: obtener_parametro(db, clave, int)
        for clave in claves
    }
