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
    ConductorDetalleOut,
    ConductorIn,
    ConductorOut,
    ConductorUpdate,
    EstadoConductorIn,
    EstadoConductorLiteral,
)
from app.schemas.viajes import ConductorDisponibleOut
from app.services import conductor_service, viaje_service
from app.utils.fechas import hoy_bogota
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
HoyDep = Annotated[date, Depends(hoy_bogota)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/conductores",
    tags=["Flota - conductores"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get("", response_model=Pagina[ConductorOut])
def listar_conductores_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    hoy: HoyDep,
    estado: EstadoConductorLiteral | None = None,
    q: str | None = None,
    licencia_por_vencer: bool | None = None,
):
    items, total = conductor_service.listar_conductores(
        db,
        paginacion,
        estado=estado,
        q=q,
        licencia_por_vencer=licencia_por_vencer,
        hoy=hoy,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.get(
    "/disponibles",
    response_model=list[ConductorDisponibleOut],
    responses={422: {"model": ErrorOut}},
)
def listar_conductores_disponibles_admin(
    salida_programada: AwareDatetime,
    llegada_estimada: AwareDatetime,
    db: DbSession,
    excluir_viaje_id: Annotated[int | None, Query(gt=0)] = None,
):
    return viaje_service.listar_conductores_disponibles(
        db,
        salida_programada=salida_programada,
        llegada_estimada=llegada_estimada,
        excluir_viaje_id=excluir_viaje_id,
    )


@router.get(
    "/{conductor_id}",
    response_model=ConductorDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_conductor_admin(
    conductor_id: int,
    db: DbSession,
    hoy: HoyDep,
):
    return conductor_service.obtener_conductor(db, conductor_id, hoy=hoy)


@router.post(
    "",
    response_model=ConductorDetalleOut,
    status_code=201,
    responses={409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def crear_conductor_admin(
    datos: ConductorIn,
    admin_actual: AdminActual,
    db: DbSession,
    hoy: HoyDep,
):
    return conductor_service.crear_conductor(
        db, datos, hoy=hoy, actor_id=admin_actual.id
    )


@router.patch(
    "/{conductor_id}",
    response_model=ConductorDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def editar_conductor_admin(
    conductor_id: int,
    datos: ConductorUpdate,
    admin_actual: AdminActual,
    db: DbSession,
    hoy: HoyDep,
):
    return conductor_service.editar_conductor(
        db, conductor_id, datos, hoy=hoy, actor_id=admin_actual.id
    )


@router.patch(
    "/{conductor_id}/estado",
    response_model=ConductorDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def cambiar_estado_conductor_admin(
    conductor_id: int,
    datos: EstadoConductorIn,
    admin_actual: AdminActual,
    db: DbSession,
    hoy: HoyDep,
):
    return conductor_service.cambiar_estado_conductor(
        db,
        conductor_id,
        datos.estado,
        hoy=hoy,
        actor_id=admin_actual.id,
    )
