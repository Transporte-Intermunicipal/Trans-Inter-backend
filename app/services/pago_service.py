import logging
import secrets
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ErrorNegocio, obtener_nombre_restriccion, traducir_error_db
from app.db.transacciones import ejecutar_en_contexto
from app.gateways import PasarelaPagos, PasarelaSimulador, obtener_pasarela
from app.models import (
    Compra,
    DetalleReserva,
    Pago,
    Reembolso,
    Reserva,
    Ruta,
    SillaViaje,
    Terminal,
    Tiquete,
    Usuario,
    Viaje,
)
from app.schemas.pagos import (
    PagoOut,
    ResumenPagosCompraOut,
    WebhookPasarelaIn,
    WebhookResultadoOut,
)
from app.services.auditoria_service import registrar_auditoria
from app.services.notificacion_service import encolar_notificacion
from app.services.pago_validaciones import (
    calcular_expiracion_pago,
    generar_codigo_tiquete,
    monto_es_consistente,
    sanitizar_respuesta_pasarela,
)
from app.services.parametros import obtener_parametro
from app.utils.fechas import ahora_utc

logger = logging.getLogger(__name__)


class _ReintentarPorAprobadoConcurrente(Exception):
    """Señal interna para reintentar C-09 cuando uq_pago_compra_aprobado dispara 23505."""


def _leer_parametro_entero(db: Session, clave: str, default: int) -> int:
    try:
        return obtener_parametro(db, clave, int)
    except ValueError:
        return default


def serializar_monto(valor: Decimal | None) -> int | float | None:
    """Serializa Numeric(12,2) como entero si no tiene centavos o float en caso contrario."""
    if valor is None:
        return None
    dec = Decimal(valor)
    entero = int(dec)
    return entero if dec == entero else float(dec)


def construir_pago_out(pago: Pago) -> PagoOut:
    """Construye PagoOut omitiendo cualquier payload sensible interno."""
    url_pago: str | None = None
    if isinstance(pago.respuesta_pasarela, dict):
        raw_url = pago.respuesta_pasarela.get("url_pago")
        if isinstance(raw_url, str) and raw_url:
            url_pago = raw_url

    return PagoOut(
        id=int(pago.id),
        compra_id=int(pago.compra_id),
        referencia_externa=pago.referencia_externa,
        metodo=pago.metodo,
        valor=int(pago.valor),
        monto_pasarela=serializar_monto(pago.monto_pasarela),
        estado=pago.estado,
        numero_intento=int(pago.numero_intento),
        fecha_expiracion=pago.fecha_expiracion,
        fecha_pago=pago.fecha_pago,
        url_pago=url_pago,
    )


