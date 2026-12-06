from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.tiquetes_reembolsos import (
    EstadoReembolsoLiteral,
    MotivoReembolsoLiteral,
    ReembolsoOut,
    ResolverReembolsoIn,
)
from app.services import reembolso_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/reembolsos",
    tags=["Reembolsos - admin"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get("", response_model=Pagina[ReembolsoOut])
def listar_reembolsos_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    estado: EstadoReembolsoLiteral | None = None,
    motivo: MotivoReembolsoLiteral | None = None,
    pago_id: Annotated[int | None, Query(gt=0)] = None,
    compra_id: Annotated[int | None, Query(gt=0)] = None,
):
    items, total = reembolso_service.listar_reembolsos(
        db,
        paginacion,
        estado=estado,
        motivo=motivo,
        pago_id=pago_id,
        compra_id=compra_id,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.post(
    "/{reembolso_id}/resolver",
    response_model=ReembolsoOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def resolver_reembolso_manual(
    reembolso_id: Annotated[int, Path(gt=0)],
    datos: ResolverReembolsoIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return reembolso_service.resolver_manual(
        db,
        reembolso_id,
        datos,
        actor_id=int(admin_actual.id),
    )
