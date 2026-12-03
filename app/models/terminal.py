from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Identity,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class Terminal(TimestampMixin, Base):
    __tablename__ = "terminal"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(120), nullable=False)
    ciudad: Mapped[str] = mapped_column(String(100), nullable=False)
    departamento: Mapped[str] = mapped_column(String(100), nullable=False)
    direccion: Mapped[str] = mapped_column(String(200), nullable=False)
    estado: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'activa'"),
    )

    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_terminal"),
        UniqueConstraint("ciudad", "nombre", name="uq_terminal_ciudad_nombre"),
        CheckConstraint("estado IN ('activa','inactiva')", name="ck_terminal_estado"),
    )