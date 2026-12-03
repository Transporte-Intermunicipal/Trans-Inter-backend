from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Usuario(TimestampMixin, Base):
    __tablename__ = "usuario"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tipo_documento: Mapped[str] = mapped_column(String(10), nullable=False)
    numero_documento: Mapped[str] = mapped_column(String(20), nullable=False)
    nombre: Mapped[str] = mapped_column(String(150), nullable=False)
    correo: Mapped[str] = mapped_column(String(254), nullable=False)
    telefono: Mapped[str | None] = mapped_column(String(20), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    rol: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'pasajero'"),
    )
    estado: Mapped[str] = mapped_column(String(30), nullable=False)
    intentos_fallidos: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    bloqueado_hasta: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    ultimo_login_en: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    terminos_aceptados_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_usuario"),
        UniqueConstraint("tipo_documento", "numero_documento", name="uq_usuario_documento"),
        CheckConstraint("tipo_documento IN ('CC','CE','PAS')", name="ck_usuario_tipo_documento"),
        CheckConstraint("rol IN ('pasajero','operador','administrador')", name="ck_usuario_rol"),
        CheckConstraint(
            "estado IN ('pendiente_verificacion','activo','inactivo')",
            name="ck_usuario_estado",
        ),
        CheckConstraint("intentos_fallidos >= 0", name="ck_usuario_intentos"),
        CheckConstraint(
            "correo ~ '^[^@[:space:]]+@[^@[:space:]]+$'",
            name="ck_usuario_correo",
        ),
        Index("uq_usuario_correo_lower", text("lower(correo)"), unique=True),
    )