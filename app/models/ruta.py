from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Ruta(TimestampMixin, Base):
    __tablename__ = "ruta"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    terminal_origen_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("terminal.id", ondelete="RESTRICT", name="fk_ruta_terminal_origen_id"),
        nullable=False,
    )
    terminal_destino_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("terminal.id", ondelete="RESTRICT", name="fk_ruta_terminal_destino_id"),
        nullable=False,
    )
    distancia_km: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)
    duracion_estimada_min: Mapped[int] = mapped_column(Integer, nullable=False)
    precio: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'activa'"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_ruta"),
        CheckConstraint("terminal_origen_id <> terminal_destino_id", name="ck_ruta_terminales"),
        CheckConstraint("distancia_km > 0", name="ck_ruta_distancia"),
        CheckConstraint("duracion_estimada_min > 0", name="ck_ruta_duracion"),
        CheckConstraint("precio > 0", name="ck_ruta_precio"),
        CheckConstraint("precio = round(precio, 0)", name="ck_ruta_precio_entero"),
        CheckConstraint("estado IN ('activa','inactiva')", name="ck_ruta_estado"),
        Index("ix_ruta_origen_destino", "terminal_origen_id", "terminal_destino_id"),
        Index("ix_ruta_destino", "terminal_destino_id"),
        Index(
            "uq_ruta_origen_destino_activa",
            "terminal_origen_id",
            "terminal_destino_id",
            unique=True,
            postgresql_where=text("estado = 'activa'"),
        ),
    )