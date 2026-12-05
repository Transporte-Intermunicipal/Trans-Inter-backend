from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.models import Bus, DocumentoBus
from app.schemas.flota import (
    DocumentoBusIn,
    DocumentoBusOut,
    DocumentoBusUpdate,
    DocumentoEstadoOut,
)
from app.services.flota_validaciones import documento_vigente, estado_documento
from app.services.parametros import obtener_parametro
from app.utils.fechas import hoy_bogota

TIPOS_DOCUMENTO_BUS = ("soat", "revision_tecnomecanica", "tarjeta_operacion")


def _validar_bus_existe(db: Session, bus_id: int) -> Bus:
    bus = db.get(Bus, bus_id)
    if bus is None:
        raise ErrorNegocio(
            codigo="BUS_NO_ENCONTRADO",
            detail="Bus no encontrado.",
            status=404,
        )
    return bus


def _ids_ultimo_por_tipo(db: Session, bus_id: int) -> dict[str, int]:
    filas = db.scalars(
        select(DocumentoBus)
        .where(DocumentoBus.bus_id == bus_id)
        .order_by(DocumentoBus.fecha_vencimiento.desc(), DocumentoBus.id.desc())
    ).all()
    ultimos: dict[str, int] = {}
    for doc in filas:
        if doc.tipo not in ultimos:
            ultimos[doc.tipo] = doc.id
    return ultimos


def _a_documento_out(
    doc: DocumentoBus,
    hoy: date,
    ultimos_por_tipo: dict[str, int],
) -> DocumentoBusOut:
    return DocumentoBusOut(
        id=doc.id,
        bus_id=doc.bus_id,
        tipo=doc.tipo,
        numero=doc.numero,
        fecha_vencimiento=doc.fecha_vencimiento,
        vigente=documento_vigente(doc.fecha_vencimiento, hoy),
        ultimo_de_su_tipo=ultimos_por_tipo.get(doc.tipo) == doc.id,
    )


def estado_por_tipo(
    db: Session,
    bus_id: int,
    *,
    hoy: date | None = None,
) -> list[DocumentoEstadoOut]:
    """Devuelve el estado resumido de los tres tipos de documento de un bus."""
    if hoy is None:
        hoy = hoy_bogota()
    alerta_dias = obtener_parametro(db, "documentos_alerta_dias", int)

    filas = db.scalars(
        select(DocumentoBus)
        .where(DocumentoBus.bus_id == bus_id)
        .order_by(DocumentoBus.fecha_vencimiento.desc(), DocumentoBus.id.desc())
    ).all()

    ultimo_por_tipo: dict[str, DocumentoBus] = {}
    for doc in filas:
        if doc.tipo not in ultimo_por_tipo:
            ultimo_por_tipo[doc.tipo] = doc

    resultado: list[DocumentoEstadoOut] = []
    for tipo in TIPOS_DOCUMENTO_BUS:
        doc = ultimo_por_tipo.get(tipo)
        if doc is None:
            estado, dias = estado_documento(None, hoy, alerta_dias)
            resultado.append(
                DocumentoEstadoOut(
                    tipo=tipo,
                    numero=None,
                    fecha_vencimiento=None,
                    estado=estado,
                    dias_restantes=dias,
                )
            )
        else:
            estado, dias = estado_documento(doc.fecha_vencimiento, hoy, alerta_dias)
            resultado.append(
                DocumentoEstadoOut(
                    tipo=tipo,
                    numero=doc.numero,
                    fecha_vencimiento=doc.fecha_vencimiento,
                    estado=estado,
                    dias_restantes=dias,
                )
            )
    return resultado


