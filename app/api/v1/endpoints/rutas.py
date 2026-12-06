from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.catalogo import (
    EstadoIn,
    ParadasIn,
    RutaDetalleOut,
    RutaIn,
    RutaOut,
    RutaUpdate,
    TerminalResumen,
)
from app.schemas.comun import ErrorOut, Pagina
from app.services import ruta_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_publico(response: Response) -> None:
    response.headers["Cache-Control"] = "public, max-age=60"


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router_publico = APIRouter(
    prefix="/rutas",
    tags=["Catálogo público"],
    dependencies=[Depends(_cache_publico)],
)

router_admin = APIRouter(
    prefix="/admin/rutas",
    tags=["Catálogo administración"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router_publico.get("", response_model=Pagina[RutaOut])
def listar_rutas_publico(
    paginacion: PaginacionDep,
    db: DbSession,
    origen_id: int | None = None,
    destino_id: int | None = None,
):
    items, total = ruta_service.listar_rutas(
        db,
        paginacion,
        solo_activas=True,
        origen_id=origen_id,
        destino_id=destino_id,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


# Registro explícito antes de GET /rutas/{ruta_id} (decisión 19)
@router_publico.get("/origenes", response_model=list[TerminalResumen])
def listar_origenes_publico(
    db: DbSession,
):
    return ruta_service.listar_origenes_activos(db)


@router_publico.get("/destinos", response_model=list[TerminalResumen])
def listar_destinos_publico(
    origen_id: Annotated[int, Query(gt=0, description="ID de la terminal de origen")],
    db: DbSession,
):
    return ruta_service.listar_destinos_activos(db, origen_id)


@router_publico.get(
    "/{ruta_id}",
    response_model=RutaDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_ruta_publico(
    ruta_id: int,
    db: DbSession,
):
    return ruta_service.obtener_ruta(db, ruta_id, solo_activas=True)


@router_admin.get("", response_model=Pagina[RutaOut])
def listar_rutas_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    estado: Literal["activa", "inactiva"] | None = None,
    origen_id: int | None = None,
    destino_id: int | None = None,
):
    items, total = ruta_service.listar_rutas(
        db,
        paginacion,
        solo_activas=False,
        estado=estado,
        origen_id=origen_id,
        destino_id=destino_id,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router_admin.get(
    "/{ruta_id}",
    response_model=RutaDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_ruta_admin(
    ruta_id: int,
    db: DbSession,
):
    return ruta_service.obtener_ruta(db, ruta_id, solo_activas=False)


@router_admin.post(
    "",
    response_model=RutaOut,
    status_code=201,
    responses={409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def crear_ruta_admin(
    datos: RutaIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return ruta_service.crear_ruta(db, datos, actor_id=admin_actual.id)


@router_admin.patch(
    "/{ruta_id}",
    response_model=RutaOut,
    responses={404: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def editar_ruta_admin(
    ruta_id: int,
    datos: RutaUpdate,
    admin_actual: AdminActual,
    db: DbSession,
):
    return ruta_service.editar_ruta(db, ruta_id, datos, actor_id=admin_actual.id)


@router_admin.patch(
    "/{ruta_id}/estado",
    response_model=RutaOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def cambiar_estado_ruta_admin(
    ruta_id: int,
    datos: EstadoIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return ruta_service.cambiar_estado_ruta(
        db,
        ruta_id,
        datos.estado,
        actor_id=admin_actual.id,
    )


@router_admin.put(
    "/{ruta_id}/paradas",
    response_model=RutaDetalleOut,
    responses={404: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def reemplazar_paradas_admin(
    ruta_id: int,
    datos: ParadasIn,
    db: DbSession,
):
    return ruta_service.reemplazar_paradas(db, ruta_id, datos)
