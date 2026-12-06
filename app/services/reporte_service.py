from datetime import date, datetime, timedelta

from sqlalchemy import column, func, select, table
from sqlalchemy.orm import Session, aliased

from app.models import (
    Cancelacion,
    Compra,
    Pago,
    Reembolso,
    Ruta,
    Terminal,
    Tiquete,
    Viaje,
)
from app.schemas.reportes import (
    CancelacionesReembolsosOut,
    CancelacionGrupoOut,
    IngresoDiarioOut,
    IngresosOut,
    OcupacionOut,
    OcupacionResumenOut,
    OcupacionViajeOut,
    PuntualidadOut,
    ReembolsoGrupoOut,
    ResumenAdminOut,
    ResumenAlertasPendientesOut,
    ResumenKpisOut,
    VentaRutaDiaOut,
    VentasPorRutaOut,
    VentasPorRutaTotalesOut,
)
from app.services import alerta_documentos_service, alerta_viajes_service
from app.services.parametros import obtener_parametro
from app.services.reporte_validaciones import (
    calcular_ocupacion_pct,
    es_viaje_a_tiempo,
    rango_fechas_bogota_utc,
    validar_rango_fechas,
)
from app.services.viaje_validaciones import calcular_retraso_min
from app.utils.paginacion import Paginacion

VW_VENTAS_RUTA_DIA = table(
    "vw_ventas_ruta_dia",
    column("ruta_id"),
    column("fecha"),
    column("tiquetes_emitidos"),
    column("valor_bruto"),
)

VW_OCUPACION_VIAJE = table(
    "vw_ocupacion_viaje",
    column("viaje_id"),
    column("ruta_id"),
    column("estado"),
    column("salida_programada"),
    column("sillas_total"),
    column("tiquetes_vigentes"),
    column("ocupacion_pct"),
)

VW_INGRESOS_PAGO = table(
    "vw_ingresos_pago",
    column("pago_id"),
    column("compra_id"),
    column("viaje_id"),
    column("ruta_id"),
    column("fecha_pago"),
    column("cobrado"),
    column("reembolsado"),
    column("ingreso_neto"),
)


def obtener_ventas_por_ruta(
    db: Session,
    paginacion: Paginacion,
    *,
    fecha_desde: date,
    fecha_hasta: date,
    ruta_id: int | None = None,
) -> VentasPorRutaOut:
    """Consulta ventas por ruta y día calendario Colombia usando vw_ventas_ruta_dia."""
    validar_rango_fechas(fecha_desde, fecha_hasta)

    filtros = [
        VW_VENTAS_RUTA_DIA.c.fecha >= fecha_desde,
        VW_VENTAS_RUTA_DIA.c.fecha <= fecha_hasta,
    ]
    if ruta_id is not None:
        filtros.append(VW_VENTAS_RUTA_DIA.c.ruta_id == ruta_id)

    orig = aliased(Terminal)
    dest = aliased(Terminal)

    total = (
        db.scalar(select(func.count()).select_from(VW_VENTAS_RUTA_DIA).where(*filtros))
        or 0
    )

    totales_row = db.execute(
        select(
            func.coalesce(func.sum(VW_VENTAS_RUTA_DIA.c.tiquetes_emitidos), 0),
            func.coalesce(func.sum(VW_VENTAS_RUTA_DIA.c.valor_bruto), 0),
        ).where(*filtros)
    ).one()

    filas = db.execute(
        select(
            VW_VENTAS_RUTA_DIA.c.ruta_id,
            orig.ciudad,
            dest.ciudad,
            VW_VENTAS_RUTA_DIA.c.fecha,
            VW_VENTAS_RUTA_DIA.c.tiquetes_emitidos,
            VW_VENTAS_RUTA_DIA.c.valor_bruto,
        )
        .join(Ruta, VW_VENTAS_RUTA_DIA.c.ruta_id == Ruta.id)
        .join(orig, Ruta.terminal_origen_id == orig.id)
        .join(dest, Ruta.terminal_destino_id == dest.id)
        .where(*filtros)
        .order_by(VW_VENTAS_RUTA_DIA.c.fecha.desc(), VW_VENTAS_RUTA_DIA.c.ruta_id.asc())
        .offset(paginacion.offset)
        .limit(paginacion.limit)
    ).all()

    items = [
        VentaRutaDiaOut(
            ruta_id=int(fila.ruta_id),
            ruta_nombre=f"{fila[1]} → {fila[2]}",
            fecha=fila.fecha,
            tiquetes_emitidos=int(fila.tiquetes_emitidos),
            valor_bruto=int(fila.valor_bruto),
        )
        for fila in filas
    ]

    return VentasPorRutaOut(
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        moneda="COP",
        items=items,
        total=int(total),
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
        totales=VentasPorRutaTotalesOut(
            tiquetes_emitidos=int(totales_row[0]),
            valor_bruto=int(totales_row[1]),
        ),
    )


