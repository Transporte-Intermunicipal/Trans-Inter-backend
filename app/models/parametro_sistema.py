from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    PrimaryKeyConstraint,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ParametroSistema(TimestampMixin, Base):
    __tablename__ = "parametro_sistema"

    clave: Mapped[str] = mapped_column(String(60), primary_key=True)
    valor: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tipo_dato: Mapped[str] = mapped_column(String(20), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(200), nullable=False)
    actualizado_por_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "usuario.id",
            ondelete="RESTRICT",
            name="fk_parametro_sistema_actualizado_por_id",
        ),
        nullable=True,
    )

    __table_args__ = (
        PrimaryKeyConstraint("clave", name="pk_parametro_sistema"),
        CheckConstraint(
            "tipo_dato IN ('entero','decimal','texto')",
            name="ck_parametro_sistema_tipo_dato",
        ),
        CheckConstraint(
            r"valor IS NULL "
            r"OR tipo_dato = 'texto' "
            r"OR (tipo_dato = 'entero' AND valor ~ '^-?[0-9]+$') "
            r"OR (tipo_dato = 'decimal' AND valor ~ '^-?[0-9]+(\.[0-9]+)?$')",
            name="ck_parametro_sistema_valor",
        ),
    )