def aplicar_aprobacion_e2(
    ses: Session,
    *,
    compra: Compra,
    reserva: Reserva,
    pago: Pago,
    detalles: list[DetalleReserva],
    sillas_map: dict[int, SillaViaje],
    monto_decimal: Decimal,
    instante_actual: datetime,
    respuesta_limpia: dict[str, Any] | None = None,
    actor_id: int | None = None,
) -> int:
    """Aplica E2: aprueba pago, confirma reserva, ocupa sillas, emite tiquetes y notifica."""
    estado_pago_prev = pago.estado
    estado_compra_prev = compra.estado
    pago.estado = "aprobado"
    pago.monto_pasarela = monto_decimal
    if pago.fecha_pago is None:
        pago.fecha_pago = instante_actual
    if respuesta_limpia is not None:
        pago.respuesta_pasarela = respuesta_limpia

    try:
        ses.flush()
    except IntegrityError as exc:
        if obtener_nombre_restriccion(exc) == "uq_pago_compra_aprobado":
            raise _ReintentarPorAprobadoConcurrente from exc
        raise

    reserva.estado = "confirmada"
    reserva.motivo_cierre = None
    reserva.cerrada_en = instante_actual

    codigos_emitidos: list[str] = []
    tiquetes_creados: list[Tiquete] = []
    for detalle in detalles:
        detalle.activo = False
        silla = sillas_map.get(int(detalle.silla_viaje_id))
        if silla is not None and silla.estado != "ocupada":
            silla.estado = "ocupada"
        codigo = generar_codigo_tiquete()
        tiquete = Tiquete(
            compra_id=compra.id,
            viaje_id=compra.viaje_id,
            silla_viaje_id=detalle.silla_viaje_id,
            codigo=codigo,
            pasajero_nombre=detalle.pasajero_nombre,
            pasajero_tipo_documento=detalle.pasajero_tipo_documento,
            pasajero_numero_documento=detalle.pasajero_numero_documento,
            precio=detalle.precio,
            estado="emitido",
        )
        ses.add(tiquete)
        tiquetes_creados.append(tiquete)
        codigos_emitidos.append(codigo)

    compra.estado = "pagada"
    compra.pagada_en = instante_actual
    ses.flush()

    actor_tipo = "usuario" if actor_id is not None else "pasarela"
    registrar_auditoria(
        ses,
        actor_tipo=actor_tipo,
        usuario_id=actor_id,
        entidad="pago",
        entidad_id=int(pago.id),
        accion="aprobar_pago",
        valores_anteriores={"estado": estado_pago_prev},
        valores_nuevos={"estado": "aprobado", "monto_pasarela": str(monto_decimal)},
        creado_en=instante_actual,
        flush=False,
    )
    registrar_auditoria(
        ses,
        actor_tipo=actor_tipo,
        usuario_id=actor_id,
        entidad="compra",
        entidad_id=int(compra.id),
        accion="pagar_compra",
        valores_anteriores={"estado": estado_compra_prev},
        valores_nuevos={"estado": "pagada"},
        creado_en=instante_actual,
        flush=False,
    )
    for tiquete in tiquetes_creados:
        registrar_auditoria(
            ses,
            actor_tipo=actor_tipo,
            usuario_id=actor_id,
            entidad="tiquete",
            entidad_id=int(tiquete.id),
            accion="emitir_tiquete",
            valores_nuevos={"estado": "emitido", "viaje_id": int(compra.viaje_id)},
            creado_en=instante_actual,
            flush=False,
        )

    usuario_comp = ses.get(Usuario, compra.usuario_id)
    if usuario_comp is not None:
        viaje_comp = ses.get(Viaje, compra.viaje_id)
        ruta_texto = f"Viaje #{compra.viaje_id}"
        if viaje_comp is not None:
            ruta_comp = ses.get(Ruta, viaje_comp.ruta_id)
            if ruta_comp is not None:
                origen = ses.get(Terminal, ruta_comp.terminal_origen_id)
                destino = ses.get(Terminal, ruta_comp.terminal_destino_id)
                if origen is not None and destino is not None:
                    ruta_texto = f"{origen.ciudad} - {destino.ciudad}"
        encolar_notificacion(
            ses,
            tipo="compra_confirmada",
            destinatario=usuario_comp.correo,
            usuario_id=int(usuario_comp.id),
            carga={
                "nombre": usuario_comp.nombre,
                "compra_id": int(compra.id),
                "total": int(compra.total),
                "ruta": ruta_texto,
                "codigos_tiquete": codigos_emitidos,
            },
        )

    ses.flush()
    return len(codigos_emitidos)


def aplicar_reembolso_pago_tardio_e8(
    ses: Session,
    *,
    pago: Pago,
    monto_decimal: Decimal,
    instante_actual: datetime,
    respuesta_limpia: dict[str, Any] | None = None,
    actor_id: int | None = None,
) -> int:
    """Aplica E8: aprueba pago tardío y genera reembolso pendiente sin tocar la compra."""
    estado_pago_prev = pago.estado
    pago.estado = "aprobado"
    pago.monto_pasarela = monto_decimal
    if pago.fecha_pago is None:
        pago.fecha_pago = instante_actual
    if respuesta_limpia is not None:
        pago.respuesta_pasarela = respuesta_limpia

    try:
        ses.flush()
    except IntegrityError as exc:
        if obtener_nombre_restriccion(exc) == "uq_pago_compra_aprobado":
            raise _ReintentarPorAprobadoConcurrente from exc
        raise

    reembolso = Reembolso(
        pago_id=pago.id,
        cancelacion_id=None,
        motivo="pago_tardio",
        valor=monto_decimal,
        estado="pendiente",
        intentos=0,
    )
    ses.add(reembolso)
    ses.flush()

    actor_tipo = "usuario" if actor_id is not None else "pasarela"
    registrar_auditoria(
        ses,
        actor_tipo=actor_tipo,
        usuario_id=actor_id,
        entidad="pago",
        entidad_id=int(pago.id),
        accion="aprobar_pago_tardio",
        valores_anteriores={"estado": estado_pago_prev},
        valores_nuevos={"estado": "aprobado", "monto_pasarela": str(monto_decimal)},
        creado_en=instante_actual,
        flush=False,
    )
    registrar_auditoria(
        ses,
        actor_tipo=actor_tipo,
        usuario_id=actor_id,
        entidad="reembolso",
        entidad_id=int(reembolso.id),
        accion="crear_reembolso",
        valores_nuevos={"estado": "pendiente", "motivo": "pago_tardio"},
        creado_en=instante_actual,
    )
    return int(reembolso.id)


