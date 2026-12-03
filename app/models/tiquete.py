from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Numeric,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Tiquete(TimestampMixin, Base):
    __tablename__ = "tiquete"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    compra_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    viaje_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    silla_viaje_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    codigo: Mapped[str] = mapped_column(String(40), nullable=False)
    pasajero_nombre: Mapped[str] = mapped_column(String(150), nullable=False)
    pasajero_tipo_documento: Mapped[str] = mapped_column(String(10), nullable=False)
    pasajero_numero_documento: Mapped[str] = mapped_column(String(20), nullable=False)
    precio: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    estado: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default=text("'emitido'"),
    )
    abordado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    abordado_por_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_tiquete_abordado_por_id"),
        nullable=True,
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_tiquete"),
        ForeignKeyConstraint(
            ["compra_id", "viaje_id"],
            ["compra.id", "compra.viaje_id"],
            ondelete="RESTRICT",
            name="fk_tiquete_compra_viaje",
        ),
        ForeignKeyConstraint(
            ["viaje_id", "silla_viaje_id"],
            ["silla_viaje.viaje_id", "silla_viaje.id"],
            ondelete="RESTRICT",
            name="fk_tiquete_viaje_silla",
        ),
        UniqueConstraint("codigo", name="uq_tiquete_codigo"),
        CheckConstraint(
            "estado IN ('emitido','abordado','no_presentado','cancelado','cancelado_por_empresa')",
            name="ck_tiquete_estado",
        ),
        CheckConstraint(
            "pasajero_tipo_documento IN ('CC','TI','CE','PAS','RC')",
            name="ck_tiquete_tipo_documento",
        ),
        CheckConstraint("precio > 0", name="ck_tiquete_precio"),
        CheckConstraint("precio = round(precio, 0)", name="ck_tiquete_precio_entero"),
        CheckConstraint(
            "((estado = 'abordado') = (abordado_en IS NOT NULL)) "
            "AND ((abordado_en IS NULL) = (abordado_por_id IS NULL))",
            name="ck_tiquete_abordaje",
        ),
        Index("ix_tiquete_compra", "compra_id"),
        Index("ix_tiquete_viaje_estado", "viaje_id", "estado"),
        Index("ix_tiquete_silla_viaje", "silla_viaje_id"),
        Index("ix_tiquete_documento", "pasajero_tipo_documento", "pasajero_numero_documento"),
        Index(
            "uq_tiquete_silla_vigente",
            "silla_viaje_id",
            unique=True,
            postgresql_where=text("estado IN ('emitido','abordado','no_presentado')"),
        ),
        Index(
            "uq_tiquete_documento_viaje_vigente",
            "viaje_id",
            "pasajero_tipo_documento",
            "pasajero_numero_documento",
            unique=True,
            postgresql_where=text("estado IN ('emitido','abordado','no_presentado')"),
        ),
    )