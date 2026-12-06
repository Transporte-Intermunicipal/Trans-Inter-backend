from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.models import Bus, Conductor, Ruta, Terminal, Viaje
from app.schemas.reportes import ConflictoViajeEnRiesgoOut, ViajeEnRiesgoOut
from app.services.reporte_validaciones import calcular_solapamiento_proyectado_min
from app.services.viaje_validaciones import (
    asegurar_utc,
    calcular_retraso_min,
    evaluar_en_riesgo,
)
from app.utils.paginacion import Paginacion


def _siguiente_viaje(
    lista: list[Viaje],
    viaje_actual: Viaje,
) -> Viaje | None:
    salida_actual = asegurar_utc(viaje_actual.salida_programada)
    for candidato in lista:
        if candidato.id == viaje_actual.id:
            continue
        if asegurar_utc(candidato.salida_programada) > salida_actual:
            return candidato
    return None


def listar_viajes_en_riesgo(
    db: Session,
    paginacion: Paginacion,
    *,
    ahora: datetime,
) -> tuple[list[ViajeEnRiesgoOut], int]:
    """Detecta viajes programados o en curso cuyo retraso invade el siguiente viaje (RN-VIA-10)."""
    orig = aliased(Terminal)
    dest = aliased(Terminal)

    filas_candidatas = db.execute(
        select(Viaje, orig.ciudad, dest.ciudad, Bus, Conductor)
        .join(Ruta, Viaje.ruta_id == Ruta.id)
        .join(orig, Ruta.terminal_origen_id == orig.id)
        .join(dest, Ruta.terminal_destino_id == dest.id)
        .join(Bus, Viaje.bus_id == Bus.id)
        .join(Conductor, Viaje.conductor_id == Conductor.id)
        .where(Viaje.estado.in_(("programado", "en_curso")))
        .order_by(Viaje.salida_programada.asc(), Viaje.id.asc())
    ).all()

    if not filas_candidatas:
        return [], 0

    bus_ids = {viaje.bus_id for viaje, *_ in filas_candidatas}
    conductor_ids = {viaje.conductor_id for viaje, *_ in filas_candidatas}

    no_cancelados = db.scalars(
        select(Viaje)
        .where(
            Viaje.estado != "cancelado",
            (Viaje.bus_id.in_(bus_ids) | Viaje.conductor_id.in_(conductor_ids)),
        )
        .order_by(Viaje.salida_programada.asc(), Viaje.id.asc())
    ).all()

    por_bus: dict[int, list[Viaje]] = defaultdict(list)
    por_conductor: dict[int, list[Viaje]] = defaultdict(list)
    for v in no_cancelados:
        por_bus[v.bus_id].append(v)
        por_conductor[v.conductor_id].append(v)

    alertas: list[ViajeEnRiesgoOut] = []
    ahora_utc = asegurar_utc(ahora)

    for viaje, orig_ciudad, dest_ciudad, bus, conductor in filas_candidatas:
        retraso_min = calcular_retraso_min(
            viaje.salida_programada,
            viaje.salida_real,
            ahora_utc,
        )
        if retraso_min <= 0:
            continue

        conflictos: list[ConflictoViajeEnRiesgoOut] = []
        sig_bus = _siguiente_viaje(por_bus[viaje.bus_id], viaje)
        if sig_bus is not None and evaluar_en_riesgo(
            viaje.estado,
            viaje.bloqueo_hasta,
            retraso_min,
            sig_bus.salida_programada,
        ):
            conflictos.append(
                ConflictoViajeEnRiesgoOut(
                    recurso="bus",
                    recurso_id=bus.id,
                    referencia=bus.placa,
                    viaje_afectado_id=sig_bus.id,
                    salida_programada_afectado=asegurar_utc(sig_bus.salida_programada),
                    solapamiento_min=calcular_solapamiento_proyectado_min(
                        viaje.bloqueo_hasta,
                        retraso_min,
                        sig_bus.salida_programada,
                    ),
                )
            )

        sig_cond = _siguiente_viaje(por_conductor[viaje.conductor_id], viaje)
        if sig_cond is not None and evaluar_en_riesgo(
            viaje.estado,
            viaje.bloqueo_hasta,
            retraso_min,
            sig_cond.salida_programada,
        ):
            conflictos.append(
                ConflictoViajeEnRiesgoOut(
                    recurso="conductor",
                    recurso_id=conductor.id,
                    referencia=conductor.nombre,
                    viaje_afectado_id=sig_cond.id,
                    salida_programada_afectado=asegurar_utc(sig_cond.salida_programada),
                    solapamiento_min=calcular_solapamiento_proyectado_min(
                        viaje.bloqueo_hasta,
                        retraso_min,
                        sig_cond.salida_programada,
                    ),
                )
            )

        if not conflictos:
            continue

        conflictos.sort(key=lambda c: (-c.solapamiento_min, c.recurso, c.viaje_afectado_id))
        bloqueo_proyectado = asegurar_utc(viaje.bloqueo_hasta) + timedelta(minutes=retraso_min)
        alertas.append(
            ViajeEnRiesgoOut(
                viaje_id=viaje.id,
                estado=viaje.estado,
                ruta_nombre=f"{orig_ciudad} → {dest_ciudad}",
                salida_programada=asegurar_utc(viaje.salida_programada),
                bloqueo_hasta_proyectado=bloqueo_proyectado,
                retraso_min=retraso_min,
                conflictos=conflictos,
            )
        )

    alertas.sort(
        key=lambda item: (
            -max(c.solapamiento_min for c in item.conflictos),
            item.viaje_id,
        )
    )
    total = len(alertas)
    return alertas[paginacion.offset : paginacion.offset + paginacion.limit], total
