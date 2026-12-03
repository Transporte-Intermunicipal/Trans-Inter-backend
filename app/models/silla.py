from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Silla(TimestampMixin, Base):
    __tablename__ = "silla"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    bus_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("bus.id", ondelete="RESTRICT", name="fk_silla_bus_id"),
        nullable=False,
    )
    numero: Mapped[str] = mapped_column(String(10), nullable=False)
    tipo: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'estandar'"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_silla"),
        UniqueConstraint("bus_id", "numero", name="uq_silla_bus_numero"),
        CheckConstraint("tipo IN ('estandar')", name="ck_silla_tipo"),
    )