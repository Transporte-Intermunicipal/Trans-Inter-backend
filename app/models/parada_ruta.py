from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ParadaRuta(TimestampMixin, Base):
    __tablename__ = "parada_ruta"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    ruta_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ruta.id", ondelete="RESTRICT", name="fk_parada_ruta_ruta_id"),
        nullable=False,
    )
    orden: Mapped[int] = mapped_column(Integer, nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    nombre: Mapped[str] = mapped_column(String(150), nullable=False)
    terminal_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("terminal.id", ondelete="RESTRICT", name="fk_parada_ruta_terminal_id"),
        nullable=True,
    )
    minutos_desde_origen: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_parada_ruta"),
        UniqueConstraint("ruta_id", "orden", name="uq_parada_ruta_orden"),
        CheckConstraint("orden >= 1", name="ck_parada_ruta_orden"),
        CheckConstraint("tipo IN ('planilla','descanso')", name="ck_parada_ruta_tipo"),
        CheckConstraint("minutos_desde_origen > 0", name="ck_parada_ruta_minutos"),
        Index(
            "ix_parada_ruta_terminal",
            "terminal_id",
            postgresql_where=text("terminal_id IS NOT NULL"),
        ),
    )