from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.tiquetes_reembolsos import (
    AbordajeIn,
    AbordajeOut,
    EstadoTiqueteLiteral,
    TiqueteAbordajeItemOut,
)
from app.services import tiquete_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
OperadorOAdmin = Annotated[
    Usuario, Depends(require_roles("operador", "administrador"))
]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/operacion",
    tags=["Abordaje"],
    dependencies=[
        Depends(require_roles("operador", "administrador")),
        Depends(_cache_no_store),
    ],
)


@router.post(
    "/abordaje/validar",
    response_model=AbordajeOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def validar_abordaje_qr(
    datos: AbordajeIn,
    actor: OperadorOAdmin,
    db: DbSession,
):
    return tiquete_service.validar_abordaje(
        db,
        codigo=datos.codigo,
        actor_id=int(actor.id),
    )


@router.get(
    "/viajes/{viaje_id}/tiquetes",
    response_model=Pagina[TiqueteAbordajeItemOut],
    responses={404: {"model": ErrorOut}},
)
def listar_tiquetes_abordaje(
    viaje_id: Annotated[int, Path(gt=0)],
    paginacion: PaginacionDep,
    db: DbSession,
    estado: EstadoTiqueteLiteral | None = None,
    q: str | None = None,
):
    items, total = tiquete_service.listar_abordaje_viaje(
        db,
        viaje_id,
        paginacion,
        estado=estado,
        q=q,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )
