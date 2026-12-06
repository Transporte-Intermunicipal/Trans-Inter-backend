from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.schemas.comun import Pagina
from app.schemas.transversal import ActorTipoLiteral, AuditoriaOut
from app.services import auditoria_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/auditoria",
    tags=["Auditoría"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_no_store)],
)


@router.get("", response_model=Pagina[AuditoriaOut])
def listar_auditoria_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    entidad: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    entidad_id: Annotated[int | None, Query(ge=0)] = None,
    usuario_id: Annotated[int | None, Query(gt=0)] = None,
    actor_tipo: ActorTipoLiteral | None = None,
    accion: Annotated[str | None, Query(min_length=1, max_length=50)] = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
):
    items, total = auditoria_service.consultar_auditoria(
        db,
        paginacion,
        entidad=entidad,
        entidad_id=entidad_id,
        usuario_id=usuario_id,
        actor_tipo=actor_tipo,
        accion=accion,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
    )
    return Pagina(
        items=[AuditoriaOut.model_validate(item) for item in items],
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )
