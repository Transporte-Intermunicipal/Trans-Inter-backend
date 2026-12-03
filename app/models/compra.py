from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Compra(TimestampMixin, Base):
    __tablename__ = "compra"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_compra_usuario_id"),
        nullable=False,
    )
    viaje_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("viaje.id", ondelete="RESTRICT", name="fk_compra_viaje_id"),
        nullable=False,
    )
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    estado: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default=text("'pendiente'"),
    )
    pagada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_compra"),
        UniqueConstraint("id", "viaje_id", name="uq_compra_id_viaje"),
        CheckConstraint("total > 0", name="ck_compra_total"),
        CheckConstraint("total = round(total, 0)", name="ck_compra_total_entero"),
        CheckConstraint(
            "estado IN ('pendiente','pagada','parcialmente_cancelada','cancelada','expirada','abandonada')",
            name="ck_compra_estado",
        ),
        CheckConstraint(
            "(estado IN ('pagada','parcialmente_cancelada','cancelada')) = (pagada_en IS NOT NULL)",
            name="ck_compra_pagada_en",
        ),
        Index("ix_compra_usuario", "usuario_id", desc("creado_en")),
        Index("ix_compra_viaje", "viaje_id", "estado"),
        Index(
            "ix_compra_pendientes",
            "usuario_id",
            postgresql_where=text("estado = 'pendiente'"),
        ),
    )