def obtener_ocupacion(
    db: Session,
    paginacion: Paginacion,
    *,
    fecha_desde: date,
    fecha_hasta: date,
    ruta_id: int | None = None,
    estado: str | None = None,
) -> OcupacionOut:
    """Consulta ocupación por viaje usando vw_ocupacion_viaje."""
    inicio_utc, fin_utc = rango_fechas_bogota_utc(fecha_desde, fecha_hasta)

    filtros = [
        VW_OCUPACION_VIAJE.c.salida_programada >= inicio_utc,
        VW_OCUPACION_VIAJE.c.salida_programada < fin_utc,
    ]
    if ruta_id is not None:
        filtros.append(VW_OCUPACION_VIAJE.c.ruta_id == ruta_id)
    if estado is not None:
        filtros.append(VW_OCUPACION_VIAJE.c.estado == estado)

    resumen_row = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(VW_OCUPACION_VIAJE.c.sillas_total), 0),
            func.coalesce(func.sum(VW_OCUPACION_VIAJE.c.tiquetes_vigentes), 0),
        ).where(*filtros)
    ).one()

    total = int(resumen_row[0] or 0)
    capacidad_total = int(resumen_row[1] or 0)
    ocupadas_total = int(resumen_row[2] or 0)

    orig = aliased(Terminal)
    dest = aliased(Terminal)
    filas = db.execute(
        select(
            VW_OCUPACION_VIAJE.c.viaje_id,
            VW_OCUPACION_VIAJE.c.ruta_id,
            orig.ciudad,
            dest.ciudad,
            VW_OCUPACION_VIAJE.c.estado,
            VW_OCUPACION_VIAJE.c.salida_programada,
            VW_OCUPACION_VIAJE.c.sillas_total,
            VW_OCUPACION_VIAJE.c.tiquetes_vigentes,
            VW_OCUPACION_VIAJE.c.ocupacion_pct,
        )
        .join(Ruta, VW_OCUPACION_VIAJE.c.ruta_id == Ruta.id)
        .join(orig, Ruta.terminal_origen_id == orig.id)
        .join(dest, Ruta.terminal_destino_id == dest.id)
        .where(*filtros)
        .order_by(
            VW_OCUPACION_VIAJE.c.salida_programada.desc(),
            VW_OCUPACION_VIAJE.c.viaje_id.asc(),
        )
        .offset(paginacion.offset)
        .limit(paginacion.limit)
    ).all()

    items = [
        OcupacionViajeOut(
            viaje_id=int(fila.viaje_id),
            ruta_id=int(fila.ruta_id),
            ruta_nombre=f"{fila[2]} → {fila[3]}",
            estado=fila.estado,
            salida_programada=fila.salida_programada,
            capacidad=int(fila.sillas_total),
            ocupadas=int(fila.tiquetes_vigentes),
            porcentaje_ocupacion=round(float(fila.ocupacion_pct), 2),
        )
        for fila in filas
    ]

    return OcupacionOut(
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        items=items,
        total=total,
        pagina=paginacion.pagina,
        tamano=paginacion.tamano,
        resumen=OcupacionResumenOut(
            total_viajes=total,
            capacidad_total=capacidad_total,
            ocupadas_total=ocupadas_total,
            ocupacion_promedio_pct=calcular_ocupacion_pct(ocupadas_total, capacidad_total),
        ),
    )


