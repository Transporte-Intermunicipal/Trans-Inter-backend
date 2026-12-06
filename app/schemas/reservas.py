from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.reserva_validaciones import (
    normalizar_documento_pasajero,
    normalizar_nombre_pasajero,
)

TipoDocumentoPasajeroLiteral = Literal["CC", "TI", "CE", "PAS", "RC"]
EstadoCompraFiltroLiteral = Literal[
    "pendiente",
    "pagada",
    "parcialmente_cancelada",
    "cancelada",
    "expirada",
    "abandonada",
]


class PasajeroReservaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    silla_viaje_id: int = Field(gt=0)
    pasajero_nombre: str = Field(min_length=2, max_length=150)
    pasajero_tipo_documento: TipoDocumentoPasajeroLiteral
    pasajero_numero_documento: str = Field(min_length=3, max_length=20)

    @field_validator("pasajero_nombre", mode="before")
    @classmethod
    def validar_nombre(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_nombre_pasajero(value)
        return value

    @field_validator("pasajero_numero_documento", mode="before")
    @classmethod
    def validar_documento(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_documento_pasajero(value)
        return value


class ReservaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    viaje_id: int = Field(gt=0)
    pasajeros: list[PasajeroReservaIn]


class DetalleReservaOut(BaseModel):
    id: int
    silla_viaje_id: int
    silla_numero: str
    pasajero_nombre: str
    pasajero_tipo_documento: str
    pasajero_numero_documento: str
    precio: int


class ReservaOut(BaseModel):
    id: int
    compra_id: int
    viaje_id: int
    estado: str
    motivo_cierre: str | None
    total: int
    creado_en: datetime
    fecha_expiracion: datetime
    segundos_restantes: int
    detalles: list[DetalleReservaOut]


class CompraViajeResumenOut(BaseModel):
    id: int
    ruta_id: int
    origen_ciudad: str
    destino_ciudad: str
    salida_programada: datetime
    llegada_estimada: datetime
    estado: str


class CompraOut(BaseModel):
    id: int
    usuario_id: int
    viaje_id: int
    estado: str
    total: int
    pagada_en: datetime | None
    creado_en: datetime
    actualizado_en: datetime


class CompraDetalleOut(CompraOut):
    viaje: CompraViajeResumenOut
    reserva: ReservaOut | None
    detalles: list[DetalleReservaOut]
