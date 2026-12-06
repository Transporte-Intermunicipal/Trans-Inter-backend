from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.db.transacciones import ejecutar_en_contexto
from app.models import (
    Compra,
    DetalleReserva,
    Pago,
    Reembolso,
    Reserva,
    SillaViaje,
    Viaje,
)
from app.schemas.pagos import (
    MotivoRevisionLiteral,
    PagoRevisionOut,
    WebhookResultadoOut,
)
from app.services.auditoria_service import registrar_auditoria
from app.services.pago_service import (
    aplicar_aprobacion_e2,
    aplicar_reembolso_pago_tardio_e8,
    serializar_monto,
)
from app.utils.fechas import ahora_utc
from app.utils.paginacion import Paginacion


def _es_pago_duplicado(db: Session, pago: Pago) -> bool:
    otro_aprobado = db.scalar(
        select(
            exists(
                select(Pago.id).where(
                    Pago.compra_id == pago.compra_id,
                    Pago.estado == "aprobado",
                    Pago.id != pago.id,
                )
            )
        )
    )
    if otro_aprobado:
        return True
    reemb_dup = db.scalar(
        select(
            exists(
                select(Reembolso.id).where(
                    Reembolso.pago_id == pago.id,
                    Reembolso.motivo == "pago_duplicado",
                    Reembolso.estado != "anulado",
                )
            )
        )
    )
    return bool(reemb_dup)


def listar_en_revision(
    db: Session,
    paginacion: Paginacion,
) -> tuple[list[PagoRevisionOut], int]:
    """Lista paginada de pagos en revisión administrativa ordenados por creado_en ASC."""
    total = int(
        db.scalar(
            select(func.count(Pago.id)).where(Pago.estado == "en_revision")
        )
        or 0
    )
    filas = db.execute(
        select(Pago, Compra)
        .join(Compra, Compra.id == Pago.compra_id)
        .where(Pago.estado == "en_revision")
        .order_by(Pago.creado_en.asc(), Pago.id.asc())
        .offset(paginacion.offset)
        .limit(paginacion.tamano)
    ).all()

    items: list[PagoRevisionOut] = []
    for pago, compra in filas:
        motivo: MotivoRevisionLiteral = (
            "pago_duplicado"
            if _es_pago_duplicado(db, pago)
            else "monto_inconsistente"
        )
        items.append(
            PagoRevisionOut(
                id=int(pago.id),
                compra_id=int(pago.compra_id),
                referencia_externa=pago.referencia_externa,
                metodo=pago.metodo,
                valor=int(pago.valor),
                monto_pasarela=serializar_monto(pago.monto_pasarela),
                estado=pago.estado,
                motivo_revision=motivo,
                creado_en=pago.creado_en,
                fecha_pago=pago.fecha_pago,
                compra_estado=compra.estado,
            )
        )
    return items, total


def _cargar_referencias_revision(
    db: Session | None,
    session_factory: Callable[[], Session] | None,
    pago_id: int,
) -> tuple[int, int, list[int]]:
    ses = session_factory() if session_factory is not None else db
    assert ses is not None
    try:
        pago = ses.get(Pago, pago_id)
        if pago is None:
            raise ErrorNegocio(
                codigo="PAGO_NO_ENCONTRADO",
                detail="Pago no encontrado.",
                status=404,
            )
        compra = ses.get(Compra, pago.compra_id)
        assert compra is not None
        reserva = ses.scalar(
            select(Reserva).where(Reserva.compra_id == compra.id)
        )
        silla_ids = (
            sorted(
                {
                    int(sid)
                    for sid in ses.scalars(
                        select(DetalleReserva.silla_viaje_id).where(
                            DetalleReserva.reserva_id == reserva.id
                        )
                    ).all()
                }
            )
            if reserva is not None
            else []
        )
        return int(compra.id), int(compra.viaje_id), silla_ids
    finally:
        if session_factory is not None:
            ses.close()


