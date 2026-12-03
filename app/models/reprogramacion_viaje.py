from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    PrimaryKeyConstraint,
    String,
    desc,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ReprogramacionViaje(TimestampMixin, Base):
    __tablename__ = "reprogramacion_viaje"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    viaje_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("viaje.id", ondelete="RESTRICT", name="fk_reprogramacion_viaje_viaje_id"),
        nullable=False,
    )
    salida_anterior: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    salida_nueva: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    motivo: Mapped[str] = mapped_column(String(300), nullable=False)
    usuario_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_reprogramacion_viaje_usuario_id"),
        nullable=False,
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_reprogramacion_viaje"),
        CheckConstraint("salida_nueva <> salida_anterior", name="ck_reprogramacion_viaje_salidas"),
        Index("ix_reprogramacion_viaje_viaje", "viaje_id", desc("creado_en")),
    )