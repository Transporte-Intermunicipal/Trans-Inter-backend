from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class TerminalConsultaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    ciudad: str


class ViajePublicoOut(BaseModel):
    id: int
    salida_programada: datetime
    llegada_estimada: datetime
    duracion_estimada_min: int
    precio: int
    origen: TerminalConsultaOut
    destino: TerminalConsultaOut
    bus_modelo: str
    capacidad: int
    sillas_libres: int
    agotado: bool


class ParadaItinerarioOut(BaseModel):
    orden: int
    tipo: str
    nombre: str
    minutos_desde_origen: int
    hora_estimada_paso: datetime
    es_estimada: bool = True


class ViajePublicoDetalleOut(ViajePublicoOut):
    venta_abierta: bool
    duracion_parada_min: int
    paradas: list[ParadaItinerarioOut]


class SillaMapaOut(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: int
    numero: str
    tipo: str
    estado: Literal["disponible", "reservada", "ocupada"]


class MapaSillasOut(BaseModel):
    viaje_id: int
    capacidad: int
    sillas_libres: int
    venta_abierta: bool
    sillas: list[SillaMapaOut]