def obtener_ingresos(
    db: Session,
    *,
    fecha_desde: date,
    fecha_hasta: date,
    ruta_id: int | None = None,
    metodo: str | None = None,
) -> IngresosOut:
    """Calcula ingresos brutos, reembolsos aprobados y neto en COP (RN-REP-03)."""
    inicio_utc, fin_utc = rango_fechas_bogota_utc(fecha_desde, fecha_hasta)

    filtros = [
        VW_INGRESOS_PAGO.c.fecha_pago >= inicio_utc,
        VW_INGRESOS_PAGO.c.fecha_pago < fin_utc,
    ]
    if ruta_id is not None:
        filtros.append(VW_INGRESOS_PAGO.c.ruta_id == ruta_id)
    if metodo is not None:
        filtros.append(Pago.metodo == metodo)

    fecha_bogota_col = func.date(func.timezone("America/Bogota", VW_INGRESOS_PAGO.c.fecha_pago))

    filas_diarias = db.execute(
        select(
            fecha_bogota_col.label("fecha"),
            func.coalesce(func.sum(VW_INGRESOS_PAGO.c.cobrado), 0).label("bruto"),
            func.coalesce(func.sum(VW_INGRESOS_PAGO.c.reembolsado), 0).label("reembolsado"),
            func.coalesce(func.sum(VW_INGRESOS_PAGO.c.ingreso_neto), 0).label("neto"),
            func.count(VW_INGRESOS_PAGO.c.pago_id).label("cantidad"),
        )
        .select_from(
            VW_INGRESOS_PAGO.join(Pago, VW_INGRESOS_PAGO.c.pago_id == Pago.id)
        )
        .where(*filtros)
        .group_by(fecha_bogota_col)
        .order_by(fecha_bogota_col.asc())
    ).all()

    desglose: list[IngresoDiarioOut] = []
    ingresos_brutos = 0
    reembolsos_aprobados = 0
    ingresos_netos = 0
    cantidad_pagos = 0

    for fila in filas_diarias:
        bruto = int(fila.bruto)
        reemb = int(fila.reembolsado)
        neto = int(fila.neto)
        cant = int(fila.cantidad)

        ingresos_brutos += bruto
        reembolsos_aprobados += reemb
        ingresos_netos += neto
        cantidad_pagos += cant
        desglose.append(
            IngresoDiarioOut(
                fecha=fila.fecha,
                ingresos_brutos=bruto,
                reembolsos_aprobados=reemb,
                ingresos_netos=neto,
            )
        )

    return IngresosOut(
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        moneda="COP",
        ingresos_brutos=ingresos_brutos,
        reembolsos_aprobados=reembolsos_aprobados,
        ingresos_netos=ingresos_netos,
        cantidad_pagos_aprobados=cantidad_pagos,
        desglose_diario=desglose,
    )