def aplicar_duplicado_e10(
    ses: Session,
    *,
    pago: Pago,
    monto_decimal: Decimal,
    instante_actual: datetime,
    respuesta_limpia: dict[str, Any] | None = None,
) -> int:
    """Aplica E10: pasa segundo pago a en_revision y crea reembolso pago_duplicado."""
    estado_pago_prev = pago.estado
    pago.estado = "en_revision"
    pago.monto_pasarela = monto_decimal
    if pago.fecha_pago is None:
        pago.fecha_pago = instante_actual
    if respuesta_limpia is not None:
        pago.respuesta_pasarela = respuesta_limpia
    ses.flush()

    reembolso = Reembolso(
        pago_id=pago.id,
        cancelacion_id=None,
        motivo="pago_duplicado",
        valor=monto_decimal,
        estado="pendiente",
        intentos=0,
    )
    ses.add(reembolso)
    ses.flush()

    registrar_auditoria(
        ses,
        actor_tipo="pasarela",
        entidad="pago",
        entidad_id=int(pago.id),
        accion="marcar_pago_duplicado",
        valores_anteriores={"estado": estado_pago_prev},
        valores_nuevos={"estado": "en_revision"},
        creado_en=instante_actual,
        flush=False,
    )
    registrar_auditoria(
        ses,
        actor_tipo="pasarela",
        entidad="reembolso",
        entidad_id=int(reembolso.id),
        accion="crear_reembolso",
        valores_nuevos={"estado": "pendiente", "motivo": "pago_duplicado"},
        creado_en=instante_actual,
    )
    return int(reembolso.id)


