from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.errors import ErrorNegocio, obtener_nombre_restriccion
from app.models import (
    Compra,
    ParadaRuta,
    Reserva,
    Ruta,
    Terminal,
    Tiquete,
    Usuario,
    Viaje,
)
from app.schemas.catalogo import (
    ParadaOut,
    ParadasIn,
    RutaDetalleOut,
    RutaIn,
    RutaOut,
    RutaUpdate,
    TerminalResumen,
)
from app.services.auditoria_service import registrar_auditoria
from app.services.catalogo_validaciones import (
    duracion_minima_para_paradas,
    normalizar_texto,
    validar_paradas,
)
from app.services.parametros import obtener_parametro
from app.utils.fechas import ahora_utc
from app.utils.paginacion import Paginacion


def _traducir_error_integridad_ruta(error: IntegrityError) -> ErrorNegocio:
    restriccion = obtener_nombre_restriccion(error)
    if restriccion == "uq_ruta_origen_destino_activa":
        return ErrorNegocio(
            codigo="RUTA_DUPLICADA",
            detail="Ya existe una ruta activa para ese origen y destino.",
            status=409,
        )
    if restriccion == "uq_parada_ruta_orden":
        return ErrorNegocio(
            codigo="PARADAS_INVALIDAS",
            detail="El orden de las paradas entra en conflicto.",
            status=422,
        )
    if restriccion and restriccion.startswith("ck_"):
        return ErrorNegocio(
            codigo="VALIDACION",
            detail="Los datos incumplen las restricciones del sistema.",
            status=422,
        )
    return ErrorNegocio(
        codigo="VALIDACION",
        detail="Error de integridad al guardar la ruta.",
        status=422,
    )


def _construir_ruta_out(
    ruta: Ruta,
    origen: Terminal,
    destino: Terminal,
    total_paradas: int,
) -> RutaOut:
    return RutaOut(
        id=ruta.id,
        origen=TerminalResumen.model_validate(origen),
        destino=TerminalResumen.model_validate(destino),
        distancia_km=float(ruta.distancia_km),
        duracion_estimada_min=ruta.duracion_estimada_min,
        precio=int(ruta.precio),
        estado=ruta.estado,
        total_paradas=int(total_paradas),
    )


def _cargar_detalle_ruta(
    db: Session,
    ruta_id: int,
    *,
    solo_activas: bool,
) -> RutaDetalleOut:
    Origen = aliased(Terminal)
    Destino = aliased(Terminal)

    filtros = [Ruta.id == ruta_id]
    if solo_activas:
        filtros.extend(
            [
                Ruta.estado == "activa",
                Origen.estado == "activa",
                Destino.estado == "activa",
            ]
        )

    fila = db.execute(
        select(Ruta, Origen, Destino)
        .join(Origen, Ruta.terminal_origen_id == Origen.id)
        .join(Destino, Ruta.terminal_destino_id == Destino.id)
        .where(*filtros)
    ).first()

    if fila is None:
        raise ErrorNegocio(
            codigo="RUTA_NO_ENCONTRADA",
            detail="Ruta no encontrada.",
            status=404,
        )

    ruta, origen, destino = fila
    parada_duracion_min = obtener_parametro(db, "parada_duracion_min", int)

    TerminalParada = aliased(Terminal)
    filas_paradas = db.execute(
        select(ParadaRuta, TerminalParada)
        .outerjoin(TerminalParada, ParadaRuta.terminal_id == TerminalParada.id)
        .where(ParadaRuta.ruta_id == ruta.id)
        .order_by(ParadaRuta.orden.asc())
    ).all()

    paradas_out = [
        ParadaOut(
            orden=parada.orden,
            tipo=parada.tipo,
            nombre=parada.nombre,
            terminal=(
                TerminalResumen.model_validate(term_parada)
                if term_parada is not None
                else None
            ),
            minutos_desde_origen=parada.minutos_desde_origen,
            duracion_min=parada_duracion_min,
        )
        for parada, term_parada in filas_paradas
    ]

    return RutaDetalleOut(
        id=ruta.id,
        origen=TerminalResumen.model_validate(origen),
        destino=TerminalResumen.model_validate(destino),
        distancia_km=float(ruta.distancia_km),
        duracion_estimada_min=ruta.duracion_estimada_min,
        precio=int(ruta.precio),
        estado=ruta.estado,
        paradas=paradas_out,
    )


