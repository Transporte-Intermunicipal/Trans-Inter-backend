import logging
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError

logger = logging.getLogger(__name__)

T = TypeVar("T")

TI_MENSAJES: dict[str, str] = {
    "TI001": "Transición de estado no permitida.",
    "TI002": "Se intentó modificar una columna inmutable.",
    "TI003": "La tabla auditoria es de solo inserción.",
    "TI004": "El estado de silla_viaje no coincide con su reserva o tiquete.",
    "TI005": "El viaje tiene sillas reservadas al cerrarse.",
    "TI006": "El viaje tiene tiquetes emitidos o abordados al cancelarse.",
    "TI007": "Operación sobre silla de un viaje que no está programado.",
    "TI008": "Detalle activo sobre una reserva que no está activa.",
    "TI009": "La silla no pertenece al viaje indicado.",
    "TI010": "El reembolso supera el precio del tiquete.",
    "TI011": "Pago sin monto cobrado para reembolsar.",
    "TI012": "El pago asociado al reembolso pertenece a otra compra.",
    "TI013": "El valor del reembolso no coincide con la cancelación.",
    "TI014": "Los reembolsos acumulados superan lo cobrado en la pasarela.",
    "TI015": "El estado del tiquete es incompatible con el estado del viaje.",
    "TI016": "Reserva con detalles fuera de rango o confirmada sin pago aprobado.",
    "TI017": "Compra con tiquetes fuera de rango o estado incompatible.",
    "TI018": "Cancelación incoherente con el estado del tiquete.",
    "TI019": "El bus no tiene sillas registradas.",
    "TI020": "La política de reembolso vigente no tiene el rango de 0 minutos.",
    "TI021": "Reembolso pago_duplicado sobre un pago que no duplica otro pago aprobado.",
}

_MAPA_UNICIDAD: dict[str, tuple[str, str]] = {
    "uq_detalle_reserva_silla_activa": (
        "SILLA_NO_DISPONIBLE",
        "La silla ya fue reservada por otro usuario.",
    ),
    "uq_tiquete_documento_viaje_vigente": (
        "PASAJERO_YA_TIENE_TIQUETE",
        "El pasajero ya tiene un tiquete vigente en este viaje.",
    ),
    "uq_pago_compra_pendiente": (
        "PAGO_EN_CURSO",
        "Ya existe un pago pendiente para esta compra.",
    ),
    "uq_ruta_origen_destino_activa": (
        "RUTA_DUPLICADA",
        "Ya existe una ruta activa entre esas terminales.",
    ),
    "uq_terminal_nombre_ciudad": (
        "TERMINAL_DUPLICADA",
        "Ya existe una terminal con ese nombre y ciudad.",
    ),
    "uq_usuario_correo_lower": (
        "USUARIO_DUPLICADO",
        "Ya existe un usuario registrado con ese correo.",
    ),
    "uq_usuario_documento": (
        "USUARIO_DUPLICADO",
        "Ya existe un usuario registrado con ese documento.",
    ),
    "uq_bus_placa": (
        "BUS_DUPLICADO",
        "Ya existe un bus registrado con esa placa.",
    ),
    "uq_conductor_documento": (
        "CONDUCTOR_DUPLICADO",
        "Ya existe un conductor registrado con ese documento.",
    ),
    "uq_viaje_bus_en_curso": (
        "BUS_EN_OTRO_VIAJE",
        "El bus ya tiene otro viaje en curso.",
    ),
    "uq_viaje_conductor_en_curso": (
        "CONDUCTOR_EN_OTRO_VIAJE",
        "El conductor ya tiene otro viaje en curso.",
    ),
}


