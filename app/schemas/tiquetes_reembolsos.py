from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.consulta import ParadaItinerarioOut
from app.services.catalogo_validaciones import normalizar_texto

EstadoTiqueteLiteral = Literal[
    "emitido",
    "abordado",
    "no_presentado",
    "cancelado",
    "cancelado_por_empresa",
]
EstadoReembolsoLiteral = Literal[
    "pendiente",
    "solicitado",
    "aprobado",
    "fallido",
    "en_revision",
    "anulado",
]
MotivoReembolsoLiteral = Literal[
    "cancelacion_usuario",
    "cancelacion_empresa",
    "pago_tardio",
    "monto_inconsistente",
    "pago_duplicado",
]


class TiqueteOut(BaseModel):
    id: int
    compra_id: int
    viaje_id: int
    silla_viaje_id: int
    silla_numero: str
    codigo: str
    pasajero_nombre: str
    pasajero_tipo_documento: str
    pasajero_numero_documento: str
    precio: int
    estado: str
    abordado_en: datetime | None
    salida_programada: datetime
    origen_ciudad: str
    destino_ciudad: str
    creado_en: datetime


class TiqueteDetalleOut(TiqueteOut):
    ruta_nombre: str
    llegada_estimada: datetime
    viaje_estado: str
    paradas: list[ParadaItinerarioOut]


class AbordajeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    codigo: str = Field(min_length=1, max_length=40)

    @field_validator("codigo", mode="before")
    @classmethod
    def limpiar_codigo(cls, valor: object) -> object:
        if isinstance(valor, str):
            limpio = valor.strip()
            if not limpio:
                raise ValueError("El código del tiquete no puede estar vacío.")
            return limpio
        return valor


class AbordajeOut(BaseModel):
    tiquete_id: int
    viaje_id: int
    silla_numero: str
    pasajero_nombre: str
    pasajero_tipo_documento: str
    pasajero_numero_documento: str
    estado: str
    abordado_en: datetime


class TiqueteAbordajeItemOut(BaseModel):
    id: int
    compra_id: int
    silla_numero: str
    codigo: str
    pasajero_nombre: str
    pasajero_tipo_documento: str
    pasajero_numero_documento: str
    estado: str
    abordado_en: datetime | None


class CancelacionPreviewOut(BaseModel):
    tiquete_id: int
    precio_pagado: int
    minutos_antelacion: int
    regla_aplicada: str
    porcentaje_reembolso: float
    valor_reembolso: int
    advertencia_sin_reembolso: bool


class CancelarTiqueteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmado: bool = True


class CancelacionOut(BaseModel):
    cancelacion_id: int
    tiquete_id: int
    tiquete_estado: str
    compra_estado: str
    regla_aplicada: str
    minutos_antelacion: int
    porcentaje_reembolso: float
    valor_reembolso: int
    reembolso_id: int | None


class CancelarViajeResultadoOut(BaseModel):
    viaje_id: int
    estado: str
    motivo_cancelacion: str
    reservas_liberadas: int
    tiquetes_cancelados: int
    reembolsos_creados: int


class CambiarConductorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conductor_id: int = Field(gt=0)


class ReembolsoOut(BaseModel):
    id: int
    pago_id: int
    cancelacion_id: int | None
    compra_id: int
    motivo: str
    valor: int
    estado: str
    referencia_externa: str | None
    intentos: int
    fecha_solicitud: datetime | None
    fecha_resolucion: datetime | None
    creado_en: datetime


class ResolverReembolsoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accion: Literal["aprobar", "anular"]
    referencia_externa: str | None = Field(default=None, max_length=100)
    observacion: str = Field(min_length=5, max_length=300)

    @field_validator("referencia_externa", mode="before")
    @classmethod
    def limpiar_referencia(cls, valor: object) -> object:
        if isinstance(valor, str):
            limpio = valor.strip()
            return limpio or None
        return valor

    @field_validator("observacion", mode="before")
    @classmethod
    def limpiar_observacion(cls, valor: object) -> object:
        if isinstance(valor, str):
            return normalizar_texto(valor)
        return valor