def listar_rutas(
    db: Session,
    paginacion: Paginacion,
    *,
    solo_activas: bool,
    estado: str | None = None,
    origen_id: int | None = None,
    destino_id: int | None = None,
) -> tuple[list[RutaOut], int]:
    """Lista rutas con filtros y orden determinista por origen y destino."""
    Origen = aliased(Terminal)
    Destino = aliased(Terminal)

    filtros = []
    if solo_activas:
        filtros.extend(
            [
                Ruta.estado == "activa",
                Origen.estado == "activa",
                Destino.estado == "activa",
            ]
        )
    elif estado is not None:
        filtros.append(Ruta.estado == estado)

    if origen_id is not None:
        filtros.append(Ruta.terminal_origen_id == origen_id)
    if destino_id is not None:
        filtros.append(Ruta.terminal_destino_id == destino_id)

    total = (
        db.scalar(
            select(func.count(Ruta.id))
            .join(Origen, Ruta.terminal_origen_id == Origen.id)
            .join(Destino, Ruta.terminal_destino_id == Destino.id)
            .where(*filtros)
        )
        or 0
    )

    conteo_paradas = (
        select(func.count(ParadaRuta.id))
        .where(ParadaRuta.ruta_id == Ruta.id)
        .correlate(Ruta)
        .scalar_subquery()
    )

    filas = db.execute(
        select(Ruta, Origen, Destino, conteo_paradas.label("total_paradas"))
        .join(Origen, Ruta.terminal_origen_id == Origen.id)
        .join(Destino, Ruta.terminal_destino_id == Destino.id)
        .where(*filtros)
        .order_by(
            Origen.ciudad.asc(),
            Origen.nombre.asc(),
            Destino.ciudad.asc(),
            Destino.nombre.asc(),
            Ruta.id.asc(),
        )
        .offset(paginacion.offset)
        .limit(paginacion.limit)
    ).all()

    items = [
        _construir_ruta_out(ruta, origen, destino, total_paradas or 0)
        for ruta, origen, destino, total_paradas in filas
    ]
    return items, int(total)


def listar_origenes_activos(db: Session) -> list[TerminalResumen]:
    """Devuelve terminales activas que son origen de al menos una ruta activa válida."""
    Origen = aliased(Terminal)
    Destino = aliased(Terminal)

    subconsulta = (
        select(Ruta.terminal_origen_id)
        .join(Origen, Ruta.terminal_origen_id == Origen.id)
        .join(Destino, Ruta.terminal_destino_id == Destino.id)
        .where(
            Ruta.estado == "activa",
            Origen.estado == "activa",
            Destino.estado == "activa",
        )
    )

    terminales = db.scalars(
        select(Terminal)
        .where(Terminal.id.in_(subconsulta))
        .order_by(Terminal.ciudad.asc(), Terminal.nombre.asc(), Terminal.id.asc())
    ).all()
    return [TerminalResumen.model_validate(t) for t in terminales]


def listar_destinos_activos(db: Session, origen_id: int) -> list[TerminalResumen]:
    """Devuelve terminales activas alcanzables desde un origen activo por ruta activa."""
    Origen = aliased(Terminal)
    Destino = aliased(Terminal)

    subconsulta = (
        select(Ruta.terminal_destino_id)
        .join(Origen, Ruta.terminal_origen_id == Origen.id)
        .join(Destino, Ruta.terminal_destino_id == Destino.id)
        .where(
            Ruta.terminal_origen_id == origen_id,
            Ruta.estado == "activa",
            Origen.estado == "activa",
            Destino.estado == "activa",
        )
    )

    terminales = db.scalars(
        select(Terminal)
        .where(Terminal.id.in_(subconsulta))
        .order_by(Terminal.ciudad.asc(), Terminal.nombre.asc(), Terminal.id.asc())
    ).all()
    return [TerminalResumen.model_validate(t) for t in terminales]


def obtener_ruta(
    db: Session,
    ruta_id: int,
    *,
    solo_activas: bool,
) -> RutaDetalleOut:
    """Obtiene el detalle de una ruta con sus paradas."""
    return _cargar_detalle_ruta(db, ruta_id, solo_activas=solo_activas)


