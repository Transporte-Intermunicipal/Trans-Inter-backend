from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.db.transacciones import ejecutar_en_contexto
from app.models import Compra, Pago, Reembolso, Usuario
from app.schemas.tiquetes_reembolsos import ReembolsoOut, ResolverReembolsoIn
from app.services.auditoria_service import registrar_auditoria
from app.services.notificacion_service import encolar_notificacion
from app.services.viaje_validaciones import asegurar_utc
from app.utils.fechas import ahora_utc
from app.utils.paginacion import Paginacion


def _a_reembolso_out(reembolso: Reembolso, compra_id: int) -> ReembolsoOut:
    return ReembolsoOut(
        id=int(reembolso.id),
        pago_id=int(reembolso.pago_id),
        cancelacion_id=(
            int(reembolso.cancelacion_id)
            if reembolso.cancelacion_id is not None
            else None
        ),
        compra_id=int(compra_id),
        motivo=reembolso.motivo,
        valor=int(reembolso.valor),
        estado=reembolso.estado,
        referencia_externa=reembolso.referencia_externa,
        intentos=int(reembolso.intentos),
        fecha_solicitud=reembolso.fecha_solicitud,
        fecha_resolucion=reembolso.fecha_resolucion,
        creado_en=reembolso.creado_en,
    )


def aprobar_reembolso_y_cerrar_e10(
    ses: Session,
    reembolso: Reembolso,
    *,
    pago: Pago,
    compra: Compra | None,
    referencia_externa: str | None,
    ahora: datetime,
    actor_tipo: str,
    usuario_id: int | None,
    accion_auditoria: str,
    valores_anteriores: dict[str, Any],
    observacion: str | None = None,
) -> None:
    """Aprueba un reembolso, cierra E10 si aplica (RN-PAG-14), audita y notifica."""
    if reembolso.fecha_solicitud is None:
        reembolso.fecha_solicitud = ahora
    reembolso.estado = "aprobado"
    reembolso.fecha_resolucion = ahora
    if referencia_externa:
        reembolso.referencia_externa = referencia_externa

    pago_cerrado = False
    if reembolso.motivo == "pago_duplicado" and pago.estado == "en_revision":
        pago.estado = "rechazado"
        pago_cerrado = True

    valores_nuevos: dict[str, Any] = {
        "estado": "aprobado",
        "referencia_externa": reembolso.referencia_externa,
        "pago_duplicado_cerrado": pago_cerrado,
    }
    if observacion is not None:
        valores_nuevos["observacion"] = observacion

    registrar_auditoria(
        ses,
        actor_tipo=actor_tipo,
        usuario_id=usuario_id,
        entidad="reembolso",
        entidad_id=int(reembolso.id),
        accion=accion_auditoria,
        valores_anteriores=valores_anteriores,
        valores_nuevos=valores_nuevos,
        creado_en=ahora,
        flush=False,
    )

    if compra is not None:
        usuario = ses.get(Usuario, compra.usuario_id)
        if usuario is not None:
            encolar_notificacion(
                ses,
                tipo="reembolso",
                destinatario=usuario.correo,
                usuario_id=int(usuario.id),
                carga={
                    "nombre": usuario.nombre,
                    "valor": int(reembolso.valor),
                    "motivo": reembolso.motivo,
                    "referencia_externa": reembolso.referencia_externa,
                },
            )


def listar_reembolsos(
    db: Session,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
    motivo: str | None = None,
    pago_id: int | None = None,
    compra_id: int | None = None,
) -> tuple[list[ReembolsoOut], int]:
    """Lista paginada de reembolsos para administrador con filtros."""
    filtros = []
    if estado is not None:
        filtros.append(Reembolso.estado == estado)
    if motivo is not None:
        filtros.append(Reembolso.motivo == motivo)
    if pago_id is not None:
        filtros.append(Reembolso.pago_id == pago_id)
    if compra_id is not None:
        filtros.append(Pago.compra_id == compra_id)

    base = (
        select(Reembolso, Pago.compra_id)
        .join(Pago, Pago.id == Reembolso.pago_id)
        .where(*filtros)
    )
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    filas = db.execute(
        base.order_by(Reembolso.creado_en.desc(), Reembolso.id.desc())
        .offset(paginacion.offset)
        .limit(paginacion.tamano)
    ).all()
    items = [_a_reembolso_out(r, c_id) for r, c_id in filas]
    return items, total


