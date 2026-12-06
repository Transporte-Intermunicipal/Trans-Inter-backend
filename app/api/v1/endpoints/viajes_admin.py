from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.tiquetes_reembolsos import (
    CambiarConductorIn,
    CancelarViajeResultadoOut,
)
from app.schemas.viajes import (
    CancelarViajeIn,
    EstadoViajeLiteral,
    ReprogramacionOut,
    ReprogramarViajeIn,
    ReprogramarViajeOut,
    ViajeDetalleOut,
    ViajeIn,
    ViajeOut,
    ViajeUpdate,
)
from app.services import viaje_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/viajes",
    tags=["Viajes - admin"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get("", response_model=Pagina[ViajeOut])
def listar_viajes_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    estado: EstadoViajeLiteral | None = None,
    ruta_id: Annotated[int | None, Query(gt=0)] = None,
    bus_id: Annotated[int | None, Query(gt=0)] = None,
    conductor_id: Annotated[int | None, Query(gt=0)] = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
):
    items, total = viaje_service.listar_viajes(
        db,
        paginacion,
        estado=estado,
        ruta_id=ruta_id,
        bus_id=bus_id,
        conductor_id=conductor_id,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.get(
    "/{viaje_id}",
    response_model=ViajeDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def obtener_viaje_admin(
    viaje_id: Annotated[int, Path(gt=0)],
    db: DbSession,
):
    return viaje_service.obtener_viaje(db, viaje_id)


@router.post(
    "",
    response_model=ViajeDetalleOut,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def programar_viaje_admin(
    datos: ViajeIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return viaje_service.programar_viaje(
        db,
        datos,
        actor_id=admin_actual.id,
    )


@router.patch(
    "/{viaje_id}",
    response_model=ViajeDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def editar_viaje_admin(
    viaje_id: Annotated[int, Path(gt=0)],
    datos: ViajeUpdate,
    db: DbSession,
):
    return viaje_service.editar_viaje(db, viaje_id, datos)


@router.post(
    "/{viaje_id}/reprogramar",
    response_model=ReprogramarViajeOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def reprogramar_viaje_admin(
    viaje_id: Annotated[int, Path(gt=0)],
    datos: ReprogramarViajeIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return viaje_service.reprogramar_viaje(
        db,
        viaje_id,
        datos,
        actor_id=admin_actual.id,
    )


@router.patch(
    "/{viaje_id}/conductor",
    response_model=ViajeDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def cambiar_conductor_viaje_admin(
    viaje_id: Annotated[int, Path(gt=0)],
    datos: CambiarConductorIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return viaje_service.cambiar_conductor(
        db,
        viaje_id,
        datos.conductor_id,
        actor_id=admin_actual.id,
    )


@router.post(
    "/{viaje_id}/cancelar",
    response_model=CancelarViajeResultadoOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def cancelar_viaje_admin(
    viaje_id: Annotated[int, Path(gt=0)],
    datos: CancelarViajeIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return viaje_service.cancelar_viaje(
        db,
        viaje_id,
        datos.motivo,
        actor_id=admin_actual.id,
    )


@router.get(
    "/{viaje_id}/reprogramaciones",
    response_model=list[ReprogramacionOut],
    responses={404: {"model": ErrorOut}},
)
def listar_reprogramaciones_viaje_admin(
    viaje_id: Annotated[int, Path(gt=0)],
    db: DbSession,
):
    return viaje_service.listar_reprogramaciones(db, viaje_id)