def _bloquear_terminales_ruta(
    db: Session,
    origen_id: int,
    destino_id: int,
    *,
    status_no_encontrada: int,
    status_inactiva: int,
) -> tuple[Terminal, Terminal]:
    terminales = {
        t.id: t
        for t in db.scalars(
            select(Terminal)
            .where(Terminal.id.in_([origen_id, destino_id]))
            .order_by(Terminal.id.asc())
            .with_for_update(read=True)
        ).all()
    }

    origen = terminales.get(origen_id)
    destino = terminales.get(destino_id)
    if origen is None or destino is None:
        raise ErrorNegocio(
            codigo="TERMINAL_NO_ENCONTRADA",
            detail="La terminal de origen o destino no existe.",
            status=status_no_encontrada,
        )

    if origen.estado != "activa" or destino.estado != "activa":
        raise ErrorNegocio(
            codigo="TERMINAL_INACTIVA",
            detail="Las terminales de origen y destino deben estar activas.",
            status=status_inactiva,
        )

    return origen, destino


def crear_ruta(
    db: Session,
    datos: RutaIn,
    *,
    actor_id: int | None = None,
) -> RutaOut:
    """Crea una ruta activa validando terminales y unicidad direccional."""
    if datos.terminal_origen_id == datos.terminal_destino_id:
        raise ErrorNegocio(
            codigo="RUTA_TERMINAL_IGUAL",
            detail="La terminal de origen y la de destino deben ser distintas.",
            status=422,
        )

    origen, destino = _bloquear_terminales_ruta(
        db,
        datos.terminal_origen_id,
        datos.terminal_destino_id,
        status_no_encontrada=422,
        status_inactiva=422,
    )

    ruta = Ruta(
        terminal_origen_id=datos.terminal_origen_id,
        terminal_destino_id=datos.terminal_destino_id,
        distancia_km=datos.distancia_km,
        duracion_estimada_min=datos.duracion_estimada_min,
        precio=datos.precio,
        estado="activa",
    )
    try:
        db.add(ruta)
        db.flush()
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="ruta",
            entidad_id=int(ruta.id),
            accion="crear_ruta",
            valores_nuevos={
                "terminal_origen_id": int(ruta.terminal_origen_id),
                "terminal_destino_id": int(ruta.terminal_destino_id),
                "precio": int(ruta.precio),
                "estado": ruta.estado,
            },
        )
        db.commit()
        db.refresh(ruta)
        return _construir_ruta_out(ruta, origen, destino, 0)
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_ruta(error) from error


def editar_ruta(
    db: Session,
    ruta_id: int,
    datos: RutaUpdate,
    *,
    actor_id: int | None = None,
) -> RutaOut:
    """Edita parcialmente distancia, duración y/o precio de una ruta."""
    ruta = db.scalar(
        select(Ruta).where(Ruta.id == ruta_id).with_for_update()
    )
    if ruta is None:
        raise ErrorNegocio(
            codigo="RUTA_NO_ENCONTRADA",
            detail="Ruta no encontrada.",
            status=404,
        )

    if datos.duracion_estimada_min is not None:
        paradas = list(
            db.scalars(
                select(ParadaRuta)
                .where(ParadaRuta.ruta_id == ruta_id)
                .order_by(ParadaRuta.orden.asc())
            ).all()
        )
        if paradas:
            parada_duracion_min = obtener_parametro(db, "parada_duracion_min", int)
            duracion_minima = duracion_minima_para_paradas(paradas, parada_duracion_min)
            if datos.duracion_estimada_min < duracion_minima:
                raise ErrorNegocio(
                    codigo="DURACION_INCOMPATIBLE_PARADAS",
                    detail="La duración es menor que la exigida por las paradas actuales.",
                    status=422,
                    detalles={"duracion_minima_min": duracion_minima},
                )

    anteriores = {
        "distancia_km": float(ruta.distancia_km),
        "duracion_estimada_min": int(ruta.duracion_estimada_min),
        "precio": int(ruta.precio),
    }
    if datos.distancia_km is not None:
        ruta.distancia_km = datos.distancia_km
    if datos.duracion_estimada_min is not None:
        ruta.duracion_estimada_min = datos.duracion_estimada_min
    if datos.precio is not None:
        ruta.precio = datos.precio

    accion = (
        "actualizar_precio"
        if datos.precio is not None and int(ruta.precio) != anteriores["precio"]
        else "editar_ruta"
    )
    try:
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="ruta",
            entidad_id=int(ruta.id),
            accion=accion,
            valores_anteriores=anteriores,
            valores_nuevos={
                "distancia_km": float(ruta.distancia_km),
                "duracion_estimada_min": int(ruta.duracion_estimada_min),
                "precio": int(ruta.precio),
            },
        )
        db.commit()
        db.refresh(ruta)
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_ruta(error) from error

    origen = db.get(Terminal, ruta.terminal_origen_id)
    destino = db.get(Terminal, ruta.terminal_destino_id)
    total_paradas = (
        db.scalar(select(func.count(ParadaRuta.id)).where(ParadaRuta.ruta_id == ruta.id))
        or 0
    )
    return _construir_ruta_out(ruta, origen, destino, total_paradas)


