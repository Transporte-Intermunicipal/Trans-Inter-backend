from collections.abc import Callable
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.errors import ErrorNegocio
from app.db.transacciones import ejecutar_en_contexto
from app.models import (
    Compra,
    ParadaRuta,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Viaje,
)
from app.schemas.consulta import ParadaItinerarioOut
from app.schemas.tiquetes_reembolsos import (
    AbordajeOut,
    TiqueteAbordajeItemOut,
    TiqueteDetalleOut,
    TiqueteOut,
)
from app.services.auditoria_service import registrar_auditoria
from app.services.cancelacion_validaciones import (
    evaluar_ventana_abordaje,
    generar_qr_png,
)
from app.services.consulta_viajes_service import calcular_hora_estimada_paso
from app.services.parametros import obtener_parametro
from app.services.viaje_validaciones import asegurar_utc
from app.utils.fechas import ahora_utc
from app.utils.paginacion import Paginacion


def _leer_parametro_entero(db: Session, clave: str, default: int) -> int:
    try:
        return obtener_parametro(db, clave, int)
    except ValueError:
        return default


def _armar_tiquete_out(
    tiquete: Tiquete,
    viaje: Viaje,
    origen_ciudad: str,
    destino_ciudad: str,
    silla_numero: str,
) -> TiqueteOut:
    return TiqueteOut(
        id=int(tiquete.id),
        compra_id=int(tiquete.compra_id),
        viaje_id=int(tiquete.viaje_id),
        silla_viaje_id=int(tiquete.silla_viaje_id),
        silla_numero=silla_numero,
        codigo=tiquete.codigo,
        pasajero_nombre=tiquete.pasajero_nombre,
        pasajero_tipo_documento=tiquete.pasajero_tipo_documento,
        pasajero_numero_documento=tiquete.pasajero_numero_documento,
        precio=int(tiquete.precio),
        estado=tiquete.estado,
        abordado_en=tiquete.abordado_en,
        salida_programada=viaje.salida_programada,
        origen_ciudad=origen_ciudad,
        destino_ciudad=destino_ciudad,
        creado_en=tiquete.creado_en,
    )


def listar_mis_tiquetes(
    db: Session,
    usuario_id: int,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
    viaje_id: int | None = None,
) -> tuple[list[TiqueteOut], int]:
    """Lista paginada de tiquetes pertenecientes al usuario autenticado (RN-TIQ-08)."""
    orig = aliased(Terminal)
    dest = aliased(Terminal)
    filtros = [Compra.usuario_id == usuario_id]
    if estado is not None:
        filtros.append(Tiquete.estado == estado)
    if viaje_id is not None:
        filtros.append(Tiquete.viaje_id == viaje_id)

    base = (
        select(
            Tiquete,
            Viaje,
            orig.ciudad,
            dest.ciudad,
            Silla.numero,
        )
        .join(Compra, Compra.id == Tiquete.compra_id)
        .join(Viaje, Viaje.id == Tiquete.viaje_id)
        .join(Ruta, Ruta.id == Viaje.ruta_id)
        .join(orig, orig.id == Ruta.terminal_origen_id)
        .join(dest, dest.id == Ruta.terminal_destino_id)
        .join(SillaViaje, SillaViaje.id == Tiquete.silla_viaje_id)
        .join(Silla, Silla.id == SillaViaje.silla_id)
        .where(*filtros)
    )

    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    filas = db.execute(
        base.order_by(Tiquete.creado_en.desc(), Tiquete.id.desc())
        .offset(paginacion.offset)
        .limit(paginacion.tamano)
    ).all()
    items = [
        _armar_tiquete_out(tiq, viaje, orig_c, dest_c, silla_num)
        for tiq, viaje, orig_c, dest_c, silla_num in filas
    ]
    return items, total


