import re
from collections.abc import Iterable
from datetime import date

from app.services.catalogo_validaciones import normalizar_texto

_REGEX_PLACA = re.compile(r"^[A-Z0-9]{5,10}$")
_REGEX_TELEFONO = re.compile(r"^[0-9+\-()\s]{1,20}$")
_REGEX_DIGITO = re.compile(r"\d")


def normalizar_placa(placa: str) -> str:
    """Quita espacios y guiones y convierte la placa a mayúsculas."""
    return "".join(placa.replace("-", " ").split()).upper()


def validar_placa(placa: str) -> str:
    """Normaliza y valida que la placa sea alfanumérica de 5 a 10 caracteres."""
    limpia = normalizar_placa(placa)
    if not _REGEX_PLACA.fullmatch(limpia):
        raise ValueError(
            "La placa debe tener entre 5 y 10 caracteres alfanuméricos sin símbolos."
        )
    return limpia


def parsear_categorias(raw: str | None) -> set[str]:
    """Convierte una cadena separada por comas en un conjunto de categorías en mayúsculas."""
    if not raw:
        return set()
    return {item.strip().upper() for item in raw.split(",") if item.strip()}


def categoria_habilitada(categoria: str, habilitadas: Iterable[str]) -> bool:
    """Comprueba si la categoría está habilitada sin distinguir mayúsculas."""
    cat = normalizar_texto(categoria).upper()
    if not cat:
        return False
    catalogo = {item.strip().upper() for item in habilitadas if item and item.strip()}
    return cat in catalogo


def generar_sillas(capacidad: int) -> list[dict[str, str]]:
    """Genera las N sillas estándar numeradas de '1' a 'N'."""
    if isinstance(capacidad, bool) or not isinstance(capacidad, int):
        raise ValueError("La capacidad debe ser un entero estricto.")  # noqa: TRY004
    if capacidad < 1 or capacidad > 100:
        raise ValueError("La capacidad del bus debe estar entre 1 y 100.")
    return [{"numero": str(num), "tipo": "estandar"} for num in range(1, capacidad + 1)]


def normalizar_documento_conductor(numero_documento: str) -> str:
    """Quita espacios internos/extremos del documento y lo pasa a mayúsculas."""
    return "".join(numero_documento.split()).upper()


def normalizar_licencia(numero_licencia: str) -> str:
    """Quita espacios internos/extremos del número de licencia y lo pasa a mayúsculas."""
    return "".join(numero_licencia.split()).upper()


def normalizar_telefono(telefono: str | None) -> str | None:
    """Normaliza y valida teléfono opcional (dígitos, espacios, +, -, paréntesis; máx. 20)."""
    if telefono is None:
        return None
    limpio = normalizar_texto(telefono)
    if not limpio:
        return None
    if not _REGEX_TELEFONO.fullmatch(limpio) or not _REGEX_DIGITO.search(limpio):
        raise ValueError(
            "El teléfono solo admite dígitos, espacios, +, - y paréntesis (máx. 20)."
        )
    return limpio


def documento_vigente(fecha_vencimiento: date, fecha_referencia: date) -> bool:
    """Un documento o licencia es vigente incluso el día exacto de su vencimiento."""
    return fecha_vencimiento >= fecha_referencia


def estado_documento(
    fecha_vencimiento: date | None,
    hoy: date,
    alerta_dias: int,
) -> tuple[str, int | None]:
    """Evalúa el estado ('vigente', 'por_vencer', 'vencido', 'sin_registro') y días."""
    if fecha_vencimiento is None:
        return "sin_registro", None
    dias_restantes = (fecha_vencimiento - hoy).days
    if dias_restantes < 0:
        return "vencido", dias_restantes
    if dias_restantes <= alerta_dias:
        return "por_vencer", dias_restantes
    return "vigente", dias_restantes