def cambiar_estado_ruta(
    db: Session,
    ruta_id: int,
    nuevo_estado: str,
    *,
    actor_id: int | None = None,
) -> RutaOut:
    """Activa o desactiva una ruta respetando el orden global de bloqueos."""
    if nuevo_estado == "activa":
        ruta_ref = db.get(Ruta, ruta_id)
        if ruta_ref is None:
            raise ErrorNegocio(
                codigo="RUTA_NO_ENCONTRADA",
                detail="Ruta no encontrada.",
                status=404,
            )

        origen_id = ruta_ref.terminal_origen_id
        destino_id = ruta_ref.terminal_destino_id
        # Orden de bloqueo: terminales por id ascendente (FOR SHARE) y luego ruta (FOR UPDATE)
        terminales = {
            t.id: t
            for t in db.scalars(
                select(Terminal)
                .where(Terminal.id.in_([origen_id, destino_id]))
                .order_by(Terminal.id.asc())
                .with_for_update(read=True)
            ).all()
        }
        ruta = db.scalar(select(Ruta).where(Ruta.id == ruta_id).with_for_update())
        if ruta is None:
            raise ErrorNegocio(
                codigo="RUTA_NO_ENCONTRADA",
                detail="Ruta no encontrada.",
                status=404,
            )

        origen = terminales[origen_id]
        destino = terminales[destino_id]

        if ruta.estado != "activa":
            if origen.estado != "activa" or destino.estado != "activa":
                raise ErrorNegocio(
                    codigo="TERMINAL_INACTIVA",
                    detail="No se puede reactivar la ruta mientras una de sus terminales esté inactiva.",
                    status=409,
                )
            ruta.estado = "activa"
            registrar_auditoria(
                db,
                actor_tipo="usuario" if actor_id is not None else "sistema",
                usuario_id=actor_id,
                entidad="ruta",
                entidad_id=int(ruta.id),
                accion="cambiar_estado_ruta",
                valores_anteriores={"estado": "inactiva"},
                valores_nuevos={"estado": "activa"},
            )
            try:
                db.commit()
                db.refresh(ruta)
            except IntegrityError as error:
                db.rollback()
                raise _traducir_error_integridad_ruta(error) from error

        total_paradas = (
            db.scalar(select(func.count(ParadaRuta.id)).where(ParadaRuta.ruta_id == ruta.id))
            or 0
        )
        return _construir_ruta_out(ruta, origen, destino, total_paradas)

    ruta = db.scalar(select(Ruta).where(Ruta.id == ruta_id).with_for_update())
    if ruta is None:
        raise ErrorNegocio(
            codigo="RUTA_NO_ENCONTRADA",
            detail="Ruta no encontrada.",
            status=404,
        )

    if ruta.estado != "inactiva":
        ahora = ahora_utc()
        viajes_futuros = list(
            db.scalars(
                select(Viaje)
                .where(
                    Viaje.ruta_id == ruta_id,
                    Viaje.estado == "programado",
                    Viaje.salida_programada > ahora,
                )
                .order_by(Viaje.id.asc())
                .with_for_update()
            ).all()
        )
        if viajes_futuros:
            viajes_futuros_ids = [v.id for v in viajes_futuros]
            con_ventas = int(
                db.scalar(
                    select(func.count(func.distinct(Tiquete.viaje_id))).where(
                        Tiquete.viaje_id.in_(viajes_futuros_ids),
                        Tiquete.estado.in_(("emitido", "abordado")),
                    )
                )
                or 0
            )
            if con_ventas == 0:
                con_ventas = int(
                    db.scalar(
                        select(func.count(func.distinct(Compra.viaje_id))).where(
                            Compra.viaje_id.in_(viajes_futuros_ids),
                            Compra.estado.in_(["pagada", "parcialmente_cancelada"]),
                        )
                    )
                    or 0
                )
            con_reservas_activas = int(
                db.scalar(
                    select(func.count(func.distinct(Compra.viaje_id)))
                    .join(Reserva, Reserva.compra_id == Compra.id)
                    .where(
                        Compra.viaje_id.in_(viajes_futuros_ids),
                        Reserva.estado == "activa",
                    )
                )
                or 0
            )
            if con_ventas > 0 or con_reservas_activas > 0:
                raise ErrorNegocio(
                    codigo="RUTA_CON_VIAJES_FUTUROS",
                    detail="La ruta tiene viajes futuros con ventas o reservas activas.",
                    status=409,
                    detalles={
                        "viajes_futuros": len(viajes_futuros),
                        "con_ventas": con_ventas,
                        "con_reservas_activas": con_reservas_activas,
                    },
                )

            cancelador_id = actor_id
            if cancelador_id is None:
                cancelador_id = db.scalar(
                    select(Usuario.id)
                    .where(Usuario.rol == "administrador", Usuario.estado == "activo")
                    .order_by(Usuario.id.asc())
                    .limit(1)
                )
            for viaje_futuro in viajes_futuros:
                viaje_futuro.estado = "cancelado"
                viaje_futuro.motivo_cancelacion = "Ruta desactivada"
                viaje_futuro.cancelado_por_id = cancelador_id
                viaje_futuro.cancelado_en = ahora

        ruta.estado = "inactiva"
        registrar_auditoria(
            db,
            actor_tipo="usuario" if actor_id is not None else "sistema",
            usuario_id=actor_id,
            entidad="ruta",
            entidad_id=int(ruta.id),
            accion="cambiar_estado_ruta",
            valores_anteriores={"estado": "activa"},
            valores_nuevos={"estado": "inactiva"},
        )
        db.commit()
        db.refresh(ruta)

    origen = db.get(Terminal, ruta.terminal_origen_id)
    destino = db.get(Terminal, ruta.terminal_destino_id)
    total_paradas = (
        db.scalar(select(func.count(ParadaRuta.id)).where(ParadaRuta.ruta_id == ruta.id))
        or 0
    )
    return _construir_ruta_out(ruta, origen, destino, total_paradas)


