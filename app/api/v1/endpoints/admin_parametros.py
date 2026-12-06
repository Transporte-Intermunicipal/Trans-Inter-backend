from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.admin import ParametroOut, ParametroUpdateIn
from app.schemas.comun import ErrorOut
from app.services import parametro_admin_service

DbSession = Annotated[Session, Depends(get_db)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/parametros",
    tags=["Admin - parámetros"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get("", response_model=list[ParametroOut])
def listar_parametros_admin(db: DbSession):
    return parametro_admin_service.listar_parametros(db)


@router.get(
    "/{clave}",
    response_model=ParametroOut,
    responses={404: {"model": ErrorOut}},
)
def obtener_parametro_admin(
    clave: str,
    db: DbSession,
):
    return parametro_admin_service.obtener_parametro_detalle(db, clave)


@router.patch(
    "/{clave}",
    response_model=ParametroOut,
    responses={404: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def actualizar_parametro_admin(
    clave: str,
    datos: ParametroUpdateIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return parametro_admin_service.actualizar_parametro(
        db,
        clave,
        datos,
        actor_id=admin_actual.id,
    )
