from datetime import datetime
from typing import Any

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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Auditoria(Base):
    __tablename__ = "auditoria"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    actor_tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    usuario_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_auditoria_usuario_id"),
        nullable=True,
    )
    entidad: Mapped[str] = mapped_column(String(50), nullable=False)
    entidad_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    accion: Mapped[str] = mapped_column(String(50), nullable=False)
    valores_anteriores: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    valores_nuevos: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_auditoria"),
        CheckConstraint(
            "actor_tipo IN ('usuario','sistema','pasarela')",
            name="ck_auditoria_actor_tipo",
        ),
        CheckConstraint(
            "(actor_tipo = 'usuario') = (usuario_id IS NOT NULL)",
            name="ck_auditoria_actor_usuario",
        ),
        Index("ix_auditoria_entidad", "entidad", "entidad_id", desc("creado_en")),
        Index(
            "ix_auditoria_usuario",
            "usuario_id",
            desc("creado_en"),
            postgresql_where=text("usuario_id IS NOT NULL"),
        ),
        Index("ix_auditoria_fecha", "creado_en"),
    )