def iniciar_pago(
    db: Session | None,
    *,
    compra_id: int,
    usuario_id: int,
    metodo: str,
    pasarela: PasarelaPagos | None = None,
    session_factory: Callable[[], Session] | None = None,
    ahora: datetime | None = None,
) -> PagoOut:
    """Inicia un intento de pago siguiendo orden global compra -> reserva -> pago."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    gateway = pasarela if pasarela is not None else obtener_pasarela()

    def _unidad(ses: Session) -> PagoOut:
        compra = ses.scalar(
            select(Compra).where(Compra.id == compra_id).with_for_update()
        )
        if compra is None or compra.usuario_id != usuario_id:
            raise ErrorNegocio(
                codigo="COMPRA_NO_ENCONTRADA",
                detail="Compra no encontrada.",
                status=404,
            )

        reserva = ses.scalar(
            select(Reserva).where(Reserva.compra_id == compra.id).with_for_update()
        )
        pagos = list(
            ses.scalars(
                select(Pago)
                .where(Pago.compra_id == compra.id)
                .order_by(Pago.id.asc())
                .with_for_update()
            ).all()
        )

        if any(p.estado == "aprobado" for p in pagos):
            raise ErrorNegocio(
                codigo="COMPRA_YA_PAGADA",
                detail="La compra ya cuenta con un pago aprobado.",
                status=409,
            )
        if any(p.estado == "pendiente" for p in pagos):
            raise ErrorNegocio(
                codigo="PAGO_EN_VERIFICACION",
                detail="Ya existe un pago pendiente para esta compra.",
                status=409,
            )
        if (
            reserva is None
            or reserva.estado != "activa"
            or instante_actual >= reserva.fecha_expiracion
        ):
            raise ErrorNegocio(
                codigo="RESERVA_NO_VIGENTE",
                detail="La reserva no está activa o ya venció.",
                status=409,
            )

        max_intentos = _leer_parametro_entero(ses, "pago_intentos_max", 3)
        if len(pagos) >= max_intentos:
            raise ErrorNegocio(
                codigo="INTENTOS_PAGO_AGOTADOS",
                detail="Se alcanzó el máximo de intentos de pago para esta reserva.",
                status=409,
            )

        gracia_min = _leer_parametro_entero(ses, "pago_gracia_min", 10)
        espera_max_min = _leer_parametro_entero(ses, "pasarela_espera_max_min", 10)
        numero_intento = len(pagos) + 1
        valor_entero = int(compra.total)

        resultado_gw = gateway.iniciar_pago(
            compra_id=int(compra.id),
            valor=valor_entero,
            metodo=metodo,
        )
        payload_limpio = sanitizar_respuesta_pasarela(
            dict(resultado_gw.respuesta_pasarela or {})
        )
        if isinstance(payload_limpio, dict):
            payload_limpio.setdefault("url_pago", resultado_gw.url_pago)
        else:
            payload_limpio = {"url_pago": resultado_gw.url_pago}

        fecha_expiracion = calcular_expiracion_pago(
            instante_actual,
            reserva.fecha_expiracion,
            gracia_min=gracia_min,
            espera_max_min=espera_max_min,
        )

        pago = Pago(
            compra_id=compra.id,
            referencia_externa=resultado_gw.referencia_externa,
            metodo=metodo,
            valor=Decimal(valor_entero),
            monto_pasarela=None,
            estado="pendiente",
            numero_intento=numero_intento,
            fecha_expiracion=fecha_expiracion,
            fecha_pago=None,
            respuesta_pasarela=payload_limpio,
            creado_en=instante_actual,
            actualizado_en=instante_actual,
        )
        ses.add(pago)
        try:
            ses.flush()
        except IntegrityError as exc:
            restriccion = obtener_nombre_restriccion(exc)
            if restriccion == "uq_pago_compra_pendiente":
                raise ErrorNegocio(
                    codigo="PAGO_EN_VERIFICACION",
                    detail="Ya existe un pago pendiente para esta compra.",
                    status=409,
                ) from exc
            if restriccion == "uq_pago_compra_aprobado":
                raise ErrorNegocio(
                    codigo="COMPRA_YA_PAGADA",
                    detail="La compra ya cuenta con un pago aprobado.",
                    status=409,
                ) from exc
            raise traducir_error_db(exc) from exc

        return construir_pago_out(pago)

    try:
        return ejecutar_en_contexto(db, session_factory, _unidad)
    except ErrorNegocio as exc:
        if exc.codigo == "PAGO_EN_CURSO":
            raise ErrorNegocio(
                codigo="PAGO_EN_VERIFICACION",
                detail="Ya existe un pago pendiente para esta compra.",
                status=409,
            ) from exc
        raise


def listar_pagos_compra(
    db: Session,
    compra_id: int,
    usuario_actual: Usuario,
    *,
    ahora: datetime | None = None,
) -> ResumenPagosCompraOut:
    """Lista intentos de pago de una compra con indicadores de reintento."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    compra = db.get(Compra, compra_id)
    if compra is None or (
        compra.usuario_id != usuario_actual.id
        and usuario_actual.rol != "administrador"
    ):
        raise ErrorNegocio(
            codigo="COMPRA_NO_ENCONTRADA",
            detail="Compra no encontrada.",
            status=404,
        )

    reserva = db.scalar(select(Reserva).where(Reserva.compra_id == compra.id))
    pagos = list(
        db.scalars(
            select(Pago)
            .where(Pago.compra_id == compra.id)
            .order_by(Pago.numero_intento.asc(), Pago.id.asc())
        ).all()
    )
    max_intentos = _leer_parametro_entero(db, "pago_intentos_max", 3)
    intentos_usados = len(pagos)
    intentos_restantes = max(0, max_intentos - intentos_usados)
    pago_en_verificacion = any(p.estado == "pendiente" for p in pagos)
    tiene_aprobado = any(p.estado == "aprobado" for p in pagos)
    reserva_vigente = (
        reserva is not None
        and reserva.estado == "activa"
        and instante_actual < reserva.fecha_expiracion
    )
    puede_reintentar = (
        reserva_vigente
        and not pago_en_verificacion
        and not tiene_aprobado
        and intentos_restantes > 0
    )
    return ResumenPagosCompraOut(
        compra_id=int(compra.id),
        puede_reintentar=puede_reintentar,
        intentos_usados=intentos_usados,
        intentos_restantes=intentos_restantes,
        pago_en_verificacion=pago_en_verificacion,
        pagos=[construir_pago_out(p) for p in pagos],
    )


