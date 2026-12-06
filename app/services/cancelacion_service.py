from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.db.transacciones import ejecutar_en_contexto
from app.models import (
    Cancelacion,
    Compra,
    Pago,
    Reembolso,
    ReprogramacionViaje,
    SillaViaje,
    Tiquete,
    Usuario,
    Viaje,
)
from app.schemas.tiquetes_reembolsos import CancelacionOut, CancelacionPreviewOut
from app.services.auditoria_service import registrar_auditoria
from app.services.cancelacion_validaciones import (
    calcular_valor_reembolso,
    es_elegible_reprogramacion,
)
from app.services.notificacion_service import encolar_notificacion
from app.services.parametros import obtener_parametro
from app.services.politica_reembolso_service import calcular_porcentaje_reembolso
from app.services.viaje_validaciones import asegurar_utc
from app.utils.fechas import ahora_utc


def _leer_parametro_entero(db: Session, clave: str, default: int) -> int:
    try:
        return obtener_parametro(db, clave, int)
    except ValueError:
        return default


def _evaluar_elegibilidad_y_monto(
    db: Session,
    *,
    tiquete: Tiquete,
    viaje: Viaje,
    ahora_utc_val: datetime,
) -> tuple[int, str, Decimal, Decimal]:
    if tiquete.estado != "emitido":
        raise ErrorNegocio(
            codigo="TIQUETE_NO_CANCELABLE",
            detail=f"El tiquete en estado '{tiquete.estado}' no puede cancelarse.",
            status=409,
        )

    if viaje.estado != "programado":
        raise ErrorNegocio(
            codigo="TIQUETE_NO_CANCELABLE",
            detail="Solo se pueden cancelar tiquetes de viajes programados.",
            status=409,
        )

    salida_utc = asegurar_utc(viaje.salida_programada)
    if ahora_utc_val >= salida_utc:
        raise ErrorNegocio(
            codigo="TIQUETE_NO_CANCELABLE",
            detail="No se puede cancelar un tiquete después o en la hora de salida.",
            status=409,
        )

    minutos_antelacion = max(0, int((salida_utc - ahora_utc_val).total_seconds() // 60))

    reprogs = db.execute(
        select(
            ReprogramacionViaje.creado_en,
            ReprogramacionViaje.salida_anterior,
            ReprogramacionViaje.salida_nueva,
        ).where(ReprogramacionViaje.viaje_id == viaje.id)
    ).all()
    umbral_min = _leer_parametro_entero(db, "reprogramacion_umbral_min", 30)

    if es_elegible_reprogramacion(
        [(r.creado_en, r.salida_anterior, r.salida_nueva) for r in reprogs],
        tiquete_creado_en=tiquete.creado_en,
        umbral_min=umbral_min,
    ):
        regla = "reprogramacion"
        porcentaje = Decimal(100)
    else:
        regla = "estandar"
        porcentaje = calcular_porcentaje_reembolso(db, minutos_antelacion)

    valor = calcular_valor_reembolso(tiquete.precio, porcentaje)
    return minutos_antelacion, regla, porcentaje, valor


def preview_cancelacion(
    db: Session,
    tiquete_id: int,
    *,
    usuario_id: int,
    ahora: datetime | None = None,
) -> CancelacionPreviewOut:
    """Calcula regla, porcentaje y valor de reembolso sin persistir cambios (RN-CAN-08)."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()

    fila = db.execute(
        select(Tiquete, Compra, Viaje)
        .join(Compra, Compra.id == Tiquete.compra_id)
        .join(Viaje, Viaje.id == Tiquete.viaje_id)
        .where(Tiquete.id == tiquete_id)
    ).first()

    if fila is None:
        raise ErrorNegocio(
            codigo="TIQUETE_NO_ENCONTRADO",
            detail="Tiquete no encontrado.",
            status=404,
        )
    tiq, compra, viaje = fila
    if int(compra.usuario_id) != int(usuario_id):
        raise ErrorNegocio(
            codigo="TIQUETE_NO_ENCONTRADO",
            detail="Tiquete no encontrado.",
            status=404,
        )

    minutos, regla, porcentaje, valor = _evaluar_elegibilidad_y_monto(
        db,
        tiquete=tiq,
        viaje=viaje,
        ahora_utc_val=instante_actual,
    )
    return CancelacionPreviewOut(
        tiquete_id=int(tiq.id),
        precio_pagado=int(tiq.precio),
        minutos_antelacion=minutos,
        regla_aplicada=regla,
        porcentaje_reembolso=float(porcentaje),
        valor_reembolso=int(valor),
        advertencia_sin_reembolso=valor == 0,
    )


def cancelar_tiquete(
    db: Session | None,
    tiquete_id: int,
    *,
    usuario_id: int,
    ahora: datetime | None = None,
    session_factory: Callable[[], Session] | None = None,
) -> CancelacionOut:
    """Cancela un tiquete voluntariamente siguiendo el orden global de bloqueos (E5)."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()

    def _unidad(ses: Session) -> CancelacionOut:
        ref = ses.execute(
            select(Tiquete.viaje_id, Tiquete.silla_viaje_id, Tiquete.compra_id).where(
                Tiquete.id == tiquete_id
            )
        ).first()
        if ref is None:
            raise ErrorNegocio(
                codigo="TIQUETE_NO_ENCONTRADO",
                detail="Tiquete no encontrado.",
                status=404,
            )

        viaje = ses.scalar(
            select(Viaje)
            .where(Viaje.id == int(ref.viaje_id))
            .with_for_update(read=True)
        )
        silla_viaje = ses.scalar(
            select(SillaViaje)
            .where(SillaViaje.id == int(ref.silla_viaje_id))
            .with_for_update()
        )
        compra = ses.scalar(
            select(Compra)
            .where(Compra.id == int(ref.compra_id))
            .with_for_update()
        )
        pago = ses.scalar(
            select(Pago)
            .where(
                Pago.compra_id == int(ref.compra_id),
                Pago.estado == "aprobado",
            )
            .with_for_update()
        )
        tiquete = ses.scalar(
            select(Tiquete)
            .where(Tiquete.id == tiquete_id)
            .with_for_update()
        )
        assert (
            viaje is not None
            and silla_viaje is not None
            and compra is not None
            and tiquete is not None
        )

        if int(compra.usuario_id) != int(usuario_id):
            raise ErrorNegocio(
                codigo="TIQUETE_NO_ENCONTRADO",
                detail="Tiquete no encontrado.",
                status=404,
            )

        minutos, regla, porcentaje, valor = _evaluar_elegibilidad_y_monto(
            ses,
            tiquete=tiquete,
            viaje=viaje,
            ahora_utc_val=instante_actual,
        )

        tiquete.estado = "cancelado"
        silla_viaje.estado = "disponible"

        cancelacion = Cancelacion(
            tiquete_id=tiquete.id,
            origen="usuario",
            regla_aplicada=regla,
            solicitada_por_id=usuario_id,
            minutos_antelacion=minutos,
            porcentaje_reembolso=porcentaje,
            valor_reembolso=valor,
            creado_en=instante_actual,
        )
        ses.add(cancelacion)
        ses.flush()

        vigentes_compra = int(
            ses.scalar(
                select(func.count(Tiquete.id)).where(
                    Tiquete.compra_id == compra.id,
                    Tiquete.estado.in_(("emitido", "abordado", "no_presentado")),
                )
            )
            or 0
        )
        compra_estado_prev = compra.estado
        compra.estado = "cancelada" if vigentes_compra == 0 else "parcialmente_cancelada"

        reembolso_id: int | None = None
        if valor > 0:
            if pago is None:
                raise ErrorNegocio(
                    codigo="ERROR_INTERNO_BD",
                    detail="No existe pago aprobado para generar el reembolso.",
                    status=500,
                )
            reembolso = Reembolso(
                pago_id=pago.id,
                cancelacion_id=cancelacion.id,
                motivo="cancelacion_usuario",
                valor=valor,
                estado="pendiente",
                creado_en=instante_actual,
            )
            ses.add(reembolso)
            ses.flush()
            reembolso_id = int(reembolso.id)

        registrar_auditoria(
            ses,
            actor_tipo="usuario",
            usuario_id=usuario_id,
            entidad="cancelacion",
            entidad_id=int(cancelacion.id),
            accion="cancelar_tiquete",
            valores_anteriores={"tiquete_estado": "emitido", "compra_estado": compra_estado_prev},
            valores_nuevos={
                "tiquete_estado": "cancelado",
                "compra_estado": compra.estado,
                "regla_aplicada": regla,
                "valor_reembolso": int(valor),
                "reembolso_id": reembolso_id,
            },
            creado_en=instante_actual,
            flush=False,
        )

        usuario = ses.get(Usuario, usuario_id)
        if usuario is not None:
            encolar_notificacion(
                ses,
                tipo="cancelacion",
                destinatario=usuario.correo,
                usuario_id=int(usuario.id),
                carga={
                    "nombre": usuario.nombre,
                    "codigo_tiquete": tiquete.codigo,
                    "valor_reembolso": int(valor),
                    "regla_aplicada": regla,
                },
            )

        return CancelacionOut(
            cancelacion_id=int(cancelacion.id),
            tiquete_id=int(tiquete.id),
            tiquete_estado=tiquete.estado,
            compra_estado=compra.estado,
            regla_aplicada=regla,
            minutos_antelacion=minutos,
            porcentaje_reembolso=float(porcentaje),
            valor_reembolso=int(valor),
            reembolso_id=reembolso_id,
        )

    return ejecutar_en_contexto(db, session_factory, _unidad)
