from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.catalogo_validaciones import normalizar_texto

MetodoPagoLiteral = Literal["tarjeta", "pse"]
EstadoWebhookPasarelaLiteral = Literal["aprobado", "rechazado"]
MotivoRevisionLiteral = Literal["monto_inconsistente", "pago_duplicado"]
AccionSimulacionLiteral = Literal["aprobar", "rechazar", "monto_inconsistente"]


class IniciarPagoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metodo: MetodoPagoLiteral


class SimularPagoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accion: AccionSimulacionLiteral


class PagoOut(BaseModel):
    id: int
    compra_id: int
    referencia_externa: str
    metodo: str
    valor: int
    monto_pasarela: Decimal | int | float | None = None
    estado: str
    numero_intento: int
    fecha_expiracion: datetime
    fecha_pago: datetime | None = None
    url_pago: str | None = None


class ResumenPagosCompraOut(BaseModel):
    compra_id: int
    puede_reintentar: bool
    intentos_usados: int
    intentos_restantes: int
    pago_en_verificacion: bool
    pagos: list[PagoOut]


class WebhookPasarelaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    referencia_externa: str = Field(min_length=1, max_length=100)
    estado: EstadoWebhookPasarelaLiteral
    monto_pasarela: Decimal = Field(gt=0)
    codigo_autorizacion: str | None = Field(default=None, max_length=100)
    evento_id: str | None = Field(default=None, max_length=100)

    @field_validator("referencia_externa", mode="before")
    @classmethod
    def limpiar_referencia(cls, value: object) -> object:
        if isinstance(value, str):
            limpio = value.strip()
            if not limpio:
                raise ValueError("referencia_externa no puede estar vacía.")
            return limpio
        return value


class WebhookResultadoOut(BaseModel):
    procesado: bool
    idempotente: bool
    accion: str
    pago_estado: str
    tiquetes_emitidos: int = 0
    reembolso_id: int | None = None


class PagoRevisionOut(BaseModel):
    id: int
    compra_id: int
    referencia_externa: str
    metodo: str
    valor: int
    monto_pasarela: Decimal | int | float | None = None
    estado: str
    motivo_revision: MotivoRevisionLiteral
    creado_en: datetime
    fecha_pago: datetime | None = None
    compra_estado: str


class ResolucionRevisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observacion: str = Field(min_length=5, max_length=300)

    @field_validator("observacion", mode="before")
    @classmethod
    def normalizar_observacion(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_texto(value)
        return value
