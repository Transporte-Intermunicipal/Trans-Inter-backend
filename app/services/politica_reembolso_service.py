from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.models import PoliticaReembolso
from app.schemas.admin import (
    PoliticaReembolsoIn,
    PoliticaReembolsoOut,
    RangoPoliticaOut,
)
from app.services.admin_validaciones import validar_rangos_politica
from app.services.auditoria_service import registrar_auditoria
from app.utils.fechas import ahora_utc
from app.utils.paginacion import Paginacion

_POLITICA_ADVISORY_LOCK_KEY = 918273645


def _construir_salida(filas: list[PoliticaReembolso]) -> PoliticaReembolsoOut:
    vigente_desde = max(fila.vigente_desde for fila in filas)
    return PoliticaReembolsoOut(
        vigente_desde=vigente_desde,
        rangos=[RangoPoliticaOut.model_validate(fila) for fila in filas],
    )


def obtener_vigente(db: Session) -> PoliticaReembolsoOut:
    """Obtiene los rangos vigentes ordenados por minutos_minimos DESC."""
    filas = list(
        db.scalars(
            select(PoliticaReembolso)
            .where(PoliticaReembolso.vigente_hasta.is_(None))
            .order_by(PoliticaReembolso.minutos_minimos.desc())
        ).all()
    )
    if not filas:
        raise ErrorNegocio(
            codigo="POLITICA_SIN_RANGO_CERO",
            detail="No existe una política de reembolso vigente configurada.",
            status=404,
        )
    return _construir_salida(filas)


def listar_historial(
    db: Session,
    paginacion: Paginacion,
) -> tuple[list[PoliticaReembolso], int]:
    """Pagina versiones cerradas ordenadas por vigente_desde DESC, minutos_minimos DESC."""
    base = select(PoliticaReembolso).where(
        PoliticaReembolso.vigente_hasta.is_not(None)
    )
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    items = list(
        db.scalars(
            base.order_by(
                PoliticaReembolso.vigente_desde.desc(),
                PoliticaReembolso.minutos_minimos.desc(),
            )
            .offset(paginacion.offset)
            .limit(paginacion.tamano)
        ).all()
    )
    return items, total


def reemplazar_vigente(
    db: Session,
    datos: PoliticaReembolsoIn,
    *,
    actor_id: int | None = None,
) -> PoliticaReembolsoOut:
    """Cierra la política vigente y abre la nueva en una sola transacción serializada."""
    rangos_validados = validar_rangos_politica(datos.rangos)

    db.execute(
        text("SELECT pg_advisory_xact_lock(:clave)"),
        {"clave": _POLITICA_ADVISORY_LOCK_KEY},
    )

    anteriores_rows = list(
        db.scalars(
            select(PoliticaReembolso)
            .where(PoliticaReembolso.vigente_hasta.is_(None))
            .order_by(PoliticaReembolso.minutos_minimos.desc())
        ).all()
    )
    anteriores = [
        {"minutos_minimos": int(r.minutos_minimos), "porcentaje": str(r.porcentaje)}
        for r in anteriores_rows
    ]

    max_vigente_desde = db.scalar(select(func.max(PoliticaReembolso.vigente_desde)))
    ahora = ahora_utc()
    if max_vigente_desde is not None and ahora <= max_vigente_desde:
        ahora = max_vigente_desde + timedelta(microseconds=1)

    db.execute(
        update(PoliticaReembolso)
        .where(PoliticaReembolso.vigente_hasta.is_(None))
        .values(vigente_hasta=ahora)
    )

    nuevas = [
        PoliticaReembolso(
            minutos_minimos=minutos_minimos,
            porcentaje=porcentaje,
            vigente_desde=ahora,
            vigente_hasta=None,
        )
        for minutos_minimos, porcentaje in rangos_validados
    ]
    db.add_all(nuevas)
    db.flush()
    registrar_auditoria(
        db,
        actor_tipo="usuario" if actor_id is not None else "sistema",
        usuario_id=actor_id,
        entidad="politica_reembolso",
        entidad_id=int(nuevas[0].id),
        accion="reemplazar_politica",
        valores_anteriores={"rangos": anteriores},
        valores_nuevos={
            "rangos": [
                {"minutos_minimos": int(m), "porcentaje": str(p)}
                for m, p in rangos_validados
            ]
        },
        creado_en=ahora,
    )
    db.commit()
    for fila in nuevas:
        db.refresh(fila)

    return _construir_salida(nuevas)


def calcular_porcentaje_reembolso(
    db: Session,
    minutos_restantes: int,
) -> Decimal:
    """Devuelve el porcentaje vigente aplicable para los minutos restantes antes de la salida."""
    minutos = max(0, int(minutos_restantes))
    porcentaje = db.scalar(
        select(PoliticaReembolso.porcentaje)
        .where(
            PoliticaReembolso.vigente_hasta.is_(None),
            PoliticaReembolso.minutos_minimos <= minutos,
        )
        .order_by(PoliticaReembolso.minutos_minimos.desc())
        .limit(1)
    )
    if porcentaje is None:
        return Decimal(0)
    return Decimal(porcentaje)
