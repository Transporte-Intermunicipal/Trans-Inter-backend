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
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Viaje(TimestampMixin, Base):
    __tablename__ = "viaje"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    ruta_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("ruta.id", ondelete="RESTRICT", name="fk_viaje_ruta_id"),
        nullable=False,
    )
    bus_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("bus.id", ondelete="RESTRICT", name="fk_viaje_bus_id"),
        nullable=False,
    )
    conductor_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("conductor.id", ondelete="RESTRICT", name="fk_viaje_conductor_id"),
        nullable=False,
    )
    salida_programada: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    llegada_estimada: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    bloqueo_hasta: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    salida_real: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    llegada_real: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'programado'"),
    )
    creado_por_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_viaje_creado_por_id"),
        nullable=False,
    )
    motivo_cancelacion: Mapped[str | None] = mapped_column(String(300), nullable=True)
    cancelado_por_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_viaje_cancelado_por_id"),
        nullable=True,
    )
    cancelado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_viaje"),
        CheckConstraint(
            "estado IN ('programado','en_curso','finalizado','cancelado')",
            name="ck_viaje_estado",
        ),
        CheckConstraint("llegada_estimada > salida_programada", name="ck_viaje_llegada_estimada"),
        CheckConstraint("bloqueo_hasta >= llegada_estimada", name="ck_viaje_bloqueo"),
        CheckConstraint(
            "((estado IN ('en_curso','finalizado')) = (salida_real IS NOT NULL)) "
            "AND ((estado = 'finalizado') = (llegada_real IS NOT NULL))",
            name="ck_viaje_tiempos_reales",
        ),
        CheckConstraint(
            "llegada_real IS NULL OR llegada_real >= salida_real",
            name="ck_viaje_llegada_real",
        ),
        CheckConstraint(
            "((estado = 'cancelado') = (motivo_cancelacion IS NOT NULL "
            "AND cancelado_por_id IS NOT NULL AND cancelado_en IS NOT NULL)) "
            "AND (estado = 'cancelado' OR (motivo_cancelacion IS NULL "
            "AND cancelado_por_id IS NULL AND cancelado_en IS NULL))",
            name="ck_viaje_cancelacion",
        ),
        ExcludeConstraint(
            ("bus_id", "="),
            (text("tstzrange(salida_programada, bloqueo_hasta, '[)')"), "&&"),
            name="ex_viaje_bus_sin_cruce",
            using="gist",
            where=text("estado <> 'cancelado'"),
        ),
        ExcludeConstraint(
            ("conductor_id", "="),
            (text("tstzrange(salida_programada, bloqueo_hasta, '[)')"), "&&"),
            name="ex_viaje_conductor_sin_cruce",
            using="gist",
            where=text("estado <> 'cancelado'"),
        ),
        Index(
            "ix_viaje_busqueda",
            "ruta_id",
            "salida_programada",
            postgresql_where=text("estado = 'programado'"),
        ),
        Index("ix_viaje_estado_salida", "estado", "salida_programada"),
        Index(
            "ix_viaje_bus",
            "bus_id",
            "salida_programada",
            postgresql_where=text("estado <> 'cancelado'"),
        ),
        Index(
            "ix_viaje_conductor",
            "conductor_id",
            "salida_programada",
            postgresql_where=text("estado <> 'cancelado'"),
        ),
        Index(
            "uq_viaje_bus_en_curso",
            "bus_id",
            unique=True,
            postgresql_where=text("estado = 'en_curso'"),
        ),
        Index(
            "uq_viaje_conductor_en_curso",
            "conductor_id",
            unique=True,
            postgresql_where=text("estado = 'en_curso'"),
        ),
    )