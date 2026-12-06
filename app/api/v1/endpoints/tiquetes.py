from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.errors import ErrorNegocio
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.tiquetes_reembolsos import (
    CancelacionOut,
    CancelacionPreviewOut,
    CancelarTiqueteIn,
    EstadoTiqueteLiteral,
    TiqueteDetalleOut,
    TiqueteOut,
)
from app.services import cancelacion_service, tiquete_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
UsuarioActual = Annotated[Usuario, Depends(get_current_user)]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    tags=["Tiquetes"],
    dependencies=[Depends(_cache_no_store)],
)


@router.get("/mis-tiquetes", response_model=Pagina[TiqueteOut])
def listar_mis_tiquetes(
    paginacion: PaginacionDep,
    usuario_actual: UsuarioActual,
    db: DbSession,
    estado: EstadoTiqueteLiteral | None = None,
    viaje_id: Annotated[int | None, Query(gt=0)] = None,
):
    items, total = tiquete_service.listar_mis_tiquetes(
        db,
        int(usuario_actual.id),
        paginacion,
        estado=estado,
        viaje_id=viaje_id,
    )
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.get(
    "/tiquetes/{tiquete_id}",
    response_model=TiqueteDetalleOut,
    responses={404: {"model": ErrorOut}},
)
def detalle_mi_tiquete(
    tiquete_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return tiquete_service.detalle_tiquete(
        db,
        tiquete_id,
        usuario_id=int(usuario_actual.id),
        rol=usuario_actual.rol,
    )


@router.get(
    "/tiquetes/{tiquete_id}/qr",
    responses={
        200: {"content": {"image/png": {}}},
        404: {"model": ErrorOut},
    },
)
def qr_mi_tiquete(
    tiquete_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    png = tiquete_service.obtener_qr_tiquete(
        db,
        tiquete_id,
        usuario_id=int(usuario_actual.id),
        rol=usuario_actual.rol,
    )
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/tiquetes/{tiquete_id}/cancelacion/preview",
    response_model=CancelacionPreviewOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def preview_cancelacion_tiquete(
    tiquete_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return cancelacion_service.preview_cancelacion(
        db,
        tiquete_id,
        usuario_id=int(usuario_actual.id),
    )


@router.post(
    "/tiquetes/{tiquete_id}/cancelar",
    response_model=CancelacionOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def cancelar_mi_tiquete(
    tiquete_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
    datos: Annotated[CancelarTiqueteIn | None, Body()] = None,
):
    if datos is not None and not datos.confirmado:
        raise ErrorNegocio(
            codigo="VALIDACION",
            detail="Debe confirmar la cancelación del tiquete.",
            status=422,
        )
    return cancelacion_service.cancelar_tiquete(
        db,
        tiquete_id,
        usuario_id=int(usuario_actual.id),
    )
