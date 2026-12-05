from typing import Any, Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class Pagina(BaseModel, Generic[T]):
    """Respuesta paginada estándar para listados."""

    items: list[T]
    total: int
    pagina: int
    tamano: int


class ErrorOut(BaseModel):
    """Contrato estándar para errores de negocio."""

    detail: str
    codigo: str
    detalles: Any | None = None
