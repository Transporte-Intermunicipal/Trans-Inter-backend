import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.transacciones import ejecutar_transaccion
from app.gateways import PasarelaPagos, obtener_pasarela
from app.models import Compra, Pago, Reembolso
from app.services.auditoria_service import registrar_auditoria
from app.services.parametros import obtener_parametro
from app.services.reembolso_service import aprobar_reembolso_y_cerrar_e10
from app.utils.fechas import ahora_utc

logger = logging.getLogger(__name__)

LOTE_REINTENTO_REEMBOLSOS = 50


@dataclass(frozen=True, slots=True)
class _ReembolsoReclamado:
    reembolso_id: int
    pago_id: int
    referencia_pago: str
    valor: Decimal
    motivo: str


def _leer_max_reintentos(db: Session) -> int:
    try:
        return obtener_parametro(db, "reembolso_reintentos_max", int)
    except ValueError:
        return 3


def _reclamar_lote(
    session_factory: Callable[[], Session],
    *,
    instante_actual: datetime,
    limite: int,
) -> tuple[list[_ReembolsoReclamado], int]:
    """Selecciona con SKIP LOCKED y pasa a solicitado antes de llamar a la pasarela."""

    def _unidad(ses: Session) -> tuple[list[_ReembolsoReclamado], int]:
        max_reintentos = _leer_max_reintentos(ses)
        candidatos = list(
            ses.scalars(
                select(Reembolso)
                .where(Reembolso.estado.in_(("pendiente", "fallido")))
                .order_by(Reembolso.creado_en.asc(), Reembolso.id.asc())
                .limit(limite)
                .with_for_update(skip_locked=True)
            ).all()
        )
        reclamados: list[_ReembolsoReclamado] = []
        for r in candidatos:
            pago = ses.get(Pago, r.pago_id)
            if pago is None:
                continue
            r.estado = "solicitado"
            if r.fecha_solicitud is None:
                r.fecha_solicitud = instante_actual
            r.intentos = int(r.intentos) + 1
            reclamados.append(
                _ReembolsoReclamado(
                    reembolso_id=int(r.id),
                    pago_id=int(pago.id),
                    referencia_pago=pago.referencia_externa,
                    valor=Decimal(r.valor),
                    motivo=r.motivo,
                )
            )
        return reclamados, max_reintentos

    return ejecutar_transaccion(session_factory, _unidad)


def _aplicar_resultado_reembolso(
    session_factory: Callable[[], Session],
    *,
    reembolso_id: int,
    aprobado: bool,
    referencia_externa: str | None,
    max_reintentos: int,
    instante_actual: datetime,
) -> str:
    def _unidad(ses: Session) -> str:
        ref = ses.get(Reembolso, reembolso_id)
        if ref is None or ref.estado != "solicitado":
            return "omitido"

        pago = ses.scalar(
            select(Pago).where(Pago.id == ref.pago_id).with_for_update()
        )
        reembolso = ses.scalar(
            select(Reembolso).where(Reembolso.id == reembolso_id).with_for_update()
        )
        if pago is None or reembolso is None or reembolso.estado != "solicitado":
            return "omitido"

        if aprobado:
            compra = ses.get(Compra, pago.compra_id)
            aprobar_reembolso_y_cerrar_e10(
                ses,
                reembolso,
                pago=pago,
                compra=compra,
                referencia_externa=referencia_externa,
                ahora=instante_actual,
                actor_tipo="sistema",
                usuario_id=None,
                accion_auditoria="aprobar_reembolso_worker",
                valores_anteriores={"estado": "solicitado"},
            )
            return "aprobado"

        if int(reembolso.intentos) >= max_reintentos:
            # trg_reembolso_transicion exige solicitado -> fallido -> en_revision
            reembolso.estado = "fallido"
            ses.flush()
            reembolso.estado = "en_revision"
            registrar_auditoria(
                ses,
                actor_tipo="sistema",
                usuario_id=None,
                entidad="reembolso",
                entidad_id=int(reembolso.id),
                accion="escalar_reembolso_revision",
                valores_anteriores={"estado": "solicitado", "intentos": int(reembolso.intentos)},
                valores_nuevos={"estado": "en_revision"},
                creado_en=instante_actual,
                flush=False,
            )
            return "en_revision"

        reembolso.estado = "fallido"
        return "fallido"

    return ejecutar_transaccion(session_factory, _unidad)


def ejecutar_reintentar_reembolsos(
    session_factory: Callable[[], Session],
    *,
    pasarela: PasarelaPagos | None = None,
    ahora: datetime | None = None,
    limite: int = LOTE_REINTENTO_REEMBOLSOS,
) -> dict[str, int]:
    """Solicita y reintenta reembolsos pendientes/fallidos respetando PAR-11."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    gateway = pasarela if pasarela is not None else obtener_pasarela()

    reclamados, max_reintentos = _reclamar_lote(
        session_factory,
        instante_actual=instante_actual,
        limite=limite,
    )

    aprobados = 0
    fallidos = 0
    en_revision = 0
    omitidos = 0

    for item in reclamados:
        aprobado = False
        referencia_rem: str | None = None
        try:
            resultado = gateway.solicitar_reembolso(
                referencia_pago=item.referencia_pago,
                valor=item.valor,
                motivo=item.motivo,
            )
            referencia_rem = resultado.referencia_externa
            aprobado = resultado.estado == "aprobado"
        except Exception:
            logger.warning(
                "Error solicitando reembolso %s en pasarela.",
                item.reembolso_id,
                exc_info=True,
            )
            aprobado = False

        estado_final = _aplicar_resultado_reembolso(
            session_factory,
            reembolso_id=item.reembolso_id,
            aprobado=aprobado,
            referencia_externa=referencia_rem,
            max_reintentos=max_reintentos,
            instante_actual=instante_actual,
        )
        if estado_final == "aprobado":
            aprobados += 1
        elif estado_final == "en_revision":
            en_revision += 1
        elif estado_final == "fallido":
            fallidos += 1
        else:
            omitidos += 1

    return {
        "procesados": len(reclamados),
        "aprobados": aprobados,
        "fallidos": fallidos,
        "en_revision": en_revision,
        "omitidos": omitidos,
    }
