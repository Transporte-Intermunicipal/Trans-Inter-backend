from datetime import date, datetime
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.services.catalogo_validaciones import normalizar_texto

EstadoViajeLiteral = Literal["programado", "en_curso", "finalizado", "cancelado"]
EstadoOperacionLiteral = Literal["programado", "en_curso"]


class TerminalResumenViajeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    ciudad: str


class RutaViajeOut(BaseModel):
    id: int
    origen: TerminalResumenViajeOut
    destino: TerminalResumenViajeOut
    duracion_estimada_min: int
    precio: int


class BusViajeOut(BaseModel):
    id: int
    placa: str
    modelo: str
    capacidad: int


class ConductorViajeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    categoria_licencia: str


class ReprogramacionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    viaje_id: int
    salida_anterior: datetime
    salida_nueva: datetime
    motivo: str
    usuario_id: int
    creado_en: datetime


class ViajeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ruta_id: int = Field(gt=0)
    bus_id: int = Field(gt=0)
    conductor_id: int = Field(gt=0)
    salida_programada: AwareDatetime
    llegada_estimada: AwareDatetime | None = None


class ViajeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bus_id: int | None = Field(default=None, gt=0)
    conductor_id: int | None = Field(default=None, gt=0)
    llegada_estimada: AwareDatetime | None = None

    @model_validator(mode="after")
    def validar_no_vacio(self) -> "ViajeUpdate":
        if not self.model_fields_set:
            raise ValueError("Debe enviar al menos un campo para editar el viaje.")
        for campo in self.model_fields_set:
            if getattr(self, campo) is None:
                raise ValueError(f"El campo '{campo}' no puede ser nulo.")
        return self


class ReprogramarViajeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    salida_nueva: AwareDatetime
    llegada_estimada_nueva: AwareDatetime | None = None
    motivo: str = Field(min_length=5, max_length=300)

    @field_validator("motivo", mode="before")
    @classmethod
    def validar_motivo(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_texto(value)
        return value


class CancelarViajeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    motivo: str = Field(min_length=5, max_length=300)

    @field_validator("motivo", mode="before")
    @classmethod
    def validar_motivo(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_texto(value)
        return value


class ViajeOut(BaseModel):
    id: int
    estado: str
    ruta: RutaViajeOut
    bus: BusViajeOut
    conductor: ConductorViajeOut
    salida_programada: datetime
    llegada_estimada: datetime
    bloqueo_hasta: datetime
    salida_real: datetime | None
    llegada_real: datetime | None
    sillas_libres: int
    capacidad: int
    agotado: bool
    venta_abierta: bool
    retraso_min: int
    en_riesgo: bool
    motivo_cancelacion: str | None


class ViajeDetalleOut(ViajeOut):
    reprogramaciones: list[ReprogramacionOut] = []


class ReprogramarViajeOut(ViajeDetalleOut):
    diferencia_min: int
    habilita_reembolso_cien: bool


class BusDisponibleOut(BaseModel):
    id: int
    placa: str
    modelo: str
    capacidad: int
    terminal_actual_id: int


class ConductorDisponibleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    numero_documento: str
    categoria_licencia: str
    vencimiento_licencia: date
