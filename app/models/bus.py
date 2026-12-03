from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Bus(TimestampMixin, Base):
    __tablename__ = "bus"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    placa: Mapped[str] = mapped_column(String(10), nullable=False)
    modelo: Mapped[str] = mapped_column(String(100), nullable=False)
    terminal_actual_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("terminal.id", ondelete="RESTRICT", name="fk_bus_terminal_actual_id"),
        nullable=False,
    )
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'activo'"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_bus"),
        UniqueConstraint("placa", name="uq_bus_placa"),
        CheckConstraint("placa = upper(placa)", name="ck_bus_placa"),
        CheckConstraint("estado IN ('activo','mantenimiento','inactivo')", name="ck_bus_estado"),
        Index("ix_bus_ubicacion", "terminal_actual_id", "estado"),
    )