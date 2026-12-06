from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.schemas.comun import Pagina
from app.schemas.flota import AlertaDocumentoOut, OrigenAlertaLiteral
from app.schemas.reportes import ViajeEnRiesgoOut
from app.services import alerta_documentos_service, alerta_viajes_service
from app.services.parametros import obtener_parametro
from app.utils.fechas import ahora_utc, hoy_bogota
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
HoyDep = Annotated[date, Depends(hoy_bogota)]
AhoraDep = Annotated[datetime, Depends(ahora_utc)]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/alertas",
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get(
    "/documentos",
    response_model=Pagina[AlertaDocumentoOut],
    tags=["Flota - alertas"],
)
def listar_alertas_documentos_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    hoy: HoyDep,
    origen: OrigenAlertaLiteral | None = None,
):
    alerta_dias = obtener_parametro(db, "documentos_alerta_dias", int)
    items, total = alerta_documentos_service.listar_alertas_documentos(
        db,
        paginacion,
        hoy=hoy,
        alerta_dias=alerta_dias,
        origen=origen,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.get(
    "/viajes-en-riesgo",
    response_model=Pagina[ViajeEnRiesgoOut],
    tags=["Viajes - alertas"],
)
def listar_viajes_en_riesgo_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    ahora: AhoraDep,
):
    items, total = alerta_viajes_service.listar_viajes_en_riesgo(
        db,
        paginacion,
        ahora=ahora,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )
