from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PoliticaReembolso(TimestampMixin, Base):
    __tablename__ = "politica_reembolso"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    minutos_minimos: Mapped[int] = mapped_column(Integer, nullable=False)
    porcentaje: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    vigente_desde: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    vigente_hasta: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_politica_reembolso"),
        CheckConstraint("minutos_minimos >= 0", name="ck_politica_reembolso_minutos"),
        CheckConstraint("porcentaje BETWEEN 0 AND 100", name="ck_politica_reembolso_porcentaje"),
        CheckConstraint(
            "vigente_hasta IS NULL OR vigente_hasta > vigente_desde",
            name="ck_politica_reembolso_vigencia",
        ),
        Index(
            "uq_politica_reembolso_vigente",
            "minutos_minimos",
            unique=True,
            postgresql_where=text("vigente_hasta IS NULL"),
        ),
    )