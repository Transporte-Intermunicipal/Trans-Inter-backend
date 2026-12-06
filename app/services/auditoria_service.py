from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Auditoria
from app.utils.fechas import ZONA_BOGOTA, ahora_utc
from app.utils.paginacion import Paginacion

_CLAVES_SENSIBLES = frozenset(
    {
        "password",
        "password_hash",
        "contrasena",
        "nueva_password",
        "password_actual",
        "token",
        "token_hash",
        "refresh_token",
        "refresh_token_hash",
        "access_token",
        "pan",
        "cvv",
        "cvc",
        "card_number",
        "numero_tarjeta",
        "token_tarjeta",
        "security_code",
        "secret",
    }
)


def _es_clave_sensible(clave: object) -> bool:
    if not isinstance(clave, str):
        return False
    norm = clave.strip().lower().replace("-", "_").replace(" ", "_")
    return norm in _CLAVES_SENSIBLES


def sanitizar_datos_auditoria(data: Any) -> Any:
    """Elimina recursivamente contraseñas, tokens y datos de tarjeta (RN-AUD-03)."""
    if isinstance(data, dict):
        limpio: dict[str, Any] = {}
        for clave, valor in data.items():
            if _es_clave_sensible(clave):
                continue
            limpio[str(clave)] = sanitizar_datos_auditoria(valor)
        return limpio
    if isinstance(data, list):
        return [sanitizar_datos_auditoria(item) for item in data]
    if isinstance(data, (datetime, date)):
        return data.isoformat()
    return data


def registrar_auditoria(
    db: Session,
    *,
    actor_tipo: str,
    entidad: str,
    entidad_id: int,
    accion: str,
    usuario_id: int | None = None,
    valores_anteriores: Any = None,
    valores_nuevos: Any = None,
    ip: str | None = None,
    creado_en: datetime | None = None,
    flush: bool = True,
) -> Auditoria:
    """Inserta un registro inmutable en auditoria dentro de la transacción activa."""
    actor = actor_tipo
    uid = usuario_id
    if actor == "usuario" and uid is None:
        actor = "sistema"
    elif actor in ("sistema", "pasarela"):
        uid = None

    ant_limpio = (
        sanitizar_datos_auditoria(valores_anteriores)
        if valores_anteriores is not None
        else None
    )
    nue_limpio = (
        sanitizar_datos_auditoria(valores_nuevos)
        if valores_nuevos is not None
        else None
    )

    registro = Auditoria(
        actor_tipo=actor,
        usuario_id=uid,
        entidad=entidad[:50],
        entidad_id=int(entidad_id),
        accion=accion[:50],
        valores_anteriores=ant_limpio,
        valores_nuevos=nue_limpio,
        ip=ip[:45] if ip else None,
        creado_en=creado_en if creado_en is not None else ahora_utc(),
    )
    db.add(registro)
    if flush:
        db.flush()
    return registro


def consultar_auditoria(
    db: Session,
    paginacion: Paginacion,
    *,
    entidad: str | None = None,
    entidad_id: int | None = None,
    usuario_id: int | None = None,
    actor_tipo: str | None = None,
    accion: str | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
) -> tuple[list[Auditoria], int]:
    """Consulta paginada de auditoria ordenada del más reciente al más antiguo."""
    stmt = select(Auditoria)

    if entidad is not None:
        stmt = stmt.where(Auditoria.entidad == entidad.strip())
    if entidad_id is not None:
        stmt = stmt.where(Auditoria.entidad_id == entidad_id)
    if usuario_id is not None:
        stmt = stmt.where(Auditoria.usuario_id == usuario_id)
    if actor_tipo is not None:
        stmt = stmt.where(Auditoria.actor_tipo == actor_tipo)
    if accion is not None:
        stmt = stmt.where(Auditoria.accion == accion.strip())
    if fecha_desde is not None:
        inicio = datetime.combine(fecha_desde, time.min, tzinfo=ZONA_BOGOTA)
        stmt = stmt.where(Auditoria.creado_en >= inicio)
    if fecha_hasta is not None:
        fin = datetime.combine(
            fecha_hasta + timedelta(days=1), time.min, tzinfo=ZONA_BOGOTA
        )
        stmt = stmt.where(Auditoria.creado_en < fin)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    items = list(
        db.scalars(
            stmt.order_by(Auditoria.creado_en.desc(), Auditoria.id.desc())
            .offset(paginacion.offset)
            .limit(paginacion.tamano)
        ).all()
    )
    return items, total
