from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.schemas.comun import ErrorOut
from app.schemas.reportes import (
    CancelacionesReembolsosOut,
    IngresosOut,
    OcupacionOut,
    PuntualidadOut,
    ResumenAdminOut,
    VentasPorRutaOut,
)
from app.services import reporte_service
from app.utils.fechas import ahora_utc, hoy_bogota
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
HoyDep = Annotated[date, Depends(hoy_bogota)]
AhoraDep = Annotated[datetime, Depends(ahora_utc)]

EstadoViajeFiltroLiteral = Literal["programado", "en_curso", "finalizado", "cancelado"]
MetodoPagoFiltroLiteral = Literal["tarjeta", "pse"]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/reportes",
    tags=["Reportes - admin"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get(
    "/ventas-por-ruta",
    response_model=VentasPorRutaOut,
    responses={422: {"model": ErrorOut}},
)
def reporte_ventas_por_ruta(
    paginacion: PaginacionDep,
    db: DbSession,
    fecha_desde: Annotated[date, Query(description="Fecha inicial en Colombia (AAAA-MM-DD)")],
    fecha_hasta: Annotated[date, Query(description="Fecha final en Colombia (AAAA-MM-DD)")],
    ruta_id: Annotated[int | None, Query(gt=0)] = None,
):
    return reporte_service.obtener_ventas_por_ruta(
        db,
        paginacion,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        ruta_id=ruta_id,
    )


@router.get(
    "/ocupacion",
    response_model=OcupacionOut,
    responses={422: {"model": ErrorOut}},
)
def reporte_ocupacion(
    paginacion: PaginacionDep,
    db: DbSession,
    fecha_desde: Annotated[date, Query(description="Fecha inicial en Colombia (AAAA-MM-DD)")],
    fecha_hasta: Annotated[date, Query(description="Fecha final en Colombia (AAAA-MM-DD)")],
    ruta_id: Annotated[int | None, Query(gt=0)] = None,
    estado: EstadoViajeFiltroLiteral | None = None,
):
    return reporte_service.obtener_ocupacion(
        db,
        paginacion,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        ruta_id=ruta_id,
        estado=estado,
    )


@router.get(
    "/ingresos",
    response_model=IngresosOut,
    responses={422: {"model": ErrorOut}},
)
def reporte_ingresos(
    db: DbSession,
    fecha_desde: Annotated[date, Query(description="Fecha inicial en Colombia (AAAA-MM-DD)")],
    fecha_hasta: Annotated[date, Query(description="Fecha final en Colombia (AAAA-MM-DD)")],
    ruta_id: Annotated[int | None, Query(gt=0)] = None,
    metodo: MetodoPagoFiltroLiteral | None = None,
):
    return reporte_service.obtener_ingresos(
        db,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        ruta_id=ruta_id,
        metodo=metodo,
    )


@router.get(
    "/cancelaciones-reembolsos",
    response_model=CancelacionesReembolsosOut,
    responses={422: {"model": ErrorOut}},
)
def reporte_cancelaciones_reembolsos(
    db: DbSession,
    fecha_desde: Annotated[date, Query(description="Fecha inicial en Colombia (AAAA-MM-DD)")],
    fecha_hasta: Annotated[date, Query(description="Fecha final en Colombia (AAAA-MM-DD)")],
    ruta_id: Annotated[int | None, Query(gt=0)] = None,
):
    return reporte_service.obtener_cancelaciones_reembolsos(
        db,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        ruta_id=ruta_id,
    )


@router.get(
    "/puntualidad",
    response_model=PuntualidadOut,
    responses={422: {"model": ErrorOut}},
)
def reporte_puntualidad(
    db: DbSession,
    ahora: AhoraDep,
    fecha_desde: Annotated[date, Query(description="Fecha inicial en Colombia (AAAA-MM-DD)")],
    fecha_hasta: Annotated[date, Query(description="Fecha final en Colombia (AAAA-MM-DD)")],
    ruta_id: Annotated[int | None, Query(gt=0)] = None,
):
    return reporte_service.obtener_puntualidad(
        db,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        ruta_id=ruta_id,
        ahora=ahora,
    )


@router.get(
    "/resumen",
    response_model=ResumenAdminOut,
    responses={422: {"model": ErrorOut}},
)
def reporte_resumen(
    db: DbSession,
    hoy: HoyDep,
    ahora: AhoraDep,
    fecha_desde: Annotated[date | None, Query(description="Fecha inicial opcional (AAAA-MM-DD)")] = None,
    fecha_hasta: Annotated[date | None, Query(description="Fecha final opcional (AAAA-MM-DD)")] = None,
):
    return reporte_service.obtener_resumen_admin(
        db,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        hoy=hoy,
        ahora=ahora,
    )