def resolver_manual(
    db: Session | None,
    reembolso_id: int,
    datos: ResolverReembolsoIn,
    *,
    actor_id: int,
    ahora: datetime | None = None,
    session_factory: Callable[[], Session] | None = None,
) -> ReembolsoOut:
    """Resuelve manualmente un reembolso en estado en_revision (02 §9)."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()

    def _unidad(ses: Session) -> ReembolsoOut:
        reemb_ref = ses.get(Reembolso, reembolso_id)
        if reemb_ref is None:
            raise ErrorNegocio(
                codigo="REEMBOLSO_NO_ENCONTRADO",
                detail="Reembolso no encontrado.",
                status=404,
            )

        pago = ses.scalar(
            select(Pago)
            .where(Pago.id == reemb_ref.pago_id)
            .with_for_update()
        )
        reembolso = ses.scalar(
            select(Reembolso)
            .where(Reembolso.id == reembolso_id)
            .with_for_update()
        )
        assert pago is not None and reembolso is not None

        if reembolso.estado != "en_revision":
            raise ErrorNegocio(
                codigo="REEMBOLSO_NO_EN_REVISION",
                detail="Solo se pueden resolver manualmente reembolsos en estado en_revision.",
                status=409,
            )

        compra = ses.get(Compra, pago.compra_id)
        estado_previo = reembolso.estado

        if datos.accion == "aprobar":
            monto_cobrado = Decimal(pago.monto_pasarela or 0)
            comprometido = Decimal(
                ses.scalar(
                    select(func.coalesce(func.sum(Reembolso.valor), 0)).where(
                        Reembolso.pago_id == pago.id,
                        Reembolso.estado != "anulado",
                        Reembolso.id != reembolso.id,
                    )
                )
                or 0
            )
            if comprometido + Decimal(reembolso.valor) > monto_cobrado:
                raise ErrorNegocio(
                    codigo="REEMBOLSO_SUPERA_COBRADO",
                    detail="Los reembolsos acumulados superan lo cobrado en la pasarela.",
                    status=409,
                )

            aprobar_reembolso_y_cerrar_e10(
                ses,
                reembolso,
                pago=pago,
                compra=compra,
                referencia_externa=datos.referencia_externa,
                ahora=instante_actual,
                actor_tipo="usuario",
                usuario_id=actor_id,
                accion_auditoria="aprobar_reembolso_manual",
                valores_anteriores={"estado": estado_previo},
                observacion=datos.observacion,
            )
        else:
            if reembolso.fecha_solicitud is None:
                reembolso.fecha_solicitud = instante_actual
            reembolso.estado = "anulado"
            reembolso.fecha_resolucion = instante_actual
            if datos.referencia_externa is not None:
                reembolso.referencia_externa = datos.referencia_externa

            registrar_auditoria(
                ses,
                actor_tipo="usuario",
                usuario_id=actor_id,
                entidad="reembolso",
                entidad_id=int(reembolso.id),
                accion="anular_reembolso_manual",
                valores_anteriores={"estado": estado_previo},
                valores_nuevos={
                    "estado": "anulado",
                    "referencia_externa": reembolso.referencia_externa,
                    "observacion": datos.observacion,
                },
                creado_en=instante_actual,
                flush=False,
            )

        ses.flush()
        return _a_reembolso_out(reembolso, int(pago.compra_id))

    return ejecutar_en_contexto(db, session_factory, _unidad)