def listar_documentos_bus(
    db: Session,
    bus_id: int,
    *,
    tipo: str | None = None,
    hoy: date | None = None,
) -> list[DocumentoBusOut]:
    """Lista el historial de documentos de un bus ordenado por fecha descendente."""
    _validar_bus_existe(db, bus_id)
    if hoy is None:
        hoy = hoy_bogota()

    ultimos = _ids_ultimo_por_tipo(db, bus_id)
    filtros = [DocumentoBus.bus_id == bus_id]
    if tipo is not None:
        filtros.append(DocumentoBus.tipo == tipo)

    docs = db.scalars(
        select(DocumentoBus)
        .where(*filtros)
        .order_by(DocumentoBus.fecha_vencimiento.desc(), DocumentoBus.id.desc())
    ).all()
    return [_a_documento_out(doc, hoy, ultimos) for doc in docs]


def _verificar_duplicado_documento(
    db: Session,
    bus_id: int,
    tipo: str,
    numero: str,
    fecha_vencimiento: date,
    *,
    excluir_id: int | None = None,
) -> None:
    stmt = select(DocumentoBus.id).where(
        DocumentoBus.bus_id == bus_id,
        DocumentoBus.tipo == tipo,
        func.lower(DocumentoBus.numero) == numero.lower(),
        DocumentoBus.fecha_vencimiento == fecha_vencimiento,
    )
    if excluir_id is not None:
        stmt = stmt.where(DocumentoBus.id != excluir_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise ErrorNegocio(
            codigo="DOCUMENTO_DUPLICADO",
            detail="Ya existe un documento idéntico registrado para este bus.",
            status=409,
        )


def registrar_documento_bus(
    db: Session,
    bus_id: int,
    datos: DocumentoBusIn,
    *,
    hoy: date | None = None,
) -> DocumentoBusOut:
    """Registra un documento nuevo o renovación para un bus."""
    _validar_bus_existe(db, bus_id)
    if hoy is None:
        hoy = hoy_bogota()

    if datos.fecha_vencimiento < hoy:
        raise ErrorNegocio(
            codigo="DOCUMENTO_VENCIDO",
            detail="No se puede registrar un documento ya vencido.",
            status=422,
        )

    _verificar_duplicado_documento(
        db,
        bus_id,
        datos.tipo,
        datos.numero,
        datos.fecha_vencimiento,
    )

    doc = DocumentoBus(
        bus_id=bus_id,
        tipo=datos.tipo,
        numero=datos.numero,
        fecha_vencimiento=datos.fecha_vencimiento,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    ultimos = _ids_ultimo_por_tipo(db, bus_id)
    return _a_documento_out(doc, hoy, ultimos)


def corregir_documento_bus(
    db: Session,
    bus_id: int,
    documento_id: int,
    datos: DocumentoBusUpdate,
    *,
    hoy: date | None = None,
) -> DocumentoBusOut:
    """Corrige número o fecha de vencimiento de un documento del bus."""
    _validar_bus_existe(db, bus_id)
    if hoy is None:
        hoy = hoy_bogota()

    doc = db.scalar(
        select(DocumentoBus)
        .where(
            DocumentoBus.id == documento_id,
            DocumentoBus.bus_id == bus_id,
        )
        .with_for_update()
    )
    if doc is None:
        raise ErrorNegocio(
            codigo="DOCUMENTO_NO_ENCONTRADO",
            detail="Documento no encontrado para este bus.",
            status=404,
        )

    nuevo_numero = datos.numero if datos.numero is not None else doc.numero
    nueva_fecha = (
        datos.fecha_vencimiento
        if datos.fecha_vencimiento is not None
        else doc.fecha_vencimiento
    )

    if datos.fecha_vencimiento is not None and nueva_fecha < hoy:
        raise ErrorNegocio(
            codigo="DOCUMENTO_VENCIDO",
            detail="La fecha de vencimiento no puede ser anterior a hoy.",
            status=422,
        )

    _verificar_duplicado_documento(
        db,
        bus_id,
        doc.tipo,
        nuevo_numero,
        nueva_fecha,
        excluir_id=doc.id,
    )

    doc.numero = nuevo_numero
    doc.fecha_vencimiento = nueva_fecha
    db.commit()
    db.refresh(doc)

    ultimos = _ids_ultimo_por_tipo(db, bus_id)
    return _a_documento_out(doc, hoy, ultimos)
