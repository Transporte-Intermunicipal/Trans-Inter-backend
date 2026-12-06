from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.reservas import (
    CompraDetalleOut,
    CompraOut,
    EstadoCompraFiltroLiteral,
)
from app.services import compra_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
UsuarioActual = Annotated[Usuario, Depends(get_current_user)]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router_usuario = APIRouter(
    prefix="/mis-compras",
    tags=["Compras"],
    dependencies=[Depends(_cache_no_store)],
)


@router_usuario.get("", response_model=Pagina[CompraOut])
def listar_mis_compras(
    paginacion: PaginacionDep,
    usuario_actual: UsuarioActual,
    db: DbSession,
    estado: EstadoCompraFiltroLiteral | None = None,
):
    items, total = compra_service.listar_mis_compras(
        db,
        usuario_actual.id,
        paginacion,
        estado=estado,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router_usuario.get(
    "/{compra_id}",
    response_model=CompraDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_mi_compra(
    compra_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return compra_service.detalle_compra(db, compra_id, usuario_actual)


router_admin = APIRouter(
    prefix="/admin/compras",
    tags=["Compras"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_no_store)],
)


@router_admin.get("", response_model=Pagina[CompraOut])
def listar_compras_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    usuario_id: Annotated[int | None, Query(gt=0)] = None,
    viaje_id: Annotated[int | None, Query(gt=0)] = None,
    estado: EstadoCompraFiltroLiteral | None = None,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
):
    items, total = compra_service.listar_admin_compras(
        db,
        paginacion,
        usuario_id=usuario_id,
        viaje_id=viaje_id,
        estado=estado,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )
