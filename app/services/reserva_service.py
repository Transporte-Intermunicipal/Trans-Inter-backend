import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.db.transacciones import ejecutar_transaccion
from app.models import (
    Compra,
    DetalleReserva,
    Pago,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Tiquete,
    Usuario,
    Viaje,
)
from app.schemas.reservas import DetalleReservaOut, ReservaIn, ReservaOut
from app.services.consulta_viajes_service import clave_orden_silla
from app.services.parametros import obtener_parametro
from app.services.reserva_validaciones import (
    calcular_fecha_expiracion_reserva,
    calcular_segundos_restantes,
    calcular_total_reserva,
    validar_cantidad_pasajeros,
    validar_unicidad_en_solicitud,
    validar_ventana_venta_reserva,
)
from app.utils.fechas import ahora_utc

logger = logging.getLogger(__name__)


class _SessionNoCloseProxy:
    """Adapta una sesión existente (p. ej. SAVEPOINT en pruebas) para ejecutar_transaccion."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._nested = (
            session.begin_nested()
            if getattr(session, "join_transaction_mode", None) == "create_savepoint"
            else None
        )

    def __getattr__(self, name: str):
        return getattr(self._session, name)

    def commit(self) -> None:
        if self._nested is not None:
            if self._nested.is_active:
                self._nested.commit()
        else:
            self._session.commit()

    def rollback(self) -> None:
        if self._nested is not None:
            if self._nested.is_active:
                self._nested.rollback()
        else:
            self._session.rollback()

    def close(self) -> None:
        self._nested = None


def _leer_parametro_entero(db: Session, clave: str, default: int) -> int:
    try:
        return obtener_parametro(db, clave, int)
    except ValueError:
        return default


def _ejecutar_en_contexto(
    db: Session | None,
    session_factory: Callable[[], Session] | None,
    fn: Callable[[Session], object],
):
    if session_factory is not None:
        return ejecutar_transaccion(session_factory, fn)
    assert db is not None
    return ejecutar_transaccion(lambda: _SessionNoCloseProxy(db), fn)  # type: ignore[arg-type]


def construir_detalles_out(
    db: Session,
    reserva_id: int,
) -> list[DetalleReservaOut]:
    filas = db.execute(
        select(DetalleReserva, Silla.numero)
        .join(SillaViaje, SillaViaje.id == DetalleReserva.silla_viaje_id)
        .join(Silla, Silla.id == SillaViaje.silla_id)
        .where(DetalleReserva.reserva_id == reserva_id)
        .order_by(DetalleReserva.id.asc())
    ).all()
    return [
        DetalleReservaOut(
            id=det.id,
            silla_viaje_id=det.silla_viaje_id,
            silla_numero=numero,
            pasajero_nombre=det.pasajero_nombre,
            pasajero_tipo_documento=det.pasajero_tipo_documento,
            pasajero_numero_documento=det.pasajero_numero_documento,
            precio=int(det.precio),
        )
        for det, numero in filas
    ]


def construir_reserva_out(
    db: Session,
    reserva: Reserva,
    compra: Compra,
    *,
    ahora: datetime,
) -> ReservaOut:
    detalles = construir_detalles_out(db, reserva.id)
    return ReservaOut(
        id=reserva.id,
        compra_id=compra.id,
        viaje_id=compra.viaje_id,
        estado=reserva.estado,
        motivo_cierre=reserva.motivo_cierre,
        total=int(compra.total),
        creado_en=reserva.creado_en,
        fecha_expiracion=reserva.fecha_expiracion,
        segundos_restantes=calcular_segundos_restantes(reserva.fecha_expiracion, ahora),
        detalles=detalles,
    )


def _sugerir_sillas_disponibles(
    db: Session,
    viaje_id: int,
    *,
    limite: int = 5,
) -> list[dict[str, int | str]]:
    filas = db.execute(
        select(SillaViaje.id, Silla.numero)
        .join(Silla, Silla.id == SillaViaje.silla_id)
        .where(
            SillaViaje.viaje_id == viaje_id,
            SillaViaje.estado == "disponible",
        )
    ).all()
    ordenadas = sorted(filas, key=lambda item: clave_orden_silla(item.numero))
    return [
        {"id": int(sv_id), "numero": numero}
        for sv_id, numero in ordenadas[:limite]
    ]


def _tiene_pago_pendiente_vigente(
    pagos: list[Pago],
    ahora: datetime,
) -> bool:
    return any(
        pago.estado == "pendiente" and pago.fecha_expiracion > ahora for pago in pagos
    )


def expirar_reserva_por_id(
    db: Session | None,
    reserva_id: int,
    *,
    session_factory: Callable[[], Session] | None = None,
    ahora: datetime | None = None,
) -> bool:
    """Ejecuta E4 sobre una reserva aplicando orden global de bloqueos y gracia PAR-02."""
    instante_actual = ahora if ahora is not None else ahora_utc()

    if session_factory is not None:
        s_lookup = session_factory()
        try:
            datos_ref = s_lookup.execute(
                select(Reserva.compra_id, Compra.viaje_id)
                .join(Compra, Compra.id == Reserva.compra_id)
                .where(Reserva.id == reserva_id)
            ).first()
            if datos_ref is None:
                return False
            compra_id, viaje_id = int(datos_ref.compra_id), int(datos_ref.viaje_id)
            silla_ids = list(
                s_lookup.scalars(
                    select(DetalleReserva.silla_viaje_id)
                    .where(DetalleReserva.reserva_id == reserva_id)
                    .order_by(DetalleReserva.silla_viaje_id.asc())
                ).all()
            )
        finally:
            s_lookup.close()
    else:
        assert db is not None
        datos_ref = db.execute(
            select(Reserva.compra_id, Compra.viaje_id)
            .join(Compra, Compra.id == Reserva.compra_id)
            .where(Reserva.id == reserva_id)
        ).first()
        if datos_ref is None:
            return False
        compra_id, viaje_id = int(datos_ref.compra_id), int(datos_ref.viaje_id)
        silla_ids = list(
            db.scalars(
                select(DetalleReserva.silla_viaje_id)
                .where(DetalleReserva.reserva_id == reserva_id)
                .order_by(DetalleReserva.silla_viaje_id.asc())
            ).all()
        )

    def _unidad(ses: Session) -> bool:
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
        compra = ses.scalar(
            select(Compra).where(Compra.id == compra_id).with_for_update()
        )
        reserva = ses.scalar(
            select(Reserva).where(Reserva.id == reserva_id).with_for_update()
        )
        pagos = list(
            ses.scalars(
                select(Pago)
                .where(Pago.compra_id == compra_id)
                .order_by(Pago.id.asc())
                .with_for_update()
            ).all()
        )

        if (
            reserva is None
            or compra is None
            or reserva.estado != "activa"
            or reserva.fecha_expiracion >= instante_actual
            or _tiene_pago_pendiente_vigente(pagos, instante_actual)
        ):
            return False

        reserva.estado = "expirada"
        reserva.cerrada_en = instante_actual
        compra.estado = "expirada"
        for silla in sillas:
            if silla.estado == "reservada":
                silla.estado = "disponible"
        return True

    return bool(_ejecutar_en_contexto(db, session_factory, _unidad))


def _expirar_si_vencidas_previas(
    db: Session | None,
    *,
    session_factory: Callable[[], Session] | None,
    usuario_id: int,
    sillas_ids: list[int],
    ahora: datetime,
) -> None:
    """Expira reservas vencidas del usuario o de las sillas solicitadas antes de E1."""
    s_lookup = session_factory() if session_factory is not None else db
    assert s_lookup is not None
    try:
        candidatos_usuario = list(
            s_lookup.scalars(
                select(Reserva.id)
                .join(Compra, Compra.id == Reserva.compra_id)
                .where(
                    Compra.usuario_id == usuario_id,
                    Reserva.estado == "activa",
                    Reserva.fecha_expiracion < ahora,
                )
            ).all()
        )
        candidatos_sillas = list(
            s_lookup.scalars(
                select(Reserva.id)
                .join(DetalleReserva, DetalleReserva.reserva_id == Reserva.id)
                .where(
                    DetalleReserva.silla_viaje_id.in_(sillas_ids),
                    DetalleReserva.activo.is_(True),
                    Reserva.estado == "activa",
                    Reserva.fecha_expiracion < ahora,
                )
            ).all()
        )
        candidatos = sorted({int(rid) for rid in (*candidatos_usuario, *candidatos_sillas)})
    finally:
        if session_factory is not None:
            s_lookup.close()

    for rid in candidatos:
        try:
            expirar_reserva_por_id(
                db,
                rid,
                session_factory=session_factory,
                ahora=ahora,
            )
        except ErrorNegocio as exc:
            if exc.codigo != "BLOQUEO_AGOTADO":
                raise
            logger.info("Se omitió expiración previa de reserva %s por bloqueo.", rid)


def crear_reserva(
    db: Session | None,
    *,
    usuario_id: int,
    datos: ReservaIn,
    session_factory: Callable[[], Session] | None = None,
    ahora: datetime | None = None,
) -> ReservaOut:
    """Ejecuta E1: crea compra pendiente, reserva activa y detalles bloqueando en orden global."""
    instante_actual = ahora if ahora is not None else ahora_utc()

    ses_lectura = session_factory() if session_factory is not None else db
    assert ses_lectura is not None
    try:
        max_pasajeros = _leer_parametro_entero(ses_lectura, "compra_max_pasajeros", 5)
    finally:
        if session_factory is not None:
            ses_lectura.close()

    validar_cantidad_pasajeros(len(datos.pasajeros), max_pasajeros)
    validar_unicidad_en_solicitud(datos.pasajeros)

    sillas_ids_ordenadas = sorted(p.silla_viaje_id for p in datos.pasajeros)
    _expirar_si_vencidas_previas(
        db,
        session_factory=session_factory,
        usuario_id=usuario_id,
        sillas_ids=sillas_ids_ordenadas,
        ahora=instante_actual,
    )

    def _unidad(ses: Session) -> ReservaOut:
        # 1) Bloqueo de usuario (serializa intentos concurrentes del mismo usuario, PAR-06)
        ses.scalar(
            select(Usuario.id).where(Usuario.id == usuario_id).with_for_update()
        )
        max_activas = _leer_parametro_entero(ses, "reservas_activas_max_usuario", 1)
        activas = list(
            ses.scalars(
                select(Reserva)
                .join(Compra, Compra.id == Reserva.compra_id)
                .where(
                    Compra.usuario_id == usuario_id,
                    Reserva.estado == "activa",
                )
                .order_by(Reserva.id.asc())
            ).all()
        )
        if len(activas) >= max_activas:
            existente = activas[0]
            raise ErrorNegocio(
                codigo="RESERVA_ACTIVA_EXISTENTE",
                detail="Ya tienes una reserva activa en curso.",
                status=409,
                detalles={
                    "reserva_id": existente.id,
                    "compra_id": existente.compra_id,
                    "fecha_expiracion": existente.fecha_expiracion.isoformat(),
                },
            )

        # 2) Bloqueo compartido del viaje (impide E6/E7 concurrentes)
        viaje = ses.scalar(
            select(Viaje).where(Viaje.id == datos.viaje_id).with_for_update(read=True)
        )
        if viaje is None:
            raise ErrorNegocio(
                codigo="VIAJE_NO_ENCONTRADO",
                detail="Viaje no encontrado.",
                status=404,
            )

        cierre_min = _leer_parametro_entero(ses, "venta_cierre_antes_min", 30)
        anticipacion_dias = _leer_parametro_entero(
            ses, "venta_anticipacion_max_dias", 7
        )
        validar_ventana_venta_reserva(
            viaje.estado,
            viaje.salida_programada,
            instante_actual,
            cierre_min,
            anticipacion_dias,
        )

        ruta = ses.get(Ruta, viaje.ruta_id)
        assert ruta is not None

        # 3) Bloqueo ordenado por id ascendente de silla_viaje (evita 40P01)
        sillas_bloqueadas = list(
            ses.scalars(
                select(SillaViaje)
                .where(SillaViaje.id.in_(sillas_ids_ordenadas))
                .order_by(SillaViaje.id.asc())
                .with_for_update()
            ).all()
        )
        sillas_map = {sv.id: sv for sv in sillas_bloqueadas}
        if len(sillas_map) != len(sillas_ids_ordenadas) or any(
            sv.viaje_id != viaje.id for sv in sillas_bloqueadas
        ):
            raise ErrorNegocio(
                codigo="SILLA_INVALIDA",
                detail="Una o más sillas no existen o no pertenecen al viaje.",
                status=422,
            )

        no_disponibles = [
            p.silla_viaje_id
            for p in datos.pasajeros
            if sillas_map[p.silla_viaje_id].estado != "disponible"
        ]
        if no_disponibles:
            sugeridas = _sugerir_sillas_disponibles(ses, viaje.id)
            raise ErrorNegocio(
                codigo="SILLA_NO_DISPONIBLE",
                detail="Una o más sillas seleccionadas ya no están disponibles.",
                status=409,
                detalles={
                    "sillas_no_disponibles": no_disponibles,
                    "sillas_sugeridas": sugeridas,
                },
            )

        # Verificar documentos sin tiquete vigente en este viaje (RN-RES-04)
        docs_solicitados = {
            (p.pasajero_tipo_documento, p.pasajero_numero_documento)
            for p in datos.pasajeros
        }
        tiquetes_vigentes = ses.execute(
            select(Tiquete.pasajero_tipo_documento, Tiquete.pasajero_numero_documento)
            .where(
                Tiquete.viaje_id == viaje.id,
                Tiquete.estado.in_(("emitido", "abordado", "no_presentado")),
            )
        ).all()
        conflictos_doc = [
            {"tipo_documento": td, "numero_documento": nd}
            for td, nd in tiquetes_vigentes
            if (td, nd) in docs_solicitados
        ]
        if conflictos_doc:
            raise ErrorNegocio(
                codigo="PASAJERO_YA_TIENE_TIQUETE",
                detail="Uno o más pasajeros ya tienen un tiquete vigente para este viaje.",
                status=409,
                detalles={"documentos": conflictos_doc},
            )

        # 4) Crear compra, reserva y detalles, y marcar sillas reservadas
        duracion_min = _leer_parametro_entero(ses, "reserva_duracion_min", 10)
        fecha_expiracion = calcular_fecha_expiracion_reserva(
            instante_actual, duracion_min
        )
        precio_unitario = Decimal(int(ruta.precio))
        total = calcular_total_reserva(precio_unitario, len(datos.pasajeros))

        compra = Compra(
            usuario_id=usuario_id,
            viaje_id=viaje.id,
            total=Decimal(total),
            estado="pendiente",
            creado_en=instante_actual,
            actualizado_en=instante_actual,
        )
        ses.add(compra)
        ses.flush()

        reserva = Reserva(
            compra_id=compra.id,
            fecha_expiracion=fecha_expiracion,
            estado="activa",
            creado_en=instante_actual,
            actualizado_en=instante_actual,
        )
        ses.add(reserva)
        ses.flush()

        for p in datos.pasajeros:
            sillas_map[p.silla_viaje_id].estado = "reservada"
            ses.add(
                DetalleReserva(
                    reserva_id=reserva.id,
                    silla_viaje_id=p.silla_viaje_id,
                    pasajero_nombre=p.pasajero_nombre,
                    pasajero_tipo_documento=p.pasajero_tipo_documento,
                    pasajero_numero_documento=p.pasajero_numero_documento,
                    precio=precio_unitario,
                    activo=True,
                    creado_en=instante_actual,
                    actualizado_en=instante_actual,
                )
            )
        ses.flush()

        return construir_reserva_out(ses, reserva, compra, ahora=instante_actual)

    return _ejecutar_en_contexto(db, session_factory, _unidad)  # type: ignore[return-value]


def obtener_activa(
    db: Session,
    usuario_id: int,
    *,
    ahora: datetime | None = None,
) -> ReservaOut:
    """Devuelve la reserva activa vigente del usuario autenticado o 404."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    fila = db.execute(
        select(Reserva, Compra)
        .join(Compra, Compra.id == Reserva.compra_id)
        .where(
            Compra.usuario_id == usuario_id,
            Reserva.estado == "activa",
        )
        .order_by(Reserva.id.desc())
        .limit(1)
    ).first()

    if fila is None:
        raise ErrorNegocio(
            codigo="RESERVA_NO_ENCONTRADA",
            detail="No tienes una reserva activa.",
            status=404,
        )

    reserva, compra = fila
    pagos = list(
        db.scalars(select(Pago).where(Pago.compra_id == compra.id)).all()
    )
    if reserva.fecha_expiracion < instante_actual and not _tiene_pago_pendiente_vigente(
        pagos, instante_actual
    ):
        raise ErrorNegocio(
            codigo="RESERVA_NO_ENCONTRADA",
            detail="No tienes una reserva activa vigente.",
            status=404,
        )

    return construir_reserva_out(db, reserva, compra, ahora=instante_actual)