def obtener_cancelaciones_reembolsos(
    db: Session,
    *,
    fecha_desde: date,
    fecha_hasta: date,
    ruta_id: int | None = None,
) -> CancelacionesReembolsosOut:
    """Agrupa cancelaciones por origen/regla y todos los reembolsos por estado/motivo."""
    inicio_utc, fin_utc = rango_fechas_bogota_utc(fecha_desde, fecha_hasta)

    filtros_canc = [
        Cancelacion.creado_en >= inicio_utc,
        Cancelacion.creado_en < fin_utc,
    ]
    if ruta_id is not None:
        filtros_canc.append(Viaje.ruta_id == ruta_id)

    filas_canc = db.execute(
        select(
            Cancelacion.origen,
            Cancelacion.regla_aplicada,
            func.count(Cancelacion.id).label("cantidad"),
            func.coalesce(func.sum(Cancelacion.valor_reembolso), 0).label("monto_total"),
        )
        .join(Tiquete, Cancelacion.tiquete_id == Tiquete.id)
        .join(Viaje, Tiquete.viaje_id == Viaje.id)
        .where(*filtros_canc)
        .group_by(Cancelacion.origen, Cancelacion.regla_aplicada)
        .order_by(Cancelacion.origen.asc(), Cancelacion.regla_aplicada.asc())
    ).all()

    cancelaciones_grupos: list[CancelacionGrupoOut] = []
    total_canc = 0
    monto_canc = 0
    for fila in filas_canc:
        cant = int(fila.cantidad)
        monto = int(fila.monto_total)
        total_canc += cant
        monto_canc += monto
        cancelaciones_grupos.append(
            CancelacionGrupoOut(
                origen=fila.origen,
                regla_aplicada=fila.regla_aplicada,
                cantidad=cant,
                monto_total=monto,
            )
        )

    filtros_reemb = [
        Reembolso.creado_en >= inicio_utc,
        Reembolso.creado_en < fin_utc,
    ]
    if ruta_id is not None:
        filtros_reemb.append(Viaje.ruta_id == ruta_id)

    filas_reemb = db.execute(
        select(
            Reembolso.estado,
            Reembolso.motivo,
            func.count(Reembolso.id).label("cantidad"),
            func.coalesce(func.sum(Reembolso.valor), 0).label("monto_total"),
        )
        .join(Pago, Reembolso.pago_id == Pago.id)
        .join(Compra, Pago.compra_id == Compra.id)
        .join(Viaje, Compra.viaje_id == Viaje.id)
        .where(*filtros_reemb)
        .group_by(Reembolso.estado, Reembolso.motivo)
        .order_by(Reembolso.estado.asc(), Reembolso.motivo.asc())
    ).all()

    reembolsos_grupos: list[ReembolsoGrupoOut] = []
    total_reemb = 0
    monto_reemb = 0
    for fila in filas_reemb:
        cant = int(fila.cantidad)
        monto = int(fila.monto_total)
        total_reemb += cant
        monto_reemb += monto
        reembolsos_grupos.append(
            ReembolsoGrupoOut(
                estado=fila.estado,
                motivo=fila.motivo,
                cantidad=cant,
                monto_total=monto,
            )
        )

    return CancelacionesReembolsosOut(
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        moneda="COP",
        total_cancelaciones=total_canc,
        monto_total_cancelaciones=monto_canc,
        total_reembolsos=total_reemb,
        monto_total_reembolsos=monto_reemb,
        cancelaciones_por_origen_regla=cancelaciones_grupos,
        reembolsos_por_estado_motivo=reembolsos_grupos,
    )


