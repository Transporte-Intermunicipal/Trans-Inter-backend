from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas.transversal import ConciliacionItemOut, ConciliacionOut
from app.services.parametros import obtener_parametro
from app.utils.fechas import ahora_utc

_DEFINICIONES_CONCILIACION: tuple[tuple[str, str, str], ...] = (
    (
        "C1",
        "Reservas vencidas sin cerrar",
        """
        SELECT r.id
          FROM reserva r
         WHERE r.estado = 'activa'
           AND r.fecha_expiracion < (:ahora)::timestamptz - make_interval(mins => :c1_mins)
         ORDER BY r.id ASC
        """,
    ),
    (
        "C2",
        "Pagos pendientes vencidos sin respuesta definitiva",
        """
        SELECT p.id
          FROM pago p
         WHERE p.estado = 'pendiente'
           AND p.fecha_expiracion < (:ahora)::timestamptz - interval '5 minutes'
         ORDER BY p.id ASC
        """,
    ),
    (
        "C3",
        "Pagos aprobados sin compra pagada y sin reembolso",
        """
        SELECT p.id
          FROM pago p
          JOIN compra c ON c.id = p.compra_id
         WHERE p.estado = 'aprobado'
           AND c.estado IN ('pendiente', 'expirada', 'abandonada')
           AND NOT EXISTS (
               SELECT 1 FROM reembolso r
                WHERE r.pago_id = p.id AND r.estado <> 'anulado'
           )
         ORDER BY p.id ASC
        """,
    ),
    (
        "C4",
        "Viajes en curso mucho después de su llegada estimada",
        """
        SELECT v.id
          FROM viaje v
         WHERE v.estado = 'en_curso'
           AND v.llegada_estimada < (:ahora)::timestamptz - interval '12 hours'
         ORDER BY v.id ASC
        """,
    ),
    (
        "C5",
        "Viajes cuyas sillas no coinciden con las del bus",
        """
        SELECT v.id
          FROM viaje v
         WHERE (SELECT count(*) FROM silla s WHERE s.bus_id = v.bus_id)
            <> (SELECT count(*) FROM silla_viaje sv WHERE sv.viaje_id = v.id)
         ORDER BY v.id ASC
        """,
    ),
    (
        "C6",
        "Reembolsos abiertos hace más de una hora",
        """
        SELECT r.id
          FROM reembolso r
         WHERE r.estado IN ('pendiente', 'fallido', 'en_revision')
           AND r.creado_en < (:ahora)::timestamptz - interval '1 hour'
         ORDER BY r.id ASC
        """,
    ),
    (
        "C7",
        "Espejo de sillas inconsistente con reserva o tiquete",
        """
        SELECT sv.id
          FROM silla_viaje sv
          CROSS JOIN LATERAL (
              SELECT CASE
                  WHEN EXISTS (
                      SELECT 1 FROM tiquete t
                       WHERE t.silla_viaje_id = sv.id
                         AND t.estado IN ('emitido', 'abordado', 'no_presentado')
                  ) THEN 'ocupada'
                  WHEN EXISTS (
                      SELECT 1 FROM detalle_reserva d
                       WHERE d.silla_viaje_id = sv.id AND d.activo
                  ) THEN 'reservada'
                  ELSE 'disponible'
              END AS esperado
          ) e
         WHERE sv.estado <> e.esperado
         ORDER BY sv.id ASC
        """,
    ),
    (
        "C8",
        "Pagos duplicados en revisión sin reembolso pago_duplicado",
        """
        SELECT p.id
          FROM pago p
         WHERE p.estado = 'en_revision'
           AND EXISTS (
               SELECT 1 FROM pago a
                WHERE a.compra_id = p.compra_id
                  AND a.estado = 'aprobado'
                  AND a.id <> p.id
           )
           AND NOT EXISTS (
               SELECT 1 FROM reembolso r
                WHERE r.pago_id = p.id
                  AND r.motivo = 'pago_duplicado'
                  AND r.estado <> 'anulado'
           )
         ORDER BY p.id ASC
        """,
    ),
)


def ejecutar_conciliacion(
    db: Session,
    *,
    ahora: datetime | None = None,
) -> ConciliacionOut:
    """Ejecuta en vivo las 8 consultas de conciliación C1 a C8 (05 §10)."""
    instante = ahora if ahora is not None else ahora_utc()
    try:
        gracia_min = obtener_parametro(db, "pago_gracia_min", int)
    except ValueError:
        gracia_min = 10

    params = {"ahora": instante, "c1_mins": int(gracia_min) + 5}
    consultas: list[ConciliacionItemOut] = []
    hay_hallazgos = False

    for codigo, descripcion, sql in _DEFINICIONES_CONCILIACION:
        ids = [int(row[0]) for row in db.execute(text(sql), params).all()]
        if ids:
            hay_hallazgos = True
        consultas.append(
            ConciliacionItemOut(
                codigo=codigo,
                descripcion=descripcion,
                cantidad=len(ids),
                ids=ids,
            )
        )

    return ConciliacionOut(
        ejecutada_en=instante,
        estado_general="con_hallazgos" if hay_hallazgos else "ok",
        consultas=consultas,
    )
