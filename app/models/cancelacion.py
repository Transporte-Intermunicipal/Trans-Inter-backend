from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Cancelacion(TimestampMixin, Base):
    __tablename__ = "cancelacion"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tiquete_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tiquete.id", ondelete="RESTRICT", name="fk_cancelacion_tiquete_id"),
        nullable=False,
    )
    origen: Mapped[str] = mapped_column(String(20), nullable=False)
    regla_aplicada: Mapped[str] = mapped_column(String(30), nullable=False)
    solicitada_por_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_cancelacion_solicitada_por_id"),
        nullable=False,
    )
    minutos_antelacion: Mapped[int] = mapped_column(Integer, nullable=False)
    porcentaje_reembolso: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    valor_reembolso: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_cancelacion"),
        UniqueConstraint("tiquete_id", name="uq_cancelacion_tiquete_id"),
        CheckConstraint("origen IN ('usuario','empresa')", name="ck_cancelacion_origen"),
        CheckConstraint(
            "regla_aplicada IN ('estandar','reprogramacion','cancelacion_viaje')",
            name="ck_cancelacion_regla",
        ),
        CheckConstraint(
            "(origen = 'empresa') = (regla_aplicada = 'cancelacion_viaje')",
            name="ck_cancelacion_origen_regla",
        ),
        CheckConstraint(
            "porcentaje_reembolso BETWEEN 0 AND 100",
            name="ck_cancelacion_porcentaje",
        ),
        CheckConstraint(
            "regla_aplicada = 'estandar' OR porcentaje_reembolso = 100",
            name="ck_cancelacion_cien",
        ),
        CheckConstraint(
            "valor_reembolso >= 0 AND valor_reembolso = round(valor_reembolso, 0)",
            name="ck_cancelacion_valor",
        ),
        CheckConstraint(
            "origen = 'empresa' OR minutos_antelacion >= 0",
            name="ck_cancelacion_antelacion",
        ),
    )