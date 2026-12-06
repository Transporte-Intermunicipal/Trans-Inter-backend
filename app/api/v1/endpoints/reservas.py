from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut
from app.schemas.reservas import ReservaIn, ReservaOut
from app.services import reserva_service

DbSession = Annotated[Session, Depends(get_db)]
UsuarioActual = Annotated[Usuario, Depends(get_current_user)]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/reservas",
    tags=["Reservas"],
    dependencies=[Depends(_cache_no_store)],
)


@router.post(
    "",
    response_model=ReservaOut,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"model": ErrorOut},
        409: {"model": ErrorOut},
        422: {"model": ErrorOut},
    },
)
def crear_reserva_usuario(
    datos: ReservaIn,
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return reserva_service.crear_reserva(
        db,
        usuario_id=usuario_actual.id,
        datos=datos,
    )


@router.get(
    "/activa",
    response_model=ReservaOut,
    responses={404: {"model": ErrorOut}},
)
def obtener_reserva_activa_usuario(
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return reserva_service.obtener_activa(db, usuario_actual.id)


@router.get(
    "/{reserva_id}",
    response_model=ReservaOut,
    responses={404: {"model": ErrorOut}},
)
def obtener_reserva_detalle(
    reserva_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return reserva_service.obtener_detalle(db, reserva_id, usuario_actual)


@router.post(
    "/{reserva_id}/liberar",
    response_model=ReservaOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def liberar_reserva_usuario(
    reserva_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return reserva_service.liberar_reserva(db, reserva_id, usuario_actual)
