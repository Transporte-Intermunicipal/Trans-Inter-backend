from dataclasses import dataclass

from fastapi import Query


@dataclass(frozen=True)
class Paginacion:
    """Parámetros de paginación validados."""

    pagina: int
    tamano: int

    @property
    def offset(self) -> int:
        return (self.pagina - 1) * self.tamano

    @property
    def limit(self) -> int:
        return self.tamano


def obtener_paginacion(
    pagina: int = Query(default=1, ge=1, description="Número de página (desde 1)"),
    tamano: int = Query(
        default=20,
        ge=1,
        le=100,
        description="Cantidad de registros por página",
    ),
) -> Paginacion:
    """Dependencia FastAPI para paginación estándar."""
    return Paginacion(pagina=pagina, tamano=tamano)
