from datetime import datetime
from decimal import Decimal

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
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Reembolso(TimestampMixin, Base):
    __tablename__ = "reembolso"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    pago_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("pago.id", ondelete="RESTRICT", name="fk_reembolso_pago_id"),
        nullable=False,
    )
    cancelacion_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("cancelacion.id", ondelete="RESTRICT", name="fk_reembolso_cancelacion_id"),
        nullable=True,
    )
    motivo: Mapped[str] = mapped_column(String(30), nullable=False)
    valor: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'pendiente'"),
    )
    referencia_externa: Mapped[str | None] = mapped_column(String(100), nullable=True)
    intentos: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    fecha_solicitud: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    fecha_resolucion: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_reembolso"),
        UniqueConstraint("cancelacion_id", name="uq_reembolso_cancelacion_id"),
        UniqueConstraint("referencia_externa", name="uq_reembolso_referencia_externa"),
        CheckConstraint(
            "motivo IN ('cancelacion_usuario','cancelacion_empresa','pago_tardio',"
            "'monto_inconsistente','pago_duplicado')",
            name="ck_reembolso_motivo",
        ),
        CheckConstraint(
            "(motivo IN ('cancelacion_usuario','cancelacion_empresa')) = (cancelacion_id IS NOT NULL)",
            name="ck_reembolso_motivo_cancelacion",
        ),
        CheckConstraint(
            "estado IN ('pendiente','solicitado','aprobado','fallido','en_revision','anulado')",
            name="ck_reembolso_estado",
        ),
        CheckConstraint("valor > 0", name="ck_reembolso_valor"),
        CheckConstraint("intentos >= 0", name="ck_reembolso_intentos"),
        CheckConstraint(
            "((estado = 'pendiente') = (fecha_solicitud IS NULL)) "
            "AND ((estado IN ('aprobado','anulado')) = (fecha_resolucion IS NOT NULL))",
            name="ck_reembolso_fechas",
        ),
        Index("ix_reembolso_pago", "pago_id"),
        Index(
            "ix_reembolso_abiertos",
            "estado",
            "creado_en",
            postgresql_where=text("estado IN ('pendiente','fallido','en_revision')"),
        ),
    )