def _cargar_pago_autorizado(
    db: Session,
    *,
    usuario_actual: Usuario,
    pago_id: int | None = None,
    referencia_externa: str | None = None,
) -> tuple[Pago, Compra]:
    filtro = (
        Pago.id == pago_id
        if pago_id is not None
        else Pago.referencia_externa == str(referencia_externa or "").strip()
    )
    fila = db.execute(
        select(Pago, Compra)
        .join(Compra, Compra.id == Pago.compra_id)
        .where(filtro)
    ).first()
    if fila is None:
        raise ErrorNegocio(
            codigo="PAGO_NO_ENCONTRADO",
            detail="Pago no encontrado.",
            status=404,
        )
    pago, compra = fila
    if (
        compra.usuario_id != usuario_actual.id
        and usuario_actual.rol != "administrador"
    ):
        raise ErrorNegocio(
            codigo="PAGO_NO_ENCONTRADO",
            detail="Pago no encontrado.",
            status=404,
        )
    return pago, compra


def obtener_pago(
    db: Session,
    pago_id: int,
    usuario_actual: Usuario,
) -> PagoOut:
    """Obtiene el detalle no sensible de un pago para dueño o administrador."""
    pago, _ = _cargar_pago_autorizado(
        db,
        usuario_actual=usuario_actual,
        pago_id=pago_id,
    )
    return construir_pago_out(pago)


def obtener_pago_por_referencia(
    db: Session,
    referencia_externa: str,
    usuario_actual: Usuario,
) -> PagoOut:
    """Obtiene el detalle no sensible de un pago por referencia externa."""
    pago, _ = _cargar_pago_autorizado(
        db,
        usuario_actual=usuario_actual,
        referencia_externa=referencia_externa,
    )
    return construir_pago_out(pago)


def verificar_estado_pago(
    db: Session,
    *,
    pago_id: int,
    usuario_actual: Usuario,
    pasarela: PasarelaPagos | None = None,
    ahora: datetime | None = None,
) -> WebhookResultadoOut:
    """Consulta activamente la pasarela y aplica confirmación si ya cambió de estado."""
    fila = db.execute(
        select(Pago, Compra)
        .join(Compra, Compra.id == Pago.compra_id)
        .where(Pago.id == pago_id)
    ).first()
    if fila is None:
        raise ErrorNegocio(
            codigo="PAGO_NO_ENCONTRADO",
            detail="Pago no encontrado.",
            status=404,
        )
    pago, compra = fila
    if (
        compra.usuario_id != usuario_actual.id
        and usuario_actual.rol != "administrador"
    ):
        raise ErrorNegocio(
            codigo="PAGO_NO_ENCONTRADO",
            detail="Pago no encontrado.",
            status=404,
        )

    if pago.estado != "pendiente":
        reembolso_id = db.scalar(
            select(Reembolso.id)
            .where(Reembolso.pago_id == pago.id)
            .order_by(Reembolso.id.asc())
        )
        tiquetes_emitidos = (
            int(
                db.scalar(
                    select(func.count(Tiquete.id)).where(
                        Tiquete.compra_id == compra.id
                    )
                )
                or 0
            )
            if pago.estado == "aprobado"
            else 0
        )
        return WebhookResultadoOut(
            procesado=True,
            idempotente=True,
            accion="IDEMPOTENTE",
            pago_estado=pago.estado,
            tiquetes_emitidos=tiquetes_emitidos,
            reembolso_id=int(reembolso_id) if reembolso_id is not None else None,
        )

    referencia_externa = pago.referencia_externa
    valor_pago = Decimal(int(pago.valor))
    gateway = pasarela if pasarela is not None else obtener_pasarela()
    consulta = gateway.consultar_pago(referencia_externa)

    if consulta.estado in ("aprobado", "rechazado"):
        return procesar_confirmacion_pasarela(
            db,
            referencia_externa=referencia_externa,
            estado_reportado=consulta.estado,
            monto_pasarela=consulta.monto_pasarela or valor_pago,
            payload_crudo=consulta.respuesta_pasarela,
            ahora=ahora,
        )

    return WebhookResultadoOut(
        procesado=False,
        idempotente=True,
        accion="PENDIENTE_PASARELA",
        pago_estado=pago.estado,
        tiquetes_emitidos=0,
        reembolso_id=None,
    )