def obtener_detalle(
    db: Session,
    reserva_id: int,
    usuario_actual: Usuario,
    *,
    ahora: datetime | None = None,
) -> ReservaOut:
    """Obtiene el detalle de una reserva si pertenece al usuario o si es administrador."""
    instante_actual = ahora if ahora is not None else ahora_utc()
    fila = db.execute(
        select(Reserva, Compra)
        .join(Compra, Compra.id == Reserva.compra_id)
        .where(Reserva.id == reserva_id)
    ).first()
    if fila is None:
        raise ErrorNegocio(
            codigo="RESERVA_NO_ENCONTRADA",
            detail="Reserva no encontrada.",
            status=404,
        )

    reserva, compra = fila
    if compra.usuario_id != usuario_actual.id and usuario_actual.rol != "administrador":
        raise ErrorNegocio(
            codigo="RESERVA_NO_ENCONTRADA",
            detail="Reserva no encontrada.",
            status=404,
        )

    return construir_reserva_out(db, reserva, compra, ahora=instante_actual)


def liberar_reserva(
    db: Session | None,
    reserva_id: int,
    usuario_actual: Usuario,
    *,
    session_factory: Callable[[], Session] | None = None,
    ahora: datetime | None = None,
) -> ReservaOut:
    """Libera voluntariamente una reserva activa (RN-RES-08) siguiendo orden global."""
    instante_actual = ahora if ahora is not None else ahora_utc()

    ses_lookup = session_factory() if session_factory is not None else db
    assert ses_lookup is not None
    try:
        ref = ses_lookup.execute(
            select(Reserva, Compra)
            .join(Compra, Compra.id == Reserva.compra_id)
            .where(Reserva.id == reserva_id)
        ).first()
        if ref is None:
            raise ErrorNegocio(
                codigo="RESERVA_NO_ENCONTRADA",
                detail="Reserva no encontrada.",
                status=404,
            )
        _, compra_ref = ref
        if (
            compra_ref.usuario_id != usuario_actual.id
            and usuario_actual.rol != "administrador"
        ):
            raise ErrorNegocio(
                codigo="RESERVA_NO_ENCONTRADA",
                detail="Reserva no encontrada.",
                status=404,
            )
        compra_id = int(compra_ref.id)
        viaje_id = int(compra_ref.viaje_id)
        silla_ids = list(
            ses_lookup.scalars(
                select(DetalleReserva.silla_viaje_id)
                .where(DetalleReserva.reserva_id == reserva_id)
                .order_by(DetalleReserva.silla_viaje_id.asc())
            ).all()
        )
    finally:
        if session_factory is not None:
            ses_lookup.close()

    def _unidad(ses: Session) -> ReservaOut:
        # Orden global: viaje FOR SHARE -> silla_viaje ORDER BY id -> compra -> reserva -> pago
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
        compra = ses.scalar(
            select(Compra).where(Compra.id == compra_id).with_for_update()
        )
        reserva = ses.scalar(
            select(Reserva).where(Reserva.id == reserva_id).with_for_update()
        )
        list(
            ses.scalars(
                select(Pago)
                .where(Pago.compra_id == compra_id)
                .order_by(Pago.id.asc())
                .with_for_update()
            ).all()
        )

        assert reserva is not None and compra is not None
        if reserva.estado != "activa":
            raise ErrorNegocio(
                codigo="RESERVA_NO_ACTIVA",
                detail="Solo se pueden liberar reservas en estado activo.",
                status=409,
            )

        reserva.estado = "liberada"
        reserva.motivo_cierre = "voluntaria"
        reserva.cerrada_en = instante_actual
        compra.estado = "abandonada"
        for silla in sillas:
            if silla.estado == "reservada":
                silla.estado = "disponible"

        ses.flush()
        return construir_reserva_out(ses, reserva, compra, ahora=instante_actual)

    return _ejecutar_en_contexto(db, session_factory, _unidad)  # type: ignore[return-value]
