from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Bus, Conductor, DocumentoBus
from app.schemas.flota import AlertaDocumentoOut
from app.utils.paginacion import Paginacion


def listar_alertas_documentos(
    db: Session,
    paginacion: Paginacion,
    *,
    hoy: date,
    alerta_dias: int,
    origen: str | None = None,
) -> tuple[list[AlertaDocumentoOut], int]:
    """Lista documentos de buses activos y licencias activas por vencer o vencidos."""
    limite = hoy + timedelta(days=alerta_dias)
    alertas: list[AlertaDocumentoOut] = []

    if origen in (None, "bus"):
        filas_buses = db.execute(
            select(DocumentoBus, Bus)
            .join(Bus, DocumentoBus.bus_id == Bus.id)
            .where(Bus.estado == "activo")
            .order_by(
                DocumentoBus.bus_id.asc(),
                DocumentoBus.tipo.asc(),
                DocumentoBus.fecha_vencimiento.desc(),
                DocumentoBus.id.desc(),
            )
        ).all()

        ultimos_por_bus_tipo: dict[tuple[int, str], tuple[DocumentoBus, Bus]] = {}
        for doc, bus in filas_buses:
            clave = (bus.id, doc.tipo)
            if clave not in ultimos_por_bus_tipo:
                ultimos_por_bus_tipo[clave] = (doc, bus)

        for doc, bus in ultimos_por_bus_tipo.values():
            if doc.fecha_vencimiento <= limite:
                alertas.append(
                    AlertaDocumentoOut(
                        origen="bus",
                        entidad_id=bus.id,
                        referencia=bus.placa,
                        documento=doc.tipo,
                        fecha_vencimiento=doc.fecha_vencimiento,
                        dias_restantes=(doc.fecha_vencimiento - hoy).days,
                    )
                )

    if origen in (None, "conductor"):
        conductores = db.scalars(
            select(Conductor).where(
                Conductor.estado == "activo",
                Conductor.vencimiento_licencia <= limite,
            )
        ).all()
        for conductor in conductores:
            alertas.append(
                AlertaDocumentoOut(
                    origen="conductor",
                    entidad_id=conductor.id,
                    referencia=conductor.nombre,
                    documento="licencia",
                    fecha_vencimiento=conductor.vencimiento_licencia,
                    dias_restantes=(conductor.vencimiento_licencia - hoy).days,
                )
            )

    alertas.sort(
        key=lambda item: (
            item.dias_restantes,
            item.origen,
            item.entidad_id,
            item.documento,
        )
    )
    total = len(alertas)
    pagina_items = alertas[paginacion.offset : paginacion.offset + paginacion.limit]
    return pagina_items, total
