from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.schemas.catalogo import EstadoIn, TerminalIn, TerminalOut, TerminalUpdate
from app.schemas.comun import ErrorOut, Pagina
from app.services import terminal_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]


def _cache_publico(response: Response) -> None:
    response.headers["Cache-Control"] = "public, max-age=60"


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router_publico = APIRouter(
    prefix="/terminales",
    tags=["Catálogo público"],
    dependencies=[Depends(_cache_publico)],
)

router_admin = APIRouter(
    prefix="/admin/terminales",
    tags=["Catálogo administración"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router_publico.get("", response_model=Pagina[TerminalOut])
def listar_terminales_publico(
    paginacion: PaginacionDep,
    db: DbSession,
    ciudad: str | None = None,
    q: str | None = None,
):
    items, total = terminal_service.listar_terminales(
        db,
        paginacion,
        solo_activas=True,
        ciudad=ciudad,
        q=q,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router_publico.get(
    "/{terminal_id}",
    response_model=TerminalOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_terminal_publico(
    terminal_id: int,
    db: DbSession,
):
    return terminal_service.obtener_terminal(db, terminal_id, solo_activas=True)


@router_admin.get("", response_model=Pagina[TerminalOut])
def listar_terminales_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    estado: Literal["activa", "inactiva"] | None = None,
    ciudad: str | None = None,
    q: str | None = None,
):
    items, total = terminal_service.listar_terminales(
        db,
        paginacion,
        solo_activas=False,
        estado=estado,
        ciudad=ciudad,
        q=q,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router_admin.get(
    "/{terminal_id}",
    response_model=TerminalOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_terminal_admin(
    terminal_id: int,
    db: DbSession,
):
    return terminal_service.obtener_terminal(db, terminal_id, solo_activas=False)


@router_admin.post(
    "",
    response_model=TerminalOut,
    status_code=201,
    responses={409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def crear_terminal_admin(
    datos: TerminalIn,
    db: DbSession,
):
    return terminal_service.crear_terminal(db, datos)


@router_admin.patch(
    "/{terminal_id}",
    response_model=TerminalOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def editar_terminal_admin(
    terminal_id: int,
    datos: TerminalUpdate,
    db: DbSession,
):
    return terminal_service.editar_terminal(db, terminal_id, datos)


@router_admin.patch(
    "/{terminal_id}/estado",
    response_model=TerminalOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def cambiar_estado_terminal_admin(
    terminal_id: int,
    datos: EstadoIn,
    db: DbSession,
):
    return terminal_service.cambiar_estado_terminal(db, terminal_id, datos.estado)