def _cargar_tiquete_autorizado(
    db: Session,
    tiquete_id: int,
    usuario_id: int,
    rol: str,
) -> tuple[Tiquete, Compra, Viaje, Ruta, str, str, str]:
    orig = aliased(Terminal)
    dest = aliased(Terminal)
    fila = db.execute(
        select(
            Tiquete,
            Compra,
            Viaje,
            Ruta,
            orig.ciudad,
            dest.ciudad,
            Silla.numero,
        )
        .join(Compra, Compra.id == Tiquete.compra_id)
        .join(Viaje, Viaje.id == Tiquete.viaje_id)
        .join(Ruta, Ruta.id == Viaje.ruta_id)
        .join(orig, orig.id == Ruta.terminal_origen_id)
        .join(dest, dest.id == Ruta.terminal_destino_id)
        .join(SillaViaje, SillaViaje.id == Tiquete.silla_viaje_id)
        .join(Silla, Silla.id == SillaViaje.silla_id)
        .where(Tiquete.id == tiquete_id)
    ).first()

    if fila is None:
        raise ErrorNegocio(
            codigo="TIQUETE_NO_ENCONTRADO",
            detail="Tiquete no encontrado.",
            status=404,
        )
    tiq, compra, viaje, ruta, orig_c, dest_c, silla_num = fila
    if int(compra.usuario_id) != int(usuario_id) and rol != "administrador":
        raise ErrorNegocio(
            codigo="TIQUETE_NO_ENCONTRADO",
            detail="Tiquete no encontrado.",
            status=404,
        )
    return tiq, compra, viaje, ruta, orig_c, dest_c, silla_num


def detalle_tiquete(
    db: Session,
    tiquete_id: int,
    *,
    usuario_id: int,
    rol: str,
) -> TiqueteDetalleOut:
    """Devuelve detalle del tiquete con itinerario estimado de paradas (RN-TIQ-08, 09)."""
    tiq, _, viaje, ruta, orig_c, dest_c, silla_num = _cargar_tiquete_autorizado(
        db,
        tiquete_id,
        usuario_id,
        rol,
    )
    paradas_db = list(
        db.scalars(
            select(ParadaRuta)
            .where(ParadaRuta.ruta_id == ruta.id)
            .order_by(ParadaRuta.orden.asc())
        ).all()
    )
    paradas = [
        ParadaItinerarioOut(
            orden=p.orden,
            tipo=p.tipo,
            nombre=p.nombre,
            minutos_desde_origen=p.minutos_desde_origen,
            hora_estimada_paso=calcular_hora_estimada_paso(
                viaje.salida_programada,
                p.minutos_desde_origen,
            ),
            es_estimada=True,
        )
        for p in paradas_db
    ]
    base = _armar_tiquete_out(tiq, viaje, orig_c, dest_c, silla_num)
    return TiqueteDetalleOut(
        **base.model_dump(),
        ruta_nombre=f"{orig_c} → {dest_c}",
        llegada_estimada=viaje.llegada_estimada,
        viaje_estado=viaje.estado,
        paradas=paradas,
    )


def obtener_qr_tiquete(
    db: Session,
    tiquete_id: int,
    *,
    usuario_id: int,
    rol: str,
) -> bytes:
    """Genera los bytes PNG del código QR único del tiquete (RN-TIQ-03)."""
    tiq, *_ = _cargar_tiquete_autorizado(db, tiquete_id, usuario_id, rol)
    return generar_qr_png(tiq.codigo)


