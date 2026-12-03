from datetime import date

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    Identity,
    Index,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Conductor(TimestampMixin, Base):
    __tablename__ = "conductor"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tipo_documento: Mapped[str] = mapped_column(String(10), nullable=False)
    numero_documento: Mapped[str] = mapped_column(String(20), nullable=False)
    nombre: Mapped[str] = mapped_column(String(150), nullable=False)
    telefono: Mapped[str | None] = mapped_column(String(20), nullable=True)
    numero_licencia: Mapped[str] = mapped_column(String(30), nullable=False)
    categoria_licencia: Mapped[str] = mapped_column(String(10), nullable=False)
    vencimiento_licencia: Mapped[date] = mapped_column(Date, nullable=False)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'activo'"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_conductor"),
        UniqueConstraint("tipo_documento", "numero_documento", name="uq_conductor_documento"),
        CheckConstraint("tipo_documento IN ('CC','CE','PAS')", name="ck_conductor_tipo_documento"),
        CheckConstraint("estado IN ('activo','inactivo','suspendido')", name="ck_conductor_estado"),
        Index("ix_conductor_vencimiento", "vencimiento_licencia"),
    )