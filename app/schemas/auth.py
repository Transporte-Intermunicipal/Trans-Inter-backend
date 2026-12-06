
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
    )

    nombre: str = Field(min_length=2, max_length=150)
    tipo_documento: Literal["CC", "CE", "PAS"]
    numero_documento: str = Field(min_length=3, max_length=20)
    correo: EmailStr
    telefono: str | None = Field(default=None, max_length=20)
    password: str = Field(min_length=1)

    aceptar_terminos: bool = Field(
        validation_alias="acepta_terminos"
    )

    @field_validator("nombre")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre es obligatorio")
        return value

    @field_validator("correo")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()

    @field_validator("numero_documento")
    @classmethod
    def normalize_document(cls, value: str) -> str:
        value = value.strip().upper()
        if not value:
            raise ValueError("El documento es obligatorio")
        return value

    @field_validator("telefono")
    @classmethod
    def normalize_phone(cls, value: str | None) -> str | None:
        return value.strip() if value else None


class LoginRequest(BaseModel):
    correo: EmailStr
    password: str

    @field_validator("correo")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nombre: str
    tipo_documento: str
    numero_documento: str
    correo: EmailStr
    telefono: str | None
    rol: str
    estado: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str = ""
    token_type: str = "bearer"
    expires_in: int
    usuario: UserResponse


class TokenPairOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    usuario: UserResponse | None = None


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1)


class VerifyEmailIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1)


class VerifyEmailOut(BaseModel):
    detail: str


class ResendVerificationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    correo: EmailStr

    @field_validator("correo")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class ForgotPasswordRequest(BaseModel):
    correo: EmailStr

    @field_validator("correo")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1)
    nueva_password: str = Field(min_length=1)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    password_actual: str = Field(min_length=1)
    nueva_password: str = Field(
        min_length=1,
        validation_alias="password_nueva",
    )


class MessageResponse(BaseModel):
    mensaje: str
