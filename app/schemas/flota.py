from datetime import date
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    field_validator,
    model_validator,
)

from app.schemas.catalogo import EnteroPositivoId, TerminalResumen
from app.services.catalogo_validaciones import normalizar_texto
from app.services.flota_validaciones import (
    normalizar_documento_conductor,
    normalizar_licencia,
    normalizar_telefono,
    validar_placa,
)

TipoDocumentoBusLiteral = Literal["soat", "revision_tecnomecanica", "tarjeta_operacion"]
EstadoBusLiteral = Literal["activo", "mantenimiento", "inactivo"]
EstadoConductorLiteral = Literal["activo", "inactivo", "suspendido"]
TipoDocumentoPersonaLiteral = Literal["CC", "CE", "PAS"]
OrigenAlertaLiteral = Literal["bus", "conductor"]


def _validar_capacidad_bus(valor: Any) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError("La capacidad debe ser un entero estricto")  # noqa: TRY004
    if valor < 1 or valor > 100:
        raise ValueError("La capacidad debe estar entre 1 y 100")
    return valor


def _normalizar_texto_campo(valor: str, max_len: int) -> str:
    limpio = normalizar_texto(valor)
    if not limpio:
        raise ValueError("El campo no puede estar vacío")
    if len(limpio) > max_len:
        raise ValueError(f"No puede superar {max_len} caracteres")
    return limpio


CapacidadBus = Annotated[int, BeforeValidator(_validar_capacidad_bus)]


class BusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    placa: str
    modelo: str
    terminal_actual_id: EnteroPositivoId
    capacidad: CapacidadBus

    @field_validator("placa")
    @classmethod
    def validar_y_normalizar_placa(cls, valor: str) -> str:
        return validar_placa(valor)

    @field_validator("modelo")
    @classmethod
    def validar_y_normalizar_modelo(cls, valor: str) -> str:
        return _normalizar_texto_campo(valor, 100)


class BusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    placa: str | None = None
    modelo: str | None = None

    @field_validator("placa")
    @classmethod
    def validar_y_normalizar_placa(cls, valor: str | None) -> str | None:
        return validar_placa(valor) if valor is not None else None

    @field_validator("modelo")
    @classmethod
    def validar_y_normalizar_modelo(cls, valor: str | None) -> str | None:
        return _normalizar_texto_campo(valor, 100) if valor is not None else None

    @model_validator(mode="after")
    def validar_no_vacio(self) -> "BusUpdate":
        if not self.model_fields_set:
            raise ValueError("Debe enviar al menos un campo para actualizar")
        for campo in self.model_fields_set:
            if getattr(self, campo) is None:
                raise ValueError(f"El campo {campo} no puede ser nulo")
        return self


class EstadoBusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    estado: EstadoBusLiteral


class UbicacionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    terminal_id: EnteroPositivoId


class SillaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    numero: str
    tipo: str


class DocumentoEstadoOut(BaseModel):
    tipo: TipoDocumentoBusLiteral
    numero: str | None
    fecha_vencimiento: date | None
    estado: str
    dias_restantes: int | None


class BusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    placa: str
    modelo: str
    estado: str
    terminal_actual: TerminalResumen
    capacidad: int


class BusDetalleOut(BusOut):
    documentos: list[DocumentoEstadoOut]


class DocumentoBusIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo: TipoDocumentoBusLiteral
    numero: str
    fecha_vencimiento: date

    @field_validator("numero")
    @classmethod
    def validar_numero(cls, valor: str) -> str:
        return _normalizar_texto_campo(valor, 50)


class DocumentoBusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numero: str | None = None
    fecha_vencimiento: date | None = None

    @field_validator("numero")
    @classmethod
    def validar_numero(cls, valor: str | None) -> str | None:
        return _normalizar_texto_campo(valor, 50) if valor is not None else None

    @model_validator(mode="after")
    def validar_no_vacio(self) -> "DocumentoBusUpdate":
        if not self.model_fields_set:
            raise ValueError("Debe enviar al menos un campo para actualizar")
        for campo in self.model_fields_set:
            if getattr(self, campo) is None:
                raise ValueError(f"El campo {campo} no puede ser nulo")
        return self


class DocumentoBusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    bus_id: int
    tipo: str
    numero: str
    fecha_vencimiento: date
    vigente: bool
    ultimo_de_su_tipo: bool


class ConductorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo_documento: TipoDocumentoPersonaLiteral
    numero_documento: str
    nombre: str
    telefono: str | None = None
    numero_licencia: str
    categoria_licencia: str
    vencimiento_licencia: date

    @field_validator("numero_documento")
    @classmethod
    def validar_documento(cls, valor: str) -> str:
        limpio = normalizar_documento_conductor(valor)
        if not limpio or len(limpio) > 20:
            raise ValueError("Número de documento inválido (1 a 20 caracteres)")
        return limpio

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str) -> str:
        return _normalizar_texto_campo(valor, 150)

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, valor: str | None) -> str | None:
        return normalizar_telefono(valor)

    @field_validator("numero_licencia")
    @classmethod
    def validar_licencia(cls, valor: str) -> str:
        limpio = normalizar_licencia(valor)
        if not limpio or len(limpio) > 30:
            raise ValueError("Número de licencia inválido (1 a 30 caracteres)")
        return limpio

    @field_validator("categoria_licencia")
    @classmethod
    def validar_categoria(cls, valor: str) -> str:
        limpio = _normalizar_texto_campo(valor, 10).upper()
        return limpio


class ConductorUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo_documento: TipoDocumentoPersonaLiteral | None = None
    numero_documento: str | None = None
    nombre: str | None = None
    telefono: str | None = None
    numero_licencia: str | None = None
    categoria_licencia: str | None = None
    vencimiento_licencia: date | None = None

    @field_validator("numero_documento")
    @classmethod
    def validar_documento(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        limpio = normalizar_documento_conductor(valor)
        if not limpio or len(limpio) > 20:
            raise ValueError("Número de documento inválido (1 a 20 caracteres)")
        return limpio

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str | None) -> str | None:
        return _normalizar_texto_campo(valor, 150) if valor is not None else None

    @field_validator("telefono")
    @classmethod
    def validar_telefono(cls, valor: str | None) -> str | None:
        return normalizar_telefono(valor)

    @field_validator("numero_licencia")
    @classmethod
    def validar_licencia(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        limpio = normalizar_licencia(valor)
        if not limpio or len(limpio) > 30:
            raise ValueError("Número de licencia inválido (1 a 30 caracteres)")
        return limpio

    @field_validator("categoria_licencia")
    @classmethod
    def validar_categoria(cls, valor: str | None) -> str | None:
        if valor is None:
            return None
        return _normalizar_texto_campo(valor, 10).upper()

    @model_validator(mode="after")
    def validar_no_vacio(self) -> "ConductorUpdate":
        if not self.model_fields_set:
            raise ValueError("Debe enviar al menos un campo para actualizar")
        obligatorios = {
            "tipo_documento",
            "numero_documento",
            "nombre",
            "numero_licencia",
            "categoria_licencia",
            "vencimiento_licencia",
        }
        for campo in self.model_fields_set & obligatorios:
            if getattr(self, campo) is None:
                raise ValueError(f"El campo {campo} no puede ser nulo")
        return self


class EstadoConductorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    estado: EstadoConductorLiteral


class LicenciaEstadoOut(BaseModel):
    estado: str
    dias_restantes: int


class ConductorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tipo_documento: str
    numero_documento: str
    nombre: str
    telefono: str | None
    numero_licencia: str
    categoria_licencia: str
    vencimiento_licencia: date
    estado: str


class ConductorDetalleOut(ConductorOut):
    licencia: LicenciaEstadoOut


class AlertaDocumentoOut(BaseModel):
    origen: OrigenAlertaLiteral
    entidad_id: int
    referencia: str
    documento: str
    fecha_vencimiento: date
    dias_restantes: int
