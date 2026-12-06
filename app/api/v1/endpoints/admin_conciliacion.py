from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.schemas.transversal import ConciliacionOut
from app.services import conciliacion_service

DbSession = Annotated[Session, Depends(get_db)]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/conciliacion",
    tags=["Conciliación"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_no_store)],
)


@router.get("", response_model=ConciliacionOut)
def consultar_conciliacion_admin(db: DbSession):
    return conciliacion_service.ejecutar_conciliacion(db)
