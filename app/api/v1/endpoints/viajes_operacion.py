from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.viajes import (
    EstadoOperacionLiteral,
    ViajeDetalleOut,
    ViajeOut,
)
from app.services import viaje_operacion_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
OperadorActual = Annotated[Usuario, Depends(require_roles("operador", "administrador"))]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/operacion/viajes",
    tags=["Viajes - operación"],
    dependencies=[
        Depends(require_roles("operador", "administrador")),
        Depends(_cache_no_store),
    ],
)


@router.get("", response_model=Pagina[ViajeOut])
def listar_operacion_viajes(
    paginacion: PaginacionDep,
    db: DbSession,
    estado: EstadoOperacionLiteral | None = None,
    fecha: date | None = None,
    terminal_origen_id: Annotated[int | None, Query(gt=0)] = None,
):
    items, total = viaje_operacion_service.listar_operacion(
        db,
        paginacion,
        estado=estado,
        fecha=fecha,
        terminal_origen_id=terminal_origen_id,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.post(
    "/{viaje_id}/iniciar",
    response_model=ViajeDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def iniciar_viaje_operacion(
    viaje_id: Annotated[int, Path(gt=0)],
    operador_actual: OperadorActual,
    db: DbSession,
):
    return viaje_operacion_service.iniciar_viaje(
        db, viaje_id, actor_id=operador_actual.id
    )


@router.post(
    "/{viaje_id}/finalizar",
    response_model=ViajeDetalleOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def finalizar_viaje_operacion(
    viaje_id: Annotated[int, Path(gt=0)],
    operador_actual: OperadorActual,
    db: DbSession,
):
    return viaje_operacion_service.finalizar_viaje(
        db, viaje_id, actor_id=operador_actual.id
    )
