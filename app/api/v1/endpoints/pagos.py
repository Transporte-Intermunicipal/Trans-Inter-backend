from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.comun import ErrorOut, Pagina
from app.schemas.pagos import (
    IniciarPagoIn,
    PagoOut,
    PagoRevisionOut,
    ResolucionRevisionIn,
    ResumenPagosCompraOut,
    SimularPagoIn,
    WebhookResultadoOut,
)
from app.services import pago_revision_service, pago_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
UsuarioActual = Annotated[Usuario, Depends(get_current_user)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router_usuario = APIRouter(
    tags=["Pagos"],
    dependencies=[Depends(_cache_no_store)],
)


@router_usuario.post(
    "/compras/{compra_id}/pagos",
    response_model=PagoOut,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: {"model": ErrorOut},
        409: {"model": ErrorOut},
        422: {"model": ErrorOut},
    },
)
def iniciar_pago_compra(
    compra_id: Annotated[int, Path(gt=0)],
    datos: IniciarPagoIn,
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return pago_service.iniciar_pago(
        db,
        compra_id=compra_id,
        usuario_id=usuario_actual.id,
        metodo=datos.metodo,
    )


@router_usuario.get(
    "/compras/{compra_id}/pagos",
    response_model=ResumenPagosCompraOut,
    responses={404: {"model": ErrorOut}},
)
def listar_pagos_de_compra(
    compra_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return pago_service.listar_pagos_compra(db, compra_id, usuario_actual)


@router_usuario.get(
    "/pagos/por-referencia/{referencia_externa}",
    response_model=PagoOut,
    responses={404: {"model": ErrorOut}},
)
def obtener_detalle_pago_por_referencia(
    referencia_externa: Annotated[str, Path(min_length=1, max_length=100)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return pago_service.obtener_pago_por_referencia(
        db, referencia_externa, usuario_actual
    )


@router_usuario.post(
    "/pagos/por-referencia/{referencia_externa}/simular",
    response_model=WebhookResultadoOut,
    responses={404: {"model": ErrorOut}, 409: {"model": ErrorOut}},
)
def simular_pago_en_pasarela(
    referencia_externa: Annotated[str, Path(min_length=1, max_length=100)],
    datos: SimularPagoIn,
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return pago_service.simular_resultado_pasarela(
        db,
        referencia_externa=referencia_externa,
        accion=datos.accion,
        usuario_actual=usuario_actual,
    )


@router_usuario.get(
    "/pagos/{pago_id}",
    response_model=PagoOut,
    responses={404: {"model": ErrorOut}},
)
def obtener_detalle_pago(
    pago_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return pago_service.obtener_pago(db, pago_id, usuario_actual)


@router_usuario.post(
    "/pagos/{pago_id}/verificar",
    response_model=WebhookResultadoOut,
    responses={404: {"model": ErrorOut}, 502: {"model": ErrorOut}},
)
def verificar_pago_con_pasarela(
    pago_id: Annotated[int, Path(gt=0)],
    usuario_actual: UsuarioActual,
    db: DbSession,
):
    return pago_service.verificar_estado_pago(
        db,
        pago_id=pago_id,
        usuario_actual=usuario_actual,
    )


router_admin = APIRouter(
    prefix="/admin/pagos",
    tags=["Pagos - admin"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_no_store)],
)


@router_admin.get(
    "/en-revision",
    response_model=Pagina[PagoRevisionOut],
)
def listar_pagos_en_revision(
    paginacion: PaginacionDep,
    db: DbSession,
):
    items, total = pago_revision_service.listar_en_revision(db, paginacion)
    return Pagina(
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router_admin.post(
    "/{pago_id}/validar",
    response_model=WebhookResultadoOut,
    responses={
        404: {"model": ErrorOut},
        409: {"model": ErrorOut},
        422: {"model": ErrorOut},
    },
)
def validar_pago_revision(
    pago_id: Annotated[int, Path(gt=0)],
    datos: ResolucionRevisionIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return pago_revision_service.validar_pago(
        db,
        pago_id,
        observacion=datos.observacion,
        actor_id=admin_actual.id,
    )


@router_admin.post(
    "/{pago_id}/descartar",
    response_model=WebhookResultadoOut,
    responses={
        404: {"model": ErrorOut},
        409: {"model": ErrorOut},
        422: {"model": ErrorOut},
    },
)
def descartar_pago_revision(
    pago_id: Annotated[int, Path(gt=0)],
    datos: ResolucionRevisionIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return pago_revision_service.descartar_pago(
        db,
        pago_id,
        observacion=datos.observacion,
        actor_id=admin_actual.id,
    )
