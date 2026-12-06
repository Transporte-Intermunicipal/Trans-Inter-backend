from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.admin import (
    PoliticaHistorialItemOut,
    PoliticaReembolsoIn,
    PoliticaReembolsoOut,
)
from app.schemas.comun import ErrorOut, Pagina
from app.services import politica_reembolso_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router_publico = APIRouter(
    prefix="/politica-reembolso",
    tags=["Política de reembolso"],
)


@router_publico.get("", response_model=PoliticaReembolsoOut)
def obtener_politica_reembolso_publica(
    response: Response,
    db: DbSession,
):
    response.headers["Cache-Control"] = "public, max-age=60"
    return politica_reembolso_service.obtener_vigente(db)


router_admin = APIRouter(
    prefix="/admin/politica-reembolso",
    tags=["Política de reembolso"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router_admin.get("", response_model=PoliticaReembolsoOut)
def obtener_politica_reembolso_admin(db: DbSession):
    return politica_reembolso_service.obtener_vigente(db)


@router_admin.get("/historial", response_model=Pagina[PoliticaHistorialItemOut])
def listar_historial_politica_admin(
    paginacion: PaginacionDep,
    db: DbSession,
):
    items, total = politica_reembolso_service.listar_historial(db, paginacion)
    return Pagina(
        items=[PoliticaHistorialItemOut.model_validate(item) for item in items],
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router_admin.put(
    "",
    response_model=PoliticaReembolsoOut,
    responses={422: {"model": ErrorOut}},
)
def reemplazar_politica_reembolso_admin(
    datos: PoliticaReembolsoIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return politica_reembolso_service.reemplazar_vigente(
        db, datos, actor_id=admin_actual.id
    )
