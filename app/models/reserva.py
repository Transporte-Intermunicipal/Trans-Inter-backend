from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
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


class Reserva(TimestampMixin, Base):
    __tablename__ = "reserva"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    compra_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("compra.id", ondelete="RESTRICT", name="fk_reserva_compra_id"),
        nullable=False,
    )
    fecha_expiracion: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'activa'"),
    )
    motivo_cierre: Mapped[str | None] = mapped_column(String(30), nullable=True)
    cerrada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_reserva"),
        UniqueConstraint("compra_id", name="uq_reserva_compra_id"),
        CheckConstraint(
            "estado IN ('activa','confirmada','expirada','liberada')",
            name="ck_reserva_estado",
        ),
        CheckConstraint(
            "((estado = 'liberada') = (motivo_cierre IS NOT NULL)) "
            "AND (motivo_cierre IS NULL OR motivo_cierre IN ('voluntaria','intentos_agotados','viaje_cancelado'))",
            name="ck_reserva_motivo_cierre",
        ),
        CheckConstraint("(estado = 'activa') = (cerrada_en IS NULL)", name="ck_reserva_cerrada_en"),
        Index(
            "ix_reserva_activas",
            "fecha_expiracion",
            postgresql_where=text("estado = 'activa'"),
        ),
    )