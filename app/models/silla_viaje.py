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


class SillaViaje(TimestampMixin, Base):
    __tablename__ = "silla_viaje"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    viaje_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("viaje.id", ondelete="RESTRICT", name="fk_silla_viaje_viaje_id"),
        nullable=False,
    )
    silla_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("silla.id", ondelete="RESTRICT", name="fk_silla_viaje_silla_id"),
        nullable=False,
    )
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'disponible'"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_silla_viaje"),
        UniqueConstraint("viaje_id", "silla_id", name="uq_silla_viaje_viaje_silla"),
        UniqueConstraint("viaje_id", "id", name="uq_silla_viaje_viaje_id"),
        CheckConstraint(
            "estado IN ('disponible','reservada','ocupada')",
            name="ck_silla_viaje_estado",
        ),
        Index("ix_silla_viaje_estado", "viaje_id", "estado"),
    )