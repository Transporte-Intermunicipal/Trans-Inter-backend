from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.services.catalogo_validaciones import normalizar_texto

INT32_MAX = 2_147_483_647
PRECIO_MAX = 9_999_999_999
DISTANCIA_MAX = Decimal("999999.99")


def _validar_entero_estricto(valor: Any, *, maximo: int = INT32_MAX) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError("Debe ser un número entero estricto")  # noqa: TRY004
    if valor <= 0 or valor > maximo:
        raise ValueError(f"Debe estar entre 1 y {maximo}")
    return valor


def _validar_id_positivo(valor: Any) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValueError("Debe ser un identificador entero válido")  # noqa: TRY004
    if valor <= 0:
        raise ValueError("El identificador debe ser mayor que cero")
    return valor


def _validar_precio_cop(valor: Any) -> int:
    return _validar_entero_estricto(valor, maximo=PRECIO_MAX)


def _validar_distancia_km(valor: Any) -> Decimal:
    if isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal)):
        raise ValueError("La distancia debe ser numérica")  # noqa: TRY004
    try:
        dec = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except InvalidOperation as exc:
        raise ValueError("Distancia numérica inválida") from exc
    if not dec.is_finite() or dec <= 0 or dec > DISTANCIA_MAX:
        raise ValueError(f"La distancia debe estar entre 0.01 y {DISTANCIA_MAX}")
    if dec != dec.quantize(Decimal("0.01")):
        raise ValueError("La distancia admite como máximo 2 decimales")
    return dec


def _validar_minutos_enteros(valor: Any) -> int:
    return _validar_entero_estricto(valor, maximo=INT32_MAX)


def _normalizar_y_validar_texto(valor: str, max_len: int) -> str:
    limpio = normalizar_texto(valor)
    if not limpio:
        raise ValueError("El texto no puede estar vacío")
    if len(limpio) > max_len:
        raise ValueError(f"No puede superar {max_len} caracteres")
    return limpio


EnteroPositivoId = Annotated[int, BeforeValidator(_validar_id_positivo)]
PrecioCOP = Annotated[int, BeforeValidator(_validar_precio_cop)]
DistanciaKm = Annotated[Decimal, BeforeValidator(_validar_distancia_km)]
MinutosEnteros = Annotated[int, BeforeValidator(_validar_minutos_enteros)]


class EstadoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    estado: Literal["activa", "inactiva"]


class TerminalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str
    ciudad: str
    departamento: str
    direccion: str

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str) -> str:
        return _normalizar_y_validar_texto(valor, 120)

    @field_validator("ciudad")
    @classmethod
    def validar_ciudad(cls, valor: str) -> str:
        return _normalizar_y_validar_texto(valor, 100)

    @field_validator("departamento")
    @classmethod
    def validar_departamento(cls, valor: str) -> str:
        return _normalizar_y_validar_texto(valor, 100)

    @field_validator("direccion")
    @classmethod
    def validar_direccion(cls, valor: str) -> str:
        return _normalizar_y_validar_texto(valor, 200)


class TerminalUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nombre: str | None = None
    ciudad: str | None = None
    departamento: str | None = None
    direccion: str | None = None

    @field_validator("nombre")
    @classmethod
    def validar_nombre(cls, valor: str | None) -> str | None:
        return _normalizar_y_validar_texto(valor, 120) if valor is not None else None

    @field_validator("ciudad")
    @classmethod
    def validar_ciudad(cls, valor: str | None) -> str | None:
        return _normalizar_y_validar_texto(valor, 100) if valor is not None else None

    @field_validator("departamento")
    @classmethod
    def validar_departamento(cls, valor: str | None) -> str | None:
        return _normalizar_y_validar_texto(valor, 100) if valor is not None else None

    @field_validator("direccion")
    @classmethod
    def validar_direccion(cls, valor: str | None) -> str | None:
        return _normalizar_y_validar_texto(valor, 200) if valor is not None else None

    @model_validator(mode="after")
    def validar_no_vacio(self) -> "TerminalUpdate":
        if not self.model_fields_set:
            raise ValueError("Debe enviar al menos un campo para actualizar")
        for campo in self.model_fields_set:
            if getattr(self, campo) is None:
                raise ValueError(f"El campo {campo} no puede ser nulo")
        return self


class TerminalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    ciudad: str
    departamento: str
    direccion: str
    estado: str


class TerminalResumen(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    ciudad: str


class RutaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    terminal_origen_id: EnteroPositivoId
    terminal_destino_id: EnteroPositivoId
    distancia_km: DistanciaKm
    duracion_estimada_min: MinutosEnteros
    precio: PrecioCOP


class RutaUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    distancia_km: DistanciaKm | None = None
    duracion_estimada_min: MinutosEnteros | None = None
    precio: PrecioCOP | None = None

    @model_validator(mode="after")
    def validar_no_vacio(self) -> "RutaUpdate":
        if not self.model_fields_set:
            raise ValueError("Debe enviar al menos un campo para actualizar")
        for campo in self.model_fields_set:
            if getattr(self, campo) is None:
                raise ValueError(f"El campo {campo} no puede ser nulo")
        return self


class RutaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    origen: TerminalResumen
    destino: TerminalResumen
    distancia_km: float
    duracion_estimada_min: int
    precio: int
    estado: str
    total_paradas: int

    @field_validator("precio", mode="before")
    @classmethod
    def precio_entero(cls, valor: Any) -> int:
        return int(valor)


class ParadaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo: str = Field(max_length=20)
    nombre: str = Field(max_length=200)
    terminal_id: EnteroPositivoId | None = None
    minutos_desde_origen: int

    @field_validator("minutos_desde_origen", mode="before")
    @classmethod
    def validar_minutos_tipo(cls, valor: Any) -> int:
        if isinstance(valor, bool) or not isinstance(valor, int):
            raise ValueError("minutos_desde_origen debe ser un entero estricto")  # noqa: TRY004
        if valor > INT32_MAX or valor < -INT32_MAX - 1:
            raise ValueError("minutos_desde_origen fuera del rango entero de 32 bits")
        return valor


class ParadasIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paradas: list[ParadaIn]


class ParadaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    orden: int
    tipo: str
    nombre: str
    terminal: TerminalResumen | None
    minutos_desde_origen: int
    duracion_min: int


class RutaDetalleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    origen: TerminalResumen
    destino: TerminalResumen
    distancia_km: float
    duracion_estimada_min: int
    precio: int
    estado: str
    paradas: list[ParadaOut]

    @field_validator("precio", mode="before")
    @classmethod
    def precio_entero(cls, valor: Any) -> int:
        return int(valor)
