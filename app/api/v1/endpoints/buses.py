from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.flota import (
    BusDetalleOut,
    BusIn,
    BusOut,
    BusUpdate,
    DocumentoBusIn,
    DocumentoBusOut,
    DocumentoBusUpdate,
    EstadoBusIn,
    EstadoBusLiteral,
    SillaOut,
    TipoDocumentoBusLiteral,
    UbicacionIn,
)
from app.schemas.viajes import BusDisponibleOut
from app.services import bus_service, documento_bus_service, viaje_service
from app.utils.fechas import hoy_bogota
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
HoyDep = Annotated[date, Depends(hoy_bogota)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/buses",
    tags=["Flota - buses"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get("", response_model=Pagina[BusOut])
def listar_buses_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    estado: EstadoBusLiteral | None = None,
    terminal_actual_id: int | None = None,
    q: str | None = None,
):
    items, total = bus_service.listar_buses(
        db,
        paginacion,
        estado=estado,
        terminal_actual_id=terminal_actual_id,
        q=q,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.get(
    "/disponibles",
    response_model=list[BusDisponibleOut],
    responses={422: {"model": ErrorOut}},
)
def listar_buses_disponibles_admin(
    ruta_id: Annotated[int, Query(gt=0)],
    salida_programada: AwareDatetime,
    db: DbSession,
    llegada_estimada: AwareDatetime | None = None,
    excluir_viaje_id: Annotated[int | None, Query(gt=0)] = None,
):
    return viaje_service.listar_buses_disponibles(
        db,
        ruta_id=ruta_id,
        salida_programada=salida_programada,
        llegada_estimada=llegada_estimada,
        excluir_viaje_id=excluir_viaje_id,
    )


@router.get(
    "/{bus_id}",
    response_model=BusDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_bus_admin(
    bus_id: int,
    db: DbSession,
    hoy: HoyDep,
):
    return bus_service.obtener_bus(db, bus_id, hoy=hoy)


@router.post(
    "",
    response_model=BusDetalleOut,
    status_code=201,
    responses={409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def crear_bus_admin(
    datos: BusIn,
    admin_actual: AdminActual,
    db: DbSession,
    hoy: HoyDep,
):
    return bus_service.crear_bus(db, datos, hoy=hoy, actor_id=admin_actual.id)


@router.patch(
    "/{bus_id}",
    response_model=BusDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def editar_bus_admin(
    bus_id: int,
    datos: BusUpdate,
    admin_actual: AdminActual,
    db: DbSession,
    hoy: HoyDep,
):
    return bus_service.editar_bus(db, bus_id, datos, hoy=hoy, actor_id=admin_actual.id)


@router.patch(
    "/{bus_id}/estado",
    response_model=BusDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def cambiar_estado_bus_admin(
    bus_id: int,
    datos: EstadoBusIn,
    admin_actual: AdminActual,
    db: DbSession,
    hoy: HoyDep,
):
    return bus_service.cambiar_estado_bus(
        db, bus_id, datos.estado, hoy=hoy, actor_id=admin_actual.id
    )


@router.patch(
    "/{bus_id}/ubicacion",
    response_model=BusDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def cambiar_ubicacion_bus_admin(
    bus_id: int,
    datos: UbicacionIn,
    db: DbSession,
    hoy: HoyDep,
):
    return bus_service.cambiar_ubicacion_bus(db, bus_id, datos.terminal_id, hoy=hoy)


@router.get(
    "/{bus_id}/sillas",
    response_model=list[SillaOut],
    responses={404: {"model": ErrorOut}},
)
def listar_sillas_bus_admin(
    bus_id: int,
    db: DbSession,
):
    return bus_service.listar_sillas_bus(db, bus_id)


@router.get(
    "/{bus_id}/documentos",
    response_model=list[DocumentoBusOut],
    responses={404: {"model": ErrorOut}},
)
def listar_documentos_bus_admin(
    bus_id: int,
    db: DbSession,
    hoy: HoyDep,
    tipo: TipoDocumentoBusLiteral | None = None,
):
    return documento_bus_service.listar_documentos_bus(
        db,
        bus_id,
        tipo=tipo,
        hoy=hoy,
    )


@router.post(
    "/{bus_id}/documentos",
    response_model=DocumentoBusOut,
    status_code=201,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def registrar_documento_bus_admin(
    bus_id: int,
    datos: DocumentoBusIn,
    db: DbSession,
    hoy: HoyDep,
):
    return documento_bus_service.registrar_documento_bus(db, bus_id, datos, hoy=hoy)


@router.patch(
    "/{bus_id}/documentos/{documento_id}",
    response_model=DocumentoBusOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def corregir_documento_bus_admin(
    bus_id: int,
    documento_id: int,
    datos: DocumentoBusUpdate,
    db: DbSession,
    hoy: HoyDep,
):
    return documento_bus_service.corregir_documento_bus(
        db,
        bus_id,
        documento_id,
        datos,
        hoy=hoy,
    )