def simular_resultado_pasarela(
    db: Session,
    *,
    referencia_externa: str,
    accion: str,
    usuario_actual: Usuario,
    ahora: datetime | None = None,
) -> WebhookResultadoOut:
    """Dispara el flujo de webhook firmado del simulador desde el checkout web."""
    settings = get_settings()
    if settings.pasarela_provider.strip().lower() != "simulador":
        raise ErrorNegocio(
            codigo="PASARELA_NO_SIMULADOR",
            detail="La simulación manual solo está habilitada cuando PASARELA_PROVIDER=simulador.",
            status=409,
        )

    pago, _ = _cargar_pago_autorizado(
        db,
        usuario_actual=usuario_actual,
        referencia_externa=referencia_externa,
    )
    valor_pago = Decimal(int(pago.valor))
    if accion == "aprobar":
        estado_reportado = "aprobado"
        monto_pasarela = valor_pago
    elif accion == "rechazar":
        estado_reportado = "rechazado"
        monto_pasarela = valor_pago
    elif accion == "monto_inconsistente":
        estado_reportado = "aprobado"
        monto_pasarela = (
            valor_pago - Decimal(1000)
            if valor_pago > Decimal(1000)
            else valor_pago + Decimal(100)
        )
    else:
        raise ValueError(f"Acción de simulación no admitida: {accion!r}")

    payload = WebhookPasarelaIn(
        referencia_externa=pago.referencia_externa,
        estado=estado_reportado,
        monto_pasarela=monto_pasarela,
        codigo_autorizacion=(
            f"SIM-{accion.upper()}" if estado_reportado == "aprobado" else None
        ),
        evento_id=f"sim-ui-{secrets.token_hex(6)}",
    )
    raw_bytes = payload.model_dump_json().encode("utf-8")
    simulador = PasarelaSimulador(
        webhook_secret=settings.pasarela_webhook_secret,
        base_url=settings.simulador_url_pago_base,
        reembolso_fallar=settings.simulador_reembolso_fallar,
    )
    firma = simulador.firmar_webhook(raw_bytes)
    if not simulador.verificar_firma_webhook(raw_bytes, firma):
        raise ErrorNegocio(
            codigo="FIRMA_INVALIDA",
            detail="Firma HMAC de webhook inválida.",
            status=401,
        )

    return procesar_confirmacion_pasarela(
        db,
        referencia_externa=payload.referencia_externa,
        estado_reportado=payload.estado,
        monto_pasarela=payload.monto_pasarela,
        payload_crudo=payload,
        ahora=ahora,
    )


def _combinar_respuesta(
    existente: dict[str, Any] | list[Any] | None,
    entrante: dict[str, Any],
) -> dict[str, Any]:
    base = dict(existente) if isinstance(existente, dict) else {}
    limpio = sanitizar_respuesta_pasarela(entrante)
    if isinstance(limpio, dict):
        base.update(limpio)
    return sanitizar_respuesta_pasarela(base)


