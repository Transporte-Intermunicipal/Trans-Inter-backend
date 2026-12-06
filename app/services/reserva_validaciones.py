from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.core.errors import ErrorNegocio
from app.services.catalogo_validaciones import normalizar_texto
from app.services.consulta_viajes_service import venta_abierta_publica

TIPOS_DOCUMENTO_PASAJERO = ("CC", "TI", "CE", "PAS", "RC")


def normalizar_nombre_pasajero(nombre: str) -> str:
    """Colapsa espacios del nombre del pasajero y valida longitud (2 a 150 chars)."""
    limpio = normalizar_texto(nombre)
    if len(limpio) < 2 or len(limpio) > 150:
        raise ValueError("El nombre del pasajero debe tener entre 2 y 150 caracteres.")
    return limpio


def normalizar_documento_pasajero(numero: str) -> str:
    """Elimina espacios y convierte a mayúsculas el documento (3 a 20 chars)."""
    limpio = "".join(numero.split()).upper()
    if len(limpio) < 3 or len(limpio) > 20:
        raise ValueError(
            "El número de documento debe tener entre 3 y 20 caracteres."
        )
    return limpio


def validar_cantidad_pasajeros(cantidad: int, max_pasajeros: int) -> None:
    """Valida que la reserva tenga entre 1 y PAR-05 pasajeros."""
    if cantidad < 1 or cantidad > max_pasajeros:
        raise ErrorNegocio(
            codigo="MAXIMO_PASAJEROS_EXCEDIDO",
            detail=f"La reserva admite entre 1 y {max_pasajeros} pasajeros.",
            status=422,
            detalles={"maximo": max_pasajeros, "recibidos": cantidad},
        )


def validar_unicidad_en_solicitud(pasajeros: Sequence[Any]) -> None:
    """Rechaza sillas repetidas o documentos repetidos dentro de una misma reserva."""
    sillas_vistas: set[int] = set()
    docs_vistos: set[tuple[str, str]] = set()

    for pasajero in pasajeros:
        silla_id = int(pasajero.silla_viaje_id)
        if silla_id in sillas_vistas:
            raise ErrorNegocio(
                codigo="SILLA_INVALIDA",
                detail="No se puede seleccionar la misma silla más de una vez.",
                status=422,
            )
        sillas_vistas.add(silla_id)

        clave_doc = (
            str(pasajero.pasajero_tipo_documento),
            str(pasajero.pasajero_numero_documento),
        )
        if clave_doc in docs_vistos:
            raise ErrorNegocio(
                codigo="DOCUMENTO_DUPLICADO_EN_RESERVA",
                detail="No puede repetirse el mismo documento de pasajero en la reserva.",
                status=422,
            )
        docs_vistos.add(clave_doc)


def calcular_fecha_expiracion_reserva(
    creado_en: datetime,
    duracion_min: int,
) -> datetime:
    """Calcula fecha_expiracion = creado_en + PAR-01 minutos en UTC."""
    base = (
        creado_en.replace(tzinfo=UTC)
        if creado_en.tzinfo is None
        else creado_en.astimezone(UTC)
    )
    return base + timedelta(minutes=duracion_min)


def calcular_segundos_restantes(
    fecha_expiracion: datetime,
    ahora: datetime,
) -> int:
    """Calcula segundos restantes hasta la expiración (mínimo 0)."""
    exp_utc = (
        fecha_expiracion.replace(tzinfo=UTC)
        if fecha_expiracion.tzinfo is None
        else fecha_expiracion.astimezone(UTC)
    )
    ahora_utc = (
        ahora.replace(tzinfo=UTC) if ahora.tzinfo is None else ahora.astimezone(UTC)
    )
    return max(0, int((exp_utc - ahora_utc).total_seconds()))


def calcular_total_reserva(precio_unitario: Decimal | int, cantidad: int) -> int:
    """Calcula el total entero en COP multiplicando precio unitario por cantidad."""
    return int(Decimal(precio_unitario)) * cantidad


def validar_ventana_venta_reserva(
    estado_viaje: str,
    salida_programada: datetime,
    ahora: datetime,
    cierre_antes_min: int,
    anticipacion_max_dias: int,
) -> None:
    """Exige viaje programado y dentro de (ahora + PAR-03, ahora + PAR-04]."""
    if not venta_abierta_publica(
        estado_viaje,
        salida_programada,
        ahora,
        cierre_antes_min,
        anticipacion_max_dias,
    ):
        raise ErrorNegocio(
            codigo="VIAJE_VENTA_CERRADA",
            detail="El viaje no está disponible para reservar en este momento.",
            status=422,
        )
