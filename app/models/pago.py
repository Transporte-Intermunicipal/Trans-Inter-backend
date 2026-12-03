from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Pago(TimestampMixin, Base):
    __tablename__ = "pago"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    compra_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("compra.id", ondelete="RESTRICT", name="fk_pago_compra_id"),
        nullable=False,
    )
    referencia_externa: Mapped[str] = mapped_column(String(100), nullable=False)
    metodo: Mapped[str] = mapped_column(String(10), nullable=False)
    valor: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    monto_pasarela: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'pendiente'"),
    )
    numero_intento: Mapped[int] = mapped_column(Integer, nullable=False)
    fecha_expiracion: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fecha_pago: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    respuesta_pasarela: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_pago"),
        UniqueConstraint("referencia_externa", name="uq_pago_referencia_externa"),
        UniqueConstraint("compra_id", "numero_intento", name="uq_pago_compra_intento"),
        CheckConstraint("metodo IN ('tarjeta','pse')", name="ck_pago_metodo"),
        CheckConstraint(
            "estado IN ('pendiente','aprobado','rechazado','expirado','en_revision')",
            name="ck_pago_estado",
        ),
        CheckConstraint("valor > 0", name="ck_pago_valor"),
        CheckConstraint("valor = round(valor, 0)", name="ck_pago_valor_entero"),
        CheckConstraint(
            "monto_pasarela IS NULL OR monto_pasarela > 0",
            name="ck_pago_monto_pasarela",
        ),
        CheckConstraint(
            "estado <> 'aprobado' OR monto_pasarela IS NOT NULL",
            name="ck_pago_monto_aprobado",
        ),
        CheckConstraint("numero_intento >= 1", name="ck_pago_intento"),
        CheckConstraint("fecha_expiracion > creado_en", name="ck_pago_vigencia"),
        CheckConstraint(
            "estado <> 'aprobado' OR fecha_pago IS NOT NULL",
            name="ck_pago_fecha_pago",
        ),
        Index(
            "ix_pago_pendientes",
            "fecha_expiracion",
            postgresql_where=text("estado = 'pendiente'"),
        ),
        Index(
            "ix_pago_en_revision",
            "creado_en",
            postgresql_where=text("estado = 'en_revision'"),
        ),
        Index(
            "uq_pago_compra_aprobado",
            "compra_id",
            unique=True,
            postgresql_where=text("estado = 'aprobado'"),
        ),
        Index(
            "uq_pago_compra_pendiente",
            "compra_id",
            unique=True,
            postgresql_where=text("estado = 'pendiente'"),
        ),
    )