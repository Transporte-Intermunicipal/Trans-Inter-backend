from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.database import get_db
from app.models import Usuario
from app.schemas.admin import (
    EstadoUsuarioFiltroLiteral,
    EstadoUsuarioIn,
    RolUsuarioFiltroLiteral,
    UsuarioAdminIn,
    UsuarioAdminOut,
    UsuarioAdminUpdate,
)
from app.schemas.comun import ErrorOut, Pagina
from app.services import usuario_admin_service
from app.utils.paginacion import Paginacion, obtener_paginacion

DbSession = Annotated[Session, Depends(get_db)]
PaginacionDep = Annotated[Paginacion, Depends(obtener_paginacion)]
AdminActual = Annotated[Usuario, Depends(require_roles("administrador"))]


def _cache_admin(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/usuarios",
    tags=["Admin - usuarios"],
    dependencies=[Depends(require_roles("administrador")), Depends(_cache_admin)],
)


@router.get("", response_model=Pagina[UsuarioAdminOut])
def listar_usuarios_admin(
    paginacion: PaginacionDep,
    db: DbSession,
    rol: RolUsuarioFiltroLiteral | None = None,
    estado: EstadoUsuarioFiltroLiteral | None = None,
    q: str | None = None,
):
    items, total = usuario_admin_service.listar_usuarios(
        db,
        paginacion,
        rol=rol,
        estado=estado,
        q=q,
    )
    return Pagina(
        items=[UsuarioAdminOut.model_validate(item) for item in items],
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
    )


@router.get(
    "/{usuario_id}",
    response_model=UsuarioAdminOut,
    responses={404: {"model": ErrorOut}},
)
def obtener_usuario_admin(
    usuario_id: Annotated[int, Path(gt=0)],
    db: DbSession,
):
    return usuario_admin_service.obtener_usuario(db, usuario_id)


@router.post(
    "",
    response_model=UsuarioAdminOut,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def crear_usuario_admin(
    datos: UsuarioAdminIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return usuario_admin_service.crear_usuario(db, datos, actor_id=admin_actual.id)


@router.patch(
    "/{usuario_id}",
    response_model=UsuarioAdminOut,
    responses={404: {"model": ErrorOut}, 422: {"model": ErrorOut}},
)
def editar_usuario_admin(
    usuario_id: Annotated[int, Path(gt=0)],
    datos: UsuarioAdminUpdate,
    admin_actual: AdminActual,
    db: DbSession,
):
    return usuario_admin_service.editar_usuario(
        db, usuario_id, datos, actor_id=admin_actual.id
    )


@router.patch(
    "/{usuario_id}/estado",
    response_model=UsuarioAdminOut,
    responses={
        404: {"model": ErrorOut},
        409: {"model": ErrorOut},
        422: {"model": ErrorOut},
    },
)
def cambiar_estado_usuario_admin(
    usuario_id: Annotated[int, Path(gt=0)],
    datos: EstadoUsuarioIn,
    admin_actual: AdminActual,
    db: DbSession,
):
    return usuario_admin_service.cambiar_estado_usuario(
        db,
        usuario_id,
        datos.estado,
        actor_id=admin_actual.id,
    )
