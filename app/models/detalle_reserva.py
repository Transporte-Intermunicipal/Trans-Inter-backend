from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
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


class DetalleReserva(TimestampMixin, Base):
    __tablename__ = "detalle_reserva"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    reserva_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("reserva.id", ondelete="RESTRICT", name="fk_detalle_reserva_reserva_id"),
        nullable=False,
    )
    silla_viaje_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("silla_viaje.id", ondelete="RESTRICT", name="fk_detalle_reserva_silla_viaje_id"),
        nullable=False,
    )
    pasajero_nombre: Mapped[str] = mapped_column(String(150), nullable=False)
    pasajero_tipo_documento: Mapped[str] = mapped_column(String(10), nullable=False)
    pasajero_numero_documento: Mapped[str] = mapped_column(String(20), nullable=False)
    precio: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    activo: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_detalle_reserva"),
        UniqueConstraint("reserva_id", "silla_viaje_id", name="uq_detalle_reserva_silla"),
        CheckConstraint(
            "pasajero_tipo_documento IN ('CC','TI','CE','PAS','RC')",
            name="ck_detalle_reserva_tipo_documento",
        ),
        CheckConstraint("precio > 0", name="ck_detalle_reserva_precio"),
        CheckConstraint("precio = round(precio, 0)", name="ck_detalle_reserva_precio_entero"),
        Index("ix_detalle_reserva_silla", "silla_viaje_id"),
        Index(
            "uq_detalle_reserva_silla_activa",
            "silla_viaje_id",
            unique=True,
            postgresql_where=text("activo"),
        ),
    )