def validar_abordaje(
    db: Session | None,
    *,
    codigo: str,
    actor_id: int,
    ahora: datetime | None = None,
    session_factory: Callable[[], Session] | None = None,
) -> AbordajeOut:
    """Valida el código QR de un tiquete y registra su abordaje de forma atómica."""
    instante_actual = asegurar_utc(ahora) if ahora is not None else ahora_utc()

    def _unidad(ses: Session) -> AbordajeOut:
        tiq_ref = ses.scalar(select(Tiquete.id, Tiquete.viaje_id).where(Tiquete.codigo == codigo))
        if tiq_ref is None:
            raise ErrorNegocio(
                codigo="TIQUETE_NO_ENCONTRADO",
                detail="Código de tiquete no encontrado.",
                status=404,
            )

        ref_fila = ses.execute(
            select(Tiquete.id, Tiquete.viaje_id).where(Tiquete.codigo == codigo)
        ).one()
        viaje_id = int(ref_fila.viaje_id)

        viaje = ses.scalar(
            select(Viaje).where(Viaje.id == viaje_id).with_for_update(read=True)
        )
        tiq = ses.scalar(
            select(Tiquete).where(Tiquete.id == int(ref_fila.id)).with_for_update()
        )
        assert viaje is not None and tiq is not None

        if viaje.estado != "programado":
            raise ErrorNegocio(
                codigo="ABORDAJE_FUERA_DE_ESTADO",
                detail="Solo se puede abordar un viaje en estado programado.",
                status=409,
            )

        if tiq.estado == "abordado":
            raise ErrorNegocio(
                codigo="TIQUETE_YA_ABORDADO",
                detail="El tiquete ya fue validado para abordaje.",
                status=409,
            )

        if tiq.estado != "emitido":
            raise ErrorNegocio(
                codigo="TIQUETE_NO_VALIDO_ABORDAJE",
                detail=f"El tiquete en estado '{tiq.estado}' no es válido para abordaje.",
                status=409,
            )

        ventana_min = _leer_parametro_entero(ses, "abordaje_ventana_min", 60)
        if not evaluar_ventana_abordaje(viaje.salida_programada, instante_actual, ventana_min):
            raise ErrorNegocio(
                codigo="VENTANA_ABORDAJE_NO_ABIERTA",
                detail="Aún no abre la ventana de abordaje para este viaje (PAR-08).",
                status=409,
            )

        tiq.estado = "abordado"
        tiq.abordado_en = instante_actual
        tiq.abordado_por_id = actor_id
        ses.flush()

        silla_num = ses.scalar(
            select(Silla.numero)
            .join(SillaViaje, SillaViaje.silla_id == Silla.id)
            .where(SillaViaje.id == tiq.silla_viaje_id)
        )

        registrar_auditoria(
            ses,
            actor_tipo="usuario",
            usuario_id=actor_id,
            entidad="tiquete",
            entidad_id=int(tiq.id),
            accion="validar_abordaje",
            valores_anteriores={"estado": "emitido"},
            valores_nuevos={"estado": "abordado"},
            creado_en=instante_actual,
            flush=False,
        )

        return AbordajeOut(
            tiquete_id=int(tiq.id),
            viaje_id=int(tiq.viaje_id),
            silla_numero=str(silla_num or ""),
            pasajero_nombre=tiq.pasajero_nombre,
            pasajero_tipo_documento=tiq.pasajero_tipo_documento,
            pasajero_numero_documento=tiq.pasajero_numero_documento,
            estado=tiq.estado,
            abordado_en=instante_actual,
        )

    return ejecutar_en_contexto(db, session_factory, _unidad)


def listar_abordaje_viaje(
    db: Session,
    viaje_id: int,
    paginacion: Paginacion,
    *,
    estado: str | None = None,
    q: str | None = None,
) -> tuple[list[TiqueteAbordajeItemOut], int]:
    """Lista los tiquetes de un viaje para control operativo de abordaje."""
    if db.get(Viaje, viaje_id) is None:
        raise ErrorNegocio(
            codigo="VIAJE_NO_ENCONTRADO",
            detail="Viaje no encontrado.",
            status=404,
        )

    filtros = [Tiquete.viaje_id == viaje_id]
    if estado is not None:
        filtros.append(Tiquete.estado == estado)
    if q is not None and q.strip():
        patron = f"%{q.strip()}%"
        filtros.append(
            or_(
                Tiquete.pasajero_nombre.ilike(patron),
                Tiquete.pasajero_numero_documento.ilike(patron),
                Tiquete.codigo.ilike(patron),
            )
        )

    base = (
        select(Tiquete, Silla.numero)
        .join(SillaViaje, SillaViaje.id == Tiquete.silla_viaje_id)
        .join(Silla, Silla.id == SillaViaje.silla_id)
        .where(*filtros)
    )
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    filas = db.execute(
        base.order_by(Silla.numero.asc(), Tiquete.id.asc())
        .offset(paginacion.offset)
        .limit(paginacion.tamano)
    ).all()
    items = [
        TiqueteAbordajeItemOut(
            id=int(tiq.id),
            compra_id=int(tiq.compra_id),
            silla_numero=silla_num,
            codigo=tiq.codigo,
            pasajero_nombre=tiq.pasajero_nombre,
            pasajero_tipo_documento=tiq.pasajero_tipo_documento,
            pasajero_numero_documento=tiq.pasajero_numero_documento,
            estado=tiq.estado,
            abordado_en=tiq.abordado_en,
        )
        for tiq, silla_num in filas
    ]
    return items, total