def _adjuntar_resolucion_admin(
    existente: dict[str, Any] | list[Any] | None,
    *,
    accion: str,
    observacion: str,
    instante_actual: datetime,
) -> dict[str, Any]:
    base = dict(existente) if isinstance(existente, dict) else {}
    base["resolucion_admin"] = {
        "accion": accion,
        "observacion": observacion,
        "fecha": instante_actual.isoformat(),
    }
    return base


def _bloquear_y_validar_revision(
    ses: Session,
    *,
    pago_id: int,
    compra_id: int,
    viaje_id: int,
    silla_ids: list[int],
) -> tuple[Compra, Reserva | None, list[DetalleReserva], dict[int, SillaViaje], Pago]:
    ses.scalar(select(Viaje.id).where(Viaje.id == viaje_id).with_for_update(read=True))
    sillas = (
        list(
            ses.scalars(
                select(SillaViaje)
                .where(SillaViaje.id.in_(silla_ids))
                .order_by(SillaViaje.id.asc())
                .with_for_update()
            ).all()
        )
        if silla_ids
        else []
    )
    sillas_map = {int(s.id): s for s in sillas}

    compra = ses.scalar(select(Compra).where(Compra.id == compra_id).with_for_update())
    assert compra is not None
    reserva = ses.scalar(
        select(Reserva).where(Reserva.compra_id == compra.id).with_for_update()
    )
    detalles = (
        list(
            ses.scalars(
                select(DetalleReserva)
                .where(DetalleReserva.reserva_id == reserva.id)
                .order_by(DetalleReserva.id.asc())
            ).all()
        )
        if reserva is not None
        else []
    )
    pagos_compra = list(
        ses.scalars(
            select(Pago)
            .where(Pago.compra_id == compra.id)
            .order_by(Pago.id.asc())
            .with_for_update()
        ).all()
    )
    pago = next((p for p in pagos_compra if int(p.id) == pago_id), None)
    if pago is None:
        raise ErrorNegocio(
            codigo="PAGO_NO_ENCONTRADO",
            detail="Pago no encontrado.",
            status=404,
        )
    if pago.estado != "en_revision":
        raise ErrorNegocio(
            codigo="PAGO_NO_EN_REVISION",
            detail="El pago no se encuentra en estado en_revision.",
            status=409,
        )

    otro_aprobado = any(
        p.estado == "aprobado" and int(p.id) != pago_id for p in pagos_compra
    )
    reemb_dup = ses.scalar(
        select(Reembolso.id).where(
            Reembolso.pago_id == pago.id,
            Reembolso.motivo == "pago_duplicado",
            Reembolso.estado != "anulado",
        )
    )
    if otro_aprobado or reemb_dup is not None:
        raise ErrorNegocio(
            codigo="PAGO_DUPLICADO_SOLO_REEMBOLSO",
            detail=(
                "Un pago duplicado en revisión solo puede cerrarse al aprobar su reembolso."
            ),
            status=409,
        )
    return compra, reserva, detalles, sillas_map, pago