def reemplazar_paradas(
    db: Session,
    ruta_id: int,
    datos: ParadasIn,
) -> RutaDetalleOut:
    """Reemplaza atómicamente la lista completa de paradas de una ruta."""
    ruta = db.scalar(select(Ruta).where(Ruta.id == ruta_id).with_for_update())
    if ruta is None:
        raise ErrorNegocio(
            codigo="RUTA_NO_ENCONTRADA",
            detail="Ruta no encontrada.",
            status=404,
        )

    parada_duracion_min = obtener_parametro(db, "parada_duracion_min", int)
    terminal_ids = {
        parada.terminal_id
        for parada in datos.paradas
        if parada.terminal_id is not None
    }
    terminales_por_id: dict[int, str] = {}
    if terminal_ids:
        filas = db.execute(
            select(Terminal.id, Terminal.estado).where(Terminal.id.in_(terminal_ids))
        ).all()
        terminales_por_id = {tid: estado for tid, estado in filas}

    validar_paradas(
        datos.paradas,
        duracion_ruta_min=ruta.duracion_estimada_min,
        parada_duracion_min=parada_duracion_min,
        terminal_origen_id=ruta.terminal_origen_id,
        terminal_destino_id=ruta.terminal_destino_id,
        terminales_por_id=terminales_por_id,
    )

    try:
        db.execute(delete(ParadaRuta).where(ParadaRuta.ruta_id == ruta_id))
        db.flush()

        for orden, parada in enumerate(datos.paradas, start=1):
            db.add(
                ParadaRuta(
                    ruta_id=ruta_id,
                    orden=orden,
                    tipo=parada.tipo,
                    nombre=normalizar_texto(parada.nombre),
                    terminal_id=parada.terminal_id,
                    minutos_desde_origen=parada.minutos_desde_origen,
                )
            )
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_ruta(error) from error

    return _cargar_detalle_ruta(db, ruta_id, solo_activas=False)
