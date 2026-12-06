from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.models import ParametroSistema
from app.schemas.admin import ParametroUpdateIn
from app.services.admin_validaciones import validar_valor_parametro
from app.services.auditoria_service import registrar_auditoria
from app.utils.fechas import ahora_utc


def listar_parametros(db: Session) -> list[ParametroSistema]:
    """Lista todas las claves de parametro_sistema ordenadas por clave."""
    return list(
        db.scalars(
            select(ParametroSistema).order_by(ParametroSistema.clave.asc())
        ).all()
    )


def obtener_parametro_detalle(db: Session, clave: str) -> ParametroSistema:
    """Obtiene el detalle de un parámetro por su clave o responde 404."""
    parametro = db.get(ParametroSistema, clave)
    if parametro is None:
        raise ErrorNegocio(
            codigo="PARAMETRO_NO_ENCONTRADO",
            detail=f"No existe el parámetro '{clave}'.",
            status=404,
        )
    return parametro


def actualizar_parametro(
    db: Session,
    clave: str,
    datos: ParametroUpdateIn,
    *,
    actor_id: int,
) -> ParametroSistema:
    """Valida, normaliza y actualiza el valor de un parámetro existente."""
    parametro = db.scalar(
        select(ParametroSistema)
        .where(ParametroSistema.clave == clave)
        .with_for_update()
    )
    if parametro is None:
        raise ErrorNegocio(
            codigo="PARAMETRO_NO_ENCONTRADO",
            detail=f"No existe el parámetro '{clave}'.",
            status=404,
        )

    valor_anterior = parametro.valor
    valor_validado = validar_valor_parametro(
        parametro.clave,
        parametro.tipo_dato,
        datos.valor,
    )
    ahora = ahora_utc()
    parametro.valor = valor_validado
    parametro.actualizado_por_id = actor_id
    parametro.actualizado_en = ahora

    try:
        registrar_auditoria(
            db,
            actor_tipo="usuario",
            usuario_id=actor_id,
            entidad="parametro_sistema",
            entidad_id=0,
            accion="actualizar_parametro",
            valores_anteriores={"clave": parametro.clave, "valor": valor_anterior},
            valores_nuevos={"clave": parametro.clave, "valor": valor_validado},
            creado_en=ahora,
        )
        db.commit()
        db.refresh(parametro)
    except IntegrityError as error:
        db.rollback()
        raise ErrorNegocio(
            codigo="PARAMETRO_VALOR_INVALIDO",
            detail="El valor no cumple las restricciones de parametro_sistema.",
            status=422,
        ) from error

    return parametro
