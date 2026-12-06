from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.consulta import (
    MapaSillasOut,
    ViajePublicoDetalleOut,
    ViajePublicoOut,
)
from app.services import consulta_viajes_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]

router = APIRouter(
    prefix="/viajes",
    tags=["Consulta pública"],
)


@router.get(
    "",
    response_model=Pagina[ViajePublicoOut],
    responses={422: {"model": ErrorOut}},
)
def buscar_viajes_publico(
    origen_id: Annotated[int, Query(gt=0)],
    destino_id: Annotated[int, Query(gt=0)],
    fecha: date,
    paginacion: PaginacionDep,
    db: DbSession,
):
    items, total = consulta_viajes_service.buscar_viajes(
        db,
        origen_id=origen_id,
        destino_id=destino_id,
        fecha=fecha,
        paginacion=paginacion,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.get(
    "/{viaje_id}",
    response_model=ViajePublicoDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_viaje_publico(
    viaje_id: Annotated[int, Path(gt=0)],
    db: DbSession,
):
    return consulta_viajes_service.detalle_viaje(db, viaje_id)


@router.get(
    "/{viaje_id}/sillas",
    response_model=MapaSillasOut,
    responses={404: {"model": ErrorOut}},
)
def mapa_sillas_publico(
    viaje_id: Annotated[int, Path(gt=0)],
    response: Response,
    db: DbSession,
):
    response.headers["Cache-Control"] = "no-store"
    return consulta_viajes_service.mapa_sillas(db, viaje_id)