def procesar_confirmacion_pasarela(
    db: Session | None,
    *,
    referencia_externa: str,
    estado_reportado: str,
    monto_pasarela: Decimal | float | str | None,
    payload_crudo: dict[str, Any] | WebhookPasarelaIn | None = None,
    session_factory: Callable[[], Session] | None = None,
    ahora: datetime | None = None,
) -> WebhookResultadoOut:
    """Ejecuta idempotentemente E2, E3, E8, E10 o RN-PAG-10 en orden global."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    payload_dict: dict[str, Any]
    if isinstance(payload_crudo, WebhookPasarelaIn):
        payload_dict = payload_crudo.model_dump(mode="json")
    elif isinstance(payload_crudo, dict):
        payload_dict = dict(payload_crudo)
    else:
        payload_dict = {
            "referencia_externa": referencia_externa,
            "estado": estado_reportado,
            "monto_pasarela": str(monto_pasarela) if monto_pasarela is not None else None,
        }

    # Fase previa sin bloqueo para determinar viaje y sillas a bloquear en orden global
    ses_lookup = session_factory() if session_factory is not None else db
    assert ses_lookup is not None
    try:
        pago_ref = ses_lookup.scalar(
            select(Pago).where(Pago.referencia_externa == referencia_externa)
        )
        if pago_ref is None:
            raise ErrorNegocio(
                codigo="PAGO_NO_ENCONTRADO",
                detail="Referencia de pago no encontrada.",
                status=404,
            )
        compra_ref = ses_lookup.get(Compra, pago_ref.compra_id)
        assert compra_ref is not None
        reserva_ref = ses_lookup.scalar(
            select(Reserva).where(Reserva.compra_id == compra_ref.id)
        )
        silla_ids = (
            sorted(
                {
                    int(sid)
                    for sid in ses_lookup.scalars(
                        select(DetalleReserva.silla_viaje_id).where(
                            DetalleReserva.reserva_id == reserva_ref.id
                        )
                    ).all()
                }
            )
            if reserva_ref is not None
            else []
        )
        pago_id = int(pago_ref.id)
        compra_id = int(compra_ref.id)
        viaje_id = int(compra_ref.viaje_id)
    finally:
        if session_factory is not None:
            ses_lookup.close()

    def _unidad(ses: Session) -> WebhookResultadoOut:
        # Orden global: viaje FOR SHARE -> silla_viaje ORDER BY id -> compra -> reserva -> pago ORDER BY id
        ses.scalar(select(Viaje.id).where(Viaje.id == viaje_id).with_for_update(read=True))
        sillas_bloqueadas = (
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
        sillas_map = {int(s.id): s for s in sillas_bloqueadas}

        compra = ses.scalar(
            select(Compra).where(Compra.id == compra_id).with_for_update()
        )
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

        respuesta_limpia = _combinar_respuesta(pago.respuesta_pasarela, payload_dict)

        if estado_reportado == "rechazado":
            if pago.estado != "pendiente":
                return WebhookResultadoOut(
                    procesado=True,
                    idempotente=True,
                    accion="IDEMPOTENTE",
                    pago_estado=pago.estado,
                    tiquetes_emitidos=0,
                    reembolso_id=None,
                )

            pago.estado = "rechazado"
            pago.respuesta_pasarela = respuesta_limpia
            registrar_auditoria(
                ses,
                actor_tipo="pasarela",
                entidad="pago",
                entidad_id=int(pago.id),
                accion="rechazar_pago",
                valores_anteriores={"estado": "pendiente"},
                valores_nuevos={"estado": "rechazado"},
                creado_en=instante_actual,
                flush=False,
            )
            ses.flush()

            max_intentos = _leer_parametro_entero(ses, "pago_intentos_max", 3)
            if (
                len(pagos_compra) >= max_intentos
                and reserva is not None
                and reserva.estado == "activa"
            ):
                reserva.estado = "liberada"
                reserva.motivo_cierre = "intentos_agotados"
                reserva.cerrada_en = instante_actual
                compra.estado = "abandonada"
                for silla in sillas_bloqueadas:
                    if silla.estado == "reservada":
                        silla.estado = "disponible"
                ses.flush()
                return WebhookResultadoOut(
                    procesado=True,
                    idempotente=False,
                    accion="E3_INTENTOS_AGOTADOS",
                    pago_estado="rechazado",
                    tiquetes_emitidos=0,
                    reembolso_id=None,
                )

            return WebhookResultadoOut(
                procesado=True,
                idempotente=False,
                accion="E3_RECHAZADO",
                pago_estado="rechazado",
                tiquetes_emitidos=0,
                reembolso_id=None,
            )

        # estado_reportado == "aprobado"
        # 1) Ya aprobado o en_revision -> estrictamente idempotente (C-03, WH-15)
        if pago.estado in ("aprobado", "en_revision"):
            reembolso_id = ses.scalar(
                select(Reembolso.id)
                .where(Reembolso.pago_id == pago.id)
                .order_by(Reembolso.id.asc())
            )
            tiquetes_emitidos = (
                ses.scalar(
                    select(func.count(Tiquete.id)).where(Tiquete.compra_id == compra.id)
                )
                if pago.estado == "aprobado"
                else 0
            )
            return WebhookResultadoOut(
                procesado=True,
                idempotente=True,
                accion="IDEMPOTENTE",
                pago_estado=pago.estado,
                tiquetes_emitidos=int(tiquetes_emitidos or 0),
                reembolso_id=int(reembolso_id) if reembolso_id is not None else None,
            )

        if pago.estado == "rechazado":
            return WebhookResultadoOut(
                procesado=False,
                idempotente=True,
                accion="PAGO_YA_RECHAZADO",
                pago_estado="rechazado",
                tiquetes_emitidos=0,
                reembolso_id=None,
            )

        # pago.estado in ("pendiente", "expirado")
        monto_decimal = (
            Decimal(str(monto_pasarela))
            if monto_pasarela is not None
            else Decimal(pago.valor)
        )
        otro_aprobado = any(
            p.estado == "aprobado" and int(p.id) != int(pago.id) for p in pagos_compra
        )

        # 2) E10: pago duplicado sobre compra ya pagada
        if otro_aprobado:
            reemb_id = aplicar_duplicado_e10(
                ses,
                pago=pago,
                monto_decimal=monto_decimal,
                instante_actual=instante_actual,
                respuesta_limpia=respuesta_limpia,
            )
            return WebhookResultadoOut(
                procesado=True,
                idempotente=False,
                accion="E10_PAGO_DUPLICADO",
                pago_estado="en_revision",
                tiquetes_emitidos=0,
                reembolso_id=reemb_id,
            )

        # 3) RN-PAG-10: monto inconsistente
        if not monto_es_consistente(monto_decimal, compra.total):
            estado_prev = pago.estado
            pago.estado = "en_revision"
            pago.monto_pasarela = monto_decimal
            if pago.fecha_pago is None:
                pago.fecha_pago = instante_actual
            pago.respuesta_pasarela = respuesta_limpia
            registrar_auditoria(
                ses,
                actor_tipo="pasarela",
                entidad="pago",
                entidad_id=int(pago.id),
                accion="revision_monto_inconsistente",
                valores_anteriores={"estado": estado_prev},
                valores_nuevos={
                    "estado": "en_revision",
                    "monto_pasarela": str(monto_decimal),
                },
                creado_en=instante_actual,
                flush=False,
            )
            ses.flush()
            return WebhookResultadoOut(
                procesado=True,
                idempotente=False,
                accion="RN_PAG_10_EN_REVISION",
                pago_estado="en_revision",
                tiquetes_emitidos=0,
                reembolso_id=None,
            )

        # 4) E2: reserva sigue activa -> confirmar y emitir tiquetes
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
                respuesta_limpia=respuesta_limpia,
            )
            return WebhookResultadoOut(
                procesado=True,
                idempotente=False,
                accion="E2_APROBADO",
                pago_estado="aprobado",
                tiquetes_emitidos=emitidos,
                reembolso_id=None,
            )

        # 5) E8: aprobación tardía con reserva cerrada (expirada o liberada)
        reemb_id = aplicar_reembolso_pago_tardio_e8(
            ses,
            pago=pago,
            monto_decimal=monto_decimal,
            instante_actual=instante_actual,
            respuesta_limpia=respuesta_limpia,
        )
        return WebhookResultadoOut(
            procesado=True,
            idempotente=False,
            accion="E8_PAGO_TARDIO",
            pago_estado="aprobado",
            tiquetes_emitidos=0,
            reembolso_id=reemb_id,
        )

    for intento in range(2):
        try:
            return ejecutar_en_contexto(db, session_factory, _unidad)
        except _ReintentarPorAprobadoConcurrente:
            if intento == 1:
                raise
    raise AssertionError("No debería alcanzarse")