def validar_pago(
    db: Session | None,
    pago_id: int,
    *,
    observacion: str,
    actor_id: int | None = None,
    session_factory: Callable[[], Session] | None = None,
    ahora: datetime | None = None,
) -> WebhookResultadoOut:
    """Valida pago en_revision por monto inconsistente: emite E2 o reembolsa E8."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    compra_id, viaje_id, silla_ids = _cargar_referencias_revision(
        db, session_factory, pago_id
    )

    def _unidad(ses: Session) -> WebhookResultadoOut:
        compra, reserva, detalles, sillas_map, pago = _bloquear_y_validar_revision(
            ses,
            pago_id=pago_id,
            compra_id=compra_id,
            viaje_id=viaje_id,
            silla_ids=silla_ids,
        )
        monto_decimal = (
            Decimal(pago.monto_pasarela)
            if pago.monto_pasarela is not None
            else Decimal(pago.valor)
        )
        respuesta_act = _adjuntar_resolucion_admin(
            pago.respuesta_pasarela,
            accion="validado",
            observacion=observacion,
            instante_actual=instante_actual,
        )

        if reserva is not None and reserva.estado == "activa":
            emitidos = aplicar_aprobacion_e2(
                ses,
                compra=compra,
                reserva=reserva,
                pago=pago,
                detalles=detalles,
                sillas_map=sillas_map,
                monto_decimal=monto_decimal,
                instante_actual=instante_actual,
                respuesta_limpia=respuesta_act,
                actor_id=actor_id,
            )
            return WebhookResultadoOut(
                procesado=True,
                idempotente=False,
                accion="E2_VALIDADO_ADMIN",
                pago_estado="aprobado",
                tiquetes_emitidos=emitidos,
                reembolso_id=None,
            )

        reemb_id = aplicar_reembolso_pago_tardio_e8(
            ses,
            pago=pago,
            monto_decimal=monto_decimal,
            instante_actual=instante_actual,
            respuesta_limpia=respuesta_act,
            actor_id=actor_id,
        )
        return WebhookResultadoOut(
            procesado=True,
            idempotente=False,
            accion="E8_VALIDADO_ADMIN_PAGO_TARDIO",
            pago_estado="aprobado",
            tiquetes_emitidos=0,
            reembolso_id=reemb_id,
        )

    return ejecutar_en_contexto(db, session_factory, _unidad)


def descartar_pago(
    db: Session | None,
    pago_id: int,
    *,
    observacion: str,
    actor_id: int | None = None,
    session_factory: Callable[[], Session] | None = None,
    ahora: datetime | None = None,
) -> WebhookResultadoOut:
    """Descarta pago en_revision por monto inconsistente y genera reembolso."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    compra_id, viaje_id, silla_ids = _cargar_referencias_revision(
        db, session_factory, pago_id
    )

    def _unidad(ses: Session) -> WebhookResultadoOut:
        _, _, _, _, pago = _bloquear_y_validar_revision(
            ses,
            pago_id=pago_id,
            compra_id=compra_id,
            viaje_id=viaje_id,
            silla_ids=silla_ids,
        )
        pago.estado = "rechazado"
        pago.respuesta_pasarela = _adjuntar_resolucion_admin(
            pago.respuesta_pasarela,
            accion="descartado",
            observacion=observacion,
            instante_actual=instante_actual,
        )
        ses.flush()

        actor_tipo = "usuario" if actor_id is not None else "sistema"
        registrar_auditoria(
            ses,
            actor_tipo=actor_tipo,
            usuario_id=actor_id,
            entidad="pago",
            entidad_id=int(pago.id),
            accion="descartar_pago",
            valores_anteriores={"estado": "en_revision"},
            valores_nuevos={"estado": "rechazado", "observacion": observacion},
            creado_en=instante_actual,
            flush=False,
        )

        reemb_id: int | None = None
        if pago.monto_pasarela is not None and Decimal(pago.monto_pasarela) > 0:
            reembolso = Reembolso(
                pago_id=pago.id,
                cancelacion_id=None,
                motivo="monto_inconsistente",
                valor=Decimal(pago.monto_pasarela),
                estado="pendiente",
                intentos=0,
            )
            ses.add(reembolso)
            ses.flush()
            reemb_id = int(reembolso.id)
            registrar_auditoria(
                ses,
                actor_tipo=actor_tipo,
                usuario_id=actor_id,
                entidad="reembolso",
                entidad_id=reemb_id,
                accion="crear_reembolso",
                valores_nuevos={"estado": "pendiente", "motivo": "monto_inconsistente"},
                creado_en=instante_actual,
            )

        return WebhookResultadoOut(
            procesado=True,
            idempotente=False,
            accion="DESCARTADO_ADMIN",
            pago_estado="rechazado",
            tiquetes_emitidos=0,
            reembolso_id=reemb_id,
        )

    return ejecutar_en_contexto(db, session_factory, _unidad)