class ErrorNegocio(Exception):
    """Excepción de negocio con código estable y detalles estructurados."""

    def __init__(
        self,
        codigo: str,
        detail: str,
        status: int = 400,
        detalles: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.codigo = codigo
        self.detail = detail
        self.status = status
        self.detalles = detalles
        self.headers = headers
        super().__init__(detail)


def obtener_nombre_restriccion(error: DBAPIError) -> str | None:
    """Extrae el nombre de la restricción o índice violado en PostgreSQL."""
    orig = getattr(error, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name:
        return constraint_name
    return None


def obtener_sqlstate(error: BaseException) -> str | None:
    """Extrae el código SQLSTATE de una excepción DBAPI/psycopg."""
    orig = getattr(error, "orig", None)
    for obj in (orig, error):
        if obj is None:
            continue
        for attr in ("sqlstate", "pgcode"):
            val = getattr(obj, attr, None)
            if isinstance(val, str) and val:
                return val
    return None


def traducir_error_db(error: DBAPIError) -> ErrorNegocio:
    """Traduce un error SQLSTATE de PostgreSQL (05 §11) a ErrorNegocio."""
    sqlstate = obtener_sqlstate(error)
    restriccion = obtener_nombre_restriccion(error)

    if sqlstate == "23P01":
        if restriccion == "ex_viaje_conductor_sin_cruce":
            return ErrorNegocio(
                codigo="CRUCE_HORARIO_CONDUCTOR",
                detail="El conductor ya tiene un viaje programado que cruza con ese horario.",
                status=409,
            )
        return ErrorNegocio(
            codigo="CRUCE_HORARIO_BUS",
            detail="El bus ya tiene un viaje programado que cruza con ese horario.",
            status=409,
        )

    if sqlstate == "55P03":
        return ErrorNegocio(
            codigo="BLOQUEO_AGOTADO",
            detail="No se pudo adquirir bloqueo a tiempo; intente nuevamente.",
            status=503,
        )

    if sqlstate == "23505":
        if restriccion in _MAPA_UNICIDAD:
            codigo, mensaje = _MAPA_UNICIDAD[restriccion]
            return ErrorNegocio(codigo=codigo, detail=mensaje, status=409)
        return ErrorNegocio(
            codigo="CONFLICTO_UNICIDAD",
            detail="Ya existe un registro conflictivo en el sistema.",
            status=409,
        )

    if sqlstate == "23514":
        return ErrorNegocio(
            codigo="VALIDACION",
            detail="Los datos incumplen las restricciones de integridad del sistema.",
            status=422,
        )

    if sqlstate == "23503":
        return ErrorNegocio(
            codigo="REFERENCIA_INVALIDA",
            detail="La referencia indicada no existe en el sistema.",
            status=422,
        )

    if sqlstate == "TI014":
        return ErrorNegocio(
            codigo="REEMBOLSO_SUPERA_COBRADO",
            detail="Los reembolsos acumulados superan lo cobrado en la pasarela.",
            status=409,
        )

    if sqlstate and sqlstate in TI_MENSAJES:
        logger.error(
            "Violación de invariante de base de datos %s (%s): %s",
            sqlstate,
            restriccion,
            TI_MENSAJES[sqlstate],
            extra={"sqlstate": sqlstate, "restriccion": restriccion},
        )
        return ErrorNegocio(
            codigo="ERROR_INTERNO_BD",
            detail=TI_MENSAJES[sqlstate],
            status=500,
            detalles={"sqlstate": sqlstate},
        )

    if sqlstate in ("40P01", "40001"):
        logger.warning(
            "Conflicto transaccional %s no resuelto tras reintentos.",
            sqlstate,
            extra={"sqlstate": sqlstate},
        )
        return ErrorNegocio(
            codigo="CONFLICTO_CONCURRENCIA",
            detail="Conflicto temporal de concurrencia; intente nuevamente.",
            status=503,
        )

    logger.error(
        "Error DBAPI no mapeado (%s / %s)",
        sqlstate,
        restriccion,
        exc_info=error,
    )
    return ErrorNegocio(
        codigo="ERROR_INTERNO_BD",
        detail="Error interno de persistencia.",
        status=500,
        detalles={"sqlstate": sqlstate} if sqlstate else None,
    )


def ejecutar_con_reintento(
    operacion: Callable[[], T],
    *,
    on_retry: Callable[[], None] | None = None,
    max_reintentos: int = 3,
) -> T:
    """Reintenta operaciones ante deadlock (40P01) o serialización (40001)."""
    intento = 0
    while True:
        try:
            return operacion()
        except DBAPIError as error:
            sqlstate = obtener_sqlstate(error)
            if sqlstate in ("40P01", "40001") and intento < max_reintentos - 1:
                intento += 1
                if on_retry is not None:
                    on_retry()
                continue
            raise


def registrar_manejadores_error(app: FastAPI) -> None:
    """Registra manejadores globales para ErrorNegocio y DBAPIError."""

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
        return JSONResponse(
            status_code=exc.status,
            content=contenido,
            headers=exc.headers,
        )

    @app.exception_handler(DBAPIError)
    async def manejar_error_dbapi(
        request: Request,
        exc: DBAPIError,
    ) -> JSONResponse:
        traducido = traducir_error_db(exc)
        contenido: dict[str, Any] = {
            "detail": traducido.detail,
            "codigo": traducido.codigo,
        }
        if traducido.detalles is not None:
            contenido["detalles"] = traducido.detalles
        return JSONResponse(status_code=traducido.status, content=contenido)


__all__ = [
    "TI_MENSAJES",
    "ErrorNegocio",
    "IntegrityError",
    "ejecutar_con_reintento",
    "obtener_nombre_restriccion",
    "obtener_sqlstate",
    "registrar_manejadores_error",
    "traducir_error_db",
]
