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
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class TokenUsuario(TimestampMixin, Base):
    __tablename__ = "token_usuario"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_token_usuario_usuario_id"),
        nullable=False,
    )
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    expira_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    usado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_token_usuario"),
        UniqueConstraint("token_hash", name="uq_token_usuario_hash"),
        CheckConstraint("tipo IN ('recuperacion','verificacion')", name="ck_token_usuario_tipo"),
        CheckConstraint("expira_en > creado_en", name="ck_token_usuario_vigencia"),
        Index(
            "ix_token_usuario_pendientes",
            "usuario_id",
            "tipo",
            postgresql_where=text("usado_en IS NULL"),
        ),
    )