def obtener_puntualidad(
    db: Session,
    *,
    fecha_desde: date,
    fecha_hasta: date,
    ruta_id: int | None = None,
    ahora: datetime,
) -> PuntualidadOut:
    """Calcula puntualidad de viajes finalizados y conteo independiente de cancelados."""
    inicio_utc, fin_utc = rango_fechas_bogota_utc(fecha_desde, fecha_hasta)

    filtros = [
        Viaje.salida_programada >= inicio_utc,
        Viaje.salida_programada < fin_utc,
    ]
    if ruta_id is not None:
        filtros.append(Viaje.ruta_id == ruta_id)

    viajes = db.scalars(select(Viaje).where(*filtros)).all()

    total_viajes = len(viajes)
    viajes_cancelados = sum(1 for v in viajes if v.estado == "cancelado")
    finalizados = [v for v in viajes if v.estado == "finalizado"]

    retrasos = [
        calcular_retraso_min(v.salida_programada, v.salida_real, ahora)
        for v in finalizados
    ]
    viajes_finalizados = len(finalizados)
    viajes_a_tiempo = sum(1 for r in retrasos if es_viaje_a_tiempo(r))
    viajes_retrasados = viajes_finalizados - viajes_a_tiempo

    porcentaje_a_tiempo = (
        round(100.0 * viajes_a_tiempo / viajes_finalizados, 2)
        if viajes_finalizados > 0
        else 0.0
    )
    retraso_promedio_min = (
        round(sum(retrasos) / viajes_finalizados, 2) if viajes_finalizados > 0 else 0.0
    )
    retraso_maximo_min = max(retrasos) if retrasos else 0
    porcentaje_cancelados = (
        round(100.0 * viajes_cancelados / total_viajes, 2) if total_viajes > 0 else 0.0
    )

    return PuntualidadOut(
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        total_viajes=total_viajes,
        viajes_finalizados=viajes_finalizados,
        viajes_a_tiempo=viajes_a_tiempo,
        viajes_retrasados=viajes_retrasados,
        porcentaje_a_tiempo=porcentaje_a_tiempo,
        retraso_promedio_min=retraso_promedio_min,
        retraso_maximo_min=retraso_maximo_min,
        viajes_cancelados=viajes_cancelados,
        porcentaje_cancelados=porcentaje_cancelados,
    )


def obtener_resumen_admin(
    db: Session,
    *,
    fecha_desde: date | None = None,
    fecha_hasta: date | None = None,
    hoy: date,
    ahora: datetime,
) -> ResumenAdminOut:
    """Consolida KPIs del rango y conteos actuales de alertas pendientes."""
    hasta = fecha_hasta or hoy
    desde = fecha_desde or (hasta - timedelta(days=30))
    validar_rango_fechas(desde, hasta)

    ingresos = obtener_ingresos(db, fecha_desde=desde, fecha_hasta=hasta)
    ventas = obtener_ventas_por_ruta(
        db,
        Paginacion(pagina=1, tamano=1),
        fecha_desde=desde,
        fecha_hasta=hasta,
    )
    ocupacion = obtener_ocupacion(
        db,
        Paginacion(pagina=1, tamano=1),
        fecha_desde=desde,
        fecha_hasta=hasta,
    )
    puntualidad = obtener_puntualidad(
        db,
        fecha_desde=desde,
        fecha_hasta=hasta,
        ahora=ahora,
    )

    alerta_dias = obtener_parametro(db, "documentos_alerta_dias", int)
    _, total_docs = alerta_documentos_service.listar_alertas_documentos(
        db,
        Paginacion(pagina=1, tamano=1),
        hoy=hoy,
        alerta_dias=alerta_dias,
    )
    _, total_riesgo = alerta_viajes_service.listar_viajes_en_riesgo(
        db,
        Paginacion(pagina=1, tamano=1),
        ahora=ahora,
    )
    pagos_en_revision = (
        db.scalar(select(func.count(Pago.id)).where(Pago.estado == "en_revision")) or 0
    )
    reembolsos_en_revision = (
        db.scalar(
            select(func.count(Reembolso.id)).where(Reembolso.estado == "en_revision")
        )
        or 0
    )

    return ResumenAdminOut(
        fecha_desde=desde,
        fecha_hasta=hasta,
        kpis=ResumenKpisOut(
            ingresos_netos=ingresos.ingresos_netos,
            tiquetes_emitidos=ventas.totales.tiquetes_emitidos,
            ocupacion_promedio_pct=ocupacion.resumen.ocupacion_promedio_pct,
            viajes_finalizados=puntualidad.viajes_finalizados,
            viajes_cancelados=puntualidad.viajes_cancelados,
        ),
        alertas_pendientes=ResumenAlertasPendientesOut(
            documentos_por_vencer=int(total_docs),
            viajes_en_riesgo=int(total_riesgo),
            pagos_en_revision=int(pagos_en_revision),
            reembolsos_en_revision=int(reembolsos_en_revision),
        ),
    )
