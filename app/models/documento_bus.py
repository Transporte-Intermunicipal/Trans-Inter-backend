from datetime import date

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Identity,
    Index,
    PrimaryKeyConstraint,
    String,
    desc,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class DocumentoBus(TimestampMixin, Base):
    __tablename__ = "documento_bus"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    bus_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("bus.id", ondelete="RESTRICT", name="fk_documento_bus_bus_id"),
        nullable=False,
    )
    tipo: Mapped[str] = mapped_column(String(30), nullable=False)
    numero: Mapped[str] = mapped_column(String(50), nullable=False)
    fecha_vencimiento: Mapped[date] = mapped_column(Date, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_documento_bus"),
        CheckConstraint(
            "tipo IN ('soat','revision_tecnomecanica','tarjeta_operacion')",
            name="ck_documento_bus_tipo",
        ),
        Index("ix_documento_bus_vigencia", "bus_id", "tipo", desc("fecha_vencimiento")),
        Index("ix_documento_bus_vencimiento", "fecha_vencimiento"),
    )