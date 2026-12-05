from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError


class ErrorNegocio(Exception):
    """Excepción de negocio con código estable y detalles estructurados."""

    def __init__(
        self,
        codigo: str,
        detail: str,
        status: int = 400,
        detalles: Any = None,
    ) -> None:
        self.codigo = codigo
        self.detail = detail
        self.status = status
        self.detalles = detalles
        super().__init__(detail)


def obtener_nombre_restriccion(error: IntegrityError) -> str | None:
    """Extrae el nombre de la restricción o índice único violado en PostgreSQL."""
    orig = getattr(error, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name:
        return constraint_name
    return None


def registrar_manejadores_error(app: FastAPI) -> None:
    """Registra el manejador global exclusivamente para ErrorNegocio."""

    @app.exception_handler(ErrorNegocio)
    async def manejar_error_negocio(
        request: Request,
        exc: ErrorNegocio,
    ) -> JSONResponse:
        contenido: dict[str, Any] = {
            "detail": exc.detail,
            "codigo": exc.codigo,
        }
        if exc.detalles is not None:
            contenido["detalles"] = exc.detalles
        return JSONResponse(status_code=exc.status, content=contenido)
