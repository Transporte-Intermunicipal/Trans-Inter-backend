from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Notificacion(TimestampMixin, Base):
    __tablename__ = "notificacion"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    usuario_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_notificacion_usuario_id"),
        nullable=True,
    )
    tipo: Mapped[str] = mapped_column(String(40), nullable=False)
    destinatario: Mapped[str] = mapped_column(String(254), nullable=False)
    carga: Mapped[dict[str, Any] | list[Any]] = mapped_column(JSONB, nullable=False)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'pendiente'"),
    )
    intentos: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    enviada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_notificacion"),
        CheckConstraint(
            "tipo IN ('registro','recuperacion','compra_confirmada','cancelacion',"
            "'reembolso','viaje_cancelado','viaje_reprogramado')",
            name="ck_notificacion_tipo",
        ),
        CheckConstraint(
            "estado IN ('pendiente','enviada','fallida')",
            name="ck_notificacion_estado",
        ),
        CheckConstraint("intentos >= 0", name="ck_notificacion_intentos"),
        CheckConstraint(
            "(estado = 'enviada') = (enviada_en IS NOT NULL)",
            name="ck_notificacion_enviada_en",
        ),
        Index(
            "ix_notificacion_pendientes",
            "creado_en",
            postgresql_where=text("estado = 'pendiente'"),
        ),
    )