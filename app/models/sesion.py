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


class Sesion(TimestampMixin, Base):
    __tablename__ = "sesion"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    usuario_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("usuario.id", ondelete="RESTRICT", name="fk_sesion_usuario_id"),
        nullable=False,
    )
    refresh_token_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    expira_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revocada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_sesion"),
        UniqueConstraint("refresh_token_hash", name="uq_sesion_refresh_hash"),
        CheckConstraint("expira_en > creado_en", name="ck_sesion_vigencia"),
        Index(
            "ix_sesion_activas",
            "usuario_id",
            postgresql_where=text("revocada_en IS NULL"),
        ),
    )