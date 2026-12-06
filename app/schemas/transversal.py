from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

ActorTipoLiteral = Literal["usuario", "sistema", "pasarela"]
EstadoConciliacionLiteral = Literal["ok", "con_hallazgos"]


class AuditoriaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    actor_tipo: str
    usuario_id: int | None
    entidad: str
    entidad_id: int
    accion: str
    valores_anteriores: dict[str, Any] | list[Any] | None = None
    valores_nuevos: dict[str, Any] | list[Any] | None = None
    ip: str | None = None
    creado_en: datetime


class ConciliacionItemOut(BaseModel):
    codigo: str
    descripcion: str
    cantidad: int
    ids: list[int]


class ConciliacionOut(BaseModel):
    ejecutada_en: datetime
    estado_general: EstadoConciliacionLiteral
    consultas: list[ConciliacionItemOut]
