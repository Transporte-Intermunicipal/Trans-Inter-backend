from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from app.services.admin_validaciones import (
    normalizar_correo,
    normalizar_documento,
    normalizar_nombre_usuario,
    validar_telefono_usuario,
)

RolAdminCreableLiteral = Literal["operador", "administrador"]
RolUsuarioFiltroLiteral = Literal["pasajero", "operador", "administrador"]
EstadoUsuarioFiltroLiteral = Literal["pendiente_verificacion", "activo", "inactivo"]
EstadoUsuarioCambioLiteral = Literal["activo", "inactivo"]
TipoDocumentoAdminLiteral = Literal["CC", "CE", "PAS"]


class UsuarioAdminIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo_documento: TipoDocumentoAdminLiteral
    numero_documento: str = Field(min_length=3, max_length=20)
    nombre: str = Field(min_length=2, max_length=150)
    correo: EmailStr
    telefono: str | None = Field(default=None, max_length=20)
    password: str = Field(min_length=1)
    rol: RolAdminCreableLiteral

    @field_validator("numero_documento", mode="before")
    @classmethod
    def validar_documento(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_documento(value)
        return value

    @field_validator("nombre", mode="before")
    @classmethod
    def validar_nombre(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_nombre_usuario(value)
        return value

    @field_validator("correo")
    @classmethod
    def validar_correo(cls, value: EmailStr) -> str:
        return normalizar_correo(str(value))

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, value: str | None) -> str | None:
        return validar_telefono_usuario(value)


class UsuarioAdminUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str | None = Field(default=None, min_length=2, max_length=150)
    telefono: str | None = Field(default=None, max_length=20)

    @field_validator("nombre", mode="before")
    @classmethod
    def validar_nombre(cls, value: object) -> object:
        if isinstance(value, str):
            return normalizar_nombre_usuario(value)
        return value

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, value: str | None) -> str | None:
        return validar_telefono_usuario(value)

    @model_validator(mode="after")
    def validar_no_vacio(self) -> "UsuarioAdminUpdate":
        if not self.model_fields_set:
            raise ValueError("Debe enviar al menos un campo para actualizar.")
        if "nombre" in self.model_fields_set and self.nombre is None:
            raise ValueError("El nombre no puede ser nulo.")
        return self


class EstadoUsuarioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    estado: EstadoUsuarioCambioLiteral


class UsuarioAdminOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tipo_documento: str
    numero_documento: str
    nombre: str
    correo: str
    telefono: str | None
    rol: str
    estado: str
    intentos_fallidos: int
    bloqueado_hasta: datetime | None
    ultimo_login_en: datetime | None
    creado_en: datetime
    actualizado_en: datetime


class ParametroOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    clave: str
    valor: str | None
    tipo_dato: str
    descripcion: str | None
    actualizado_por_id: int | None
    actualizado_en: datetime


class ParametroUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valor: str | None


class RangoPoliticaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minutos_minimos: int
    porcentaje: Decimal


class PoliticaReembolsoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rangos: list[RangoPoliticaIn]


class RangoPoliticaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    minutos_minimos: int
    porcentaje: float


class PoliticaReembolsoOut(BaseModel):
    vigente_desde: datetime
    rangos: list[RangoPoliticaOut]


class PoliticaHistorialItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    minutos_minimos: int
    porcentaje: float
    vigente_desde: datetime
    vigente_hasta: datetime
