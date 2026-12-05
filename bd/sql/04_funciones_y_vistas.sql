-- =====================================================================
-- Trans-Inter · 04_funciones_y_vistas.sql
-- Funciones auxiliares, inmutabilidad de auditoria, vistas de consulta y
-- reportes (N2), conciliacion y permisos.
-- Fuente: docs/05-restricciones.md (v0.2) §6.10, §10; docs/02 §2 (indicadores
--         derivados); docs/01 RN-REP-01..03, RN-FLO-09, RN-CAN-02.
-- =====================================================================

-- ---------------------------------------------------------------------
-- Auditoria inmutable (RN-AUD-02, 05 §6.10)
-- ---------------------------------------------------------------------

CREATE OR REPLACE FUNCTION fn_auditoria_inmutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION USING ERRCODE = 'TI003', MESSAGE = 'auditoria es de solo insercion';
END $$;

CREATE TRIGGER trg_auditoria_inmutable BEFORE UPDATE OR DELETE ON auditoria
  FOR EACH ROW EXECUTE FUNCTION fn_auditoria_inmutable();
CREATE TRIGGER trg_auditoria_sin_truncate BEFORE TRUNCATE ON auditoria
  FOR EACH STATEMENT EXECUTE FUNCTION fn_auditoria_inmutable();

-- ---------------------------------------------------------------------
-- Funciones de calculo
-- ---------------------------------------------------------------------

-- RN-CAN-02: porcentaje de reembolso segun la politica vigente y el tiempo restante hasta la salida.
-- Devuelve NULL si los minutos son negativos: el servicio ya debe haber rechazado
-- la cancelacion (RN-CAN-01, la salida ya paso). 1440 min o mas = 90, 120 o mas = 50, 0 o mas = 0.
CREATE OR REPLACE FUNCTION fn_porcentaje_reembolso(p_minutos_restantes integer)
RETURNS numeric LANGUAGE sql STABLE AS $$
  SELECT porcentaje
    FROM politica_reembolso
   WHERE vigente_hasta IS NULL AND minutos_minimos <= p_minutos_restantes
   ORDER BY minutos_minimos DESC
   LIMIT 1
$$;

-- ---------------------------------------------------------------------
-- Vistas de consulta (RN-CON-04, 02 §2 indicadores derivados)
-- ---------------------------------------------------------------------

-- Sillas libres, agotado y venta abierta por viaje.
-- Una silla 'reservada' cuya reserva ya vencio (y sin pago pendiente vigente) cuenta como libre (RN-RES-09, 02 §3).
CREATE OR REPLACE VIEW vw_viaje_disponibilidad AS
SELECT v.id                 AS viaje_id,
       v.ruta_id,
       v.bus_id,
       v.conductor_id,
       v.estado,
       v.salida_programada,
       v.llegada_estimada,
       count(sv.id)         AS sillas_total,
       count(sv.id) FILTER (WHERE sv.estado = 'disponible' OR ve.vencida) AS sillas_libres,
       (count(sv.id) FILTER (WHERE sv.estado = 'disponible' OR ve.vencida) = 0) AS agotado,
       (v.estado = 'programado'
         AND v.salida_programada > now() + make_interval(mins => fn_parametro_entero('venta_cierre_antes_min', 30))
         AND v.salida_programada <= now() + make_interval(days => fn_parametro_entero('venta_anticipacion_max_dias', 7))
       ) AS venta_abierta
  FROM viaje v
  JOIN silla_viaje sv ON sv.viaje_id = v.id
  LEFT JOIN LATERAL (
    SELECT true AS vencida
      FROM detalle_reserva d
      JOIN reserva r ON r.id = d.reserva_id
     WHERE d.silla_viaje_id = sv.id AND d.activo
       AND r.estado = 'activa' AND r.fecha_expiracion < now()
       AND NOT EXISTS (SELECT 1 FROM pago p
                        WHERE p.compra_id = r.compra_id AND p.estado = 'pendiente' AND p.fecha_expiracion > now())
     LIMIT 1
  ) ve ON sv.estado = 'reservada'
 GROUP BY v.id;

-- ---------------------------------------------------------------------
-- Vistas de reportes (RN-REP-02, RN-REP-03). El acceso solo del administrador lo controla el servicio (RN-REP-01).
-- ---------------------------------------------------------------------

-- Ocupacion por viaje: tiquetes vigentes / sillas del viaje.
CREATE OR REPLACE VIEW vw_ocupacion_viaje AS
SELECT v.id AS viaje_id,
       v.ruta_id,
       v.estado,
       v.salida_programada,
       s.sillas_total,
       t.tiquetes_vigentes,
       CASE WHEN s.sillas_total = 0 THEN 0
            ELSE round(100.0 * t.tiquetes_vigentes / s.sillas_total, 2) END AS ocupacion_pct
  FROM viaje v
  CROSS JOIN LATERAL (SELECT count(*) AS sillas_total FROM silla_viaje sv WHERE sv.viaje_id = v.id) s
  CROSS JOIN LATERAL (SELECT count(*) AS tiquetes_vigentes FROM tiquete q
                       WHERE q.viaje_id = v.id AND q.estado IN ('emitido','abordado','no_presentado')) t;

-- Puntualidad: retraso en minutos (02 §2). Salida real si ya salio; si no, ahora menos la programada cuando ya paso la hora.
CREATE OR REPLACE VIEW vw_puntualidad_viaje AS
SELECT v.id AS viaje_id,
       v.ruta_id,
       v.estado,
       v.salida_programada,
       v.salida_real,
       CASE
         WHEN v.salida_real IS NOT NULL
           THEN floor(extract(epoch FROM (v.salida_real - v.salida_programada)) / 60)::integer
         WHEN v.estado = 'programado' AND now() > v.salida_programada
           THEN floor(extract(epoch FROM (now() - v.salida_programada)) / 60)::integer
         ELSE NULL
       END AS retraso_min
  FROM viaje v
 WHERE v.estado <> 'cancelado';

-- Ingresos por pago aprobado, descontando los reembolsos aprobados de ese mismo pago (RN-REP-03). COP.
CREATE OR REPLACE VIEW vw_ingresos_pago AS
SELECT p.id                                   AS pago_id,
       c.id                                   AS compra_id,
       c.viaje_id,
       v.ruta_id,
       p.fecha_pago,
       p.monto_pasarela                       AS cobrado,
       COALESCE(r.reembolsado, 0)             AS reembolsado,
       p.monto_pasarela - COALESCE(r.reembolsado, 0) AS ingreso_neto
  FROM pago p
  JOIN compra c ON c.id = p.compra_id
  JOIN viaje v ON v.id = c.viaje_id
  LEFT JOIN LATERAL (SELECT sum(valor) AS reembolsado FROM reembolso
                      WHERE pago_id = p.id AND estado = 'aprobado') r ON true
 WHERE p.estado = 'aprobado';

-- Ventas por ruta y dia (fecha de calendario en Colombia), sobre tiquetes emitidos.
CREATE OR REPLACE VIEW vw_ventas_ruta_dia AS
SELECT v.ruta_id,
       (t.creado_en AT TIME ZONE 'America/Bogota')::date AS fecha,
       count(*)      AS tiquetes_emitidos,
       sum(t.precio) AS valor_bruto
  FROM tiquete t
  JOIN viaje v ON v.id = t.viaje_id
 GROUP BY v.ruta_id, (t.creado_en AT TIME ZONE 'America/Bogota')::date;

-- Cancelaciones y reembolsos asociados.
CREATE OR REPLACE VIEW vw_cancelaciones_reembolsos AS
SELECT c.id AS cancelacion_id,
       c.tiquete_id,
       t.viaje_id,
       c.origen,
       c.regla_aplicada,
       c.minutos_antelacion,
       c.porcentaje_reembolso,
       c.valor_reembolso,
       c.creado_en AS cancelada_en,
       r.id        AS reembolso_id,
       r.estado    AS reembolso_estado,
       r.motivo    AS reembolso_motivo
  FROM cancelacion c
  JOIN tiquete t ON t.id = c.tiquete_id
  LEFT JOIN reembolso r ON r.cancelacion_id = c.id;

-- Alerta de vencimiento (RN-FLO-09, PAR-17): ultimo documento de cada tipo por bus activo y licencias de
-- conductores activos que vencen dentro de PAR-17 dias (dias_restantes negativo = ya vencido).
CREATE OR REPLACE VIEW vw_documentos_por_vencer AS
WITH hoy AS (
  SELECT (now() AT TIME ZONE 'America/Bogota')::date AS d
),
ultimo AS (
  SELECT DISTINCT ON (db.bus_id, db.tipo) db.bus_id, db.tipo, db.fecha_vencimiento
    FROM documento_bus db
   ORDER BY db.bus_id, db.tipo, db.fecha_vencimiento DESC
)
SELECT 'bus'::text AS origen, b.id AS entidad_id, b.placa::text AS referencia,
       u.tipo::text AS documento, u.fecha_vencimiento, (u.fecha_vencimiento - hoy.d) AS dias_restantes
  FROM ultimo u
  JOIN bus b ON b.id = u.bus_id
  CROSS JOIN hoy
 WHERE b.estado = 'activo'
   AND (u.fecha_vencimiento - hoy.d) <= fn_parametro_entero('documentos_alerta_dias', 30)
UNION ALL
SELECT 'conductor'::text, c.id, c.nombre::text, 'licencia'::text,
       c.vencimiento_licencia, (c.vencimiento_licencia - hoy.d)
  FROM conductor c
  CROSS JOIN hoy
 WHERE c.estado = 'activo'
   AND (c.vencimiento_licencia - hoy.d) <= fn_parametro_entero('documentos_alerta_dias', 30);

-- ---------------------------------------------------------------------
-- Conciliacion (05 §10). Cada codigo debe devolver CERO filas.
-- Si hay filas, el proceso de conciliacion alerta al administrador y deja registro en auditoria.
-- ---------------------------------------------------------------------

CREATE OR REPLACE VIEW vw_conciliacion AS
-- C1. Reservas vencidas que el proceso de expiracion no cerro (retraso del proceso).
SELECT 'C1'::text AS codigo, 'reserva'::text AS entidad, r.id AS entidad_id,
       'reserva activa vencida el ' || r.fecha_expiracion AS detalle
  FROM reserva r
 WHERE r.estado = 'activa'
   AND r.fecha_expiracion < now() - make_interval(mins => fn_parametro_entero('pago_gracia_min', 10) + 5)
UNION ALL
-- C2. Pagos pendientes vencidos sin respuesta definitiva de la pasarela (RN-PAG-12).
SELECT 'C2', 'pago', p.id, 'pago pendiente vencido el ' || p.fecha_expiracion
  FROM pago p
 WHERE p.estado = 'pendiente' AND p.fecha_expiracion < now() - interval '5 minutes'
UNION ALL
-- C3. Pagos aprobados sin compra pagada y sin reembolso: dinero cobrado sin servicio.
SELECT 'C3', 'pago', p.id, 'pago aprobado con compra ' || c.estado || ' y sin reembolso'
  FROM pago p
  JOIN compra c ON c.id = p.compra_id
 WHERE p.estado = 'aprobado'
   AND c.estado IN ('pendiente','expirada','abandonada')
   AND NOT EXISTS (SELECT 1 FROM reembolso r WHERE r.pago_id = p.id AND r.estado <> 'anulado')
UNION ALL
-- C4. Viajes en curso mucho despues de su llegada estimada.
SELECT 'C4', 'viaje', v.id, 'viaje en curso desde mucho antes de la llegada estimada'
  FROM viaje v
 WHERE v.estado = 'en_curso' AND v.llegada_estimada < now() - interval '12 hours'
UNION ALL
-- C5. Viajes cuyas sillas no coinciden con las del bus (RN-VIA-11).
SELECT 'C5', 'viaje', v.id, 'las sillas del viaje no coinciden con las del bus'
  FROM viaje v
 WHERE (SELECT count(*) FROM silla s WHERE s.bus_id = v.bus_id)
    <> (SELECT count(*) FROM silla_viaje sv WHERE sv.viaje_id = v.id)
UNION ALL
-- C6. Reembolsos abiertos hace mas de una hora.
SELECT 'C6', 'reembolso', r.id, 'reembolso ' || r.estado || ' desde ' || r.creado_en
  FROM reembolso r
 WHERE r.estado IN ('pendiente','fallido','en_revision') AND r.creado_en < now() - interval '1 hour'
UNION ALL
-- C7. Espejo de sillas (INV-01, INV-02). Con los ctrg_*_espejo activos debe estar siempre vacia.
SELECT 'C7', 'silla_viaje', sv.id, 'silla ' || sv.estado || ' y deberia estar ' || e.esperado
  FROM silla_viaje sv
  CROSS JOIN LATERAL (
    SELECT CASE
             WHEN EXISTS (SELECT 1 FROM tiquete t WHERE t.silla_viaje_id = sv.id
                           AND t.estado IN ('emitido','abordado','no_presentado')) THEN 'ocupada'
             WHEN EXISTS (SELECT 1 FROM detalle_reserva d WHERE d.silla_viaje_id = sv.id AND d.activo) THEN 'reservada'
             ELSE 'disponible'
           END AS esperado
  ) e
 WHERE sv.estado <> e.esperado
UNION ALL
-- C8. Pagos en revision por duplicado (la compra ya tiene otro pago aprobado) sin su reembolso (RN-PAG-14).
SELECT 'C8', 'pago', p.id, 'pago duplicado en revision sin reembolso pago_duplicado'
  FROM pago p
 WHERE p.estado = 'en_revision'
   AND EXISTS (SELECT 1 FROM pago a WHERE a.compra_id = p.compra_id AND a.estado = 'aprobado' AND a.id <> p.id)
   AND NOT EXISTS (SELECT 1 FROM reembolso r
                    WHERE r.pago_id = p.id AND r.motivo = 'pago_duplicado' AND r.estado <> 'anulado');

-- ---------------------------------------------------------------------
-- Permisos (05 §6.10, RN-DAT-03): el backend se conecta con el rol de aplicacion trans_inter_app,
-- que solo lee, inserta y actualiza. Nunca borra ni trunca, y no actualiza auditoria.
-- El rol NO se crea aqui (es un objeto del cluster y su clave no debe vivir en el repositorio).
-- Crealo aparte, por ejemplo:  CREATE ROLE trans_inter_app LOGIN PASSWORD '<definir fuera del repo>';
-- y vuelve a ejecutar este bloque, o ejecuta los GRANT a mano.
-- ---------------------------------------------------------------------

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trans_inter_app') THEN
    GRANT USAGE ON SCHEMA public TO trans_inter_app;
    GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO trans_inter_app;
    GRANT DELETE ON parada_ruta TO trans_inter_app;
    REVOKE UPDATE ON auditoria FROM trans_inter_app;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO trans_inter_app;
  ELSE
    RAISE NOTICE 'El rol trans_inter_app no existe: se omiten los permisos (RN-DAT-03). Crealo y repite este bloque.';
  END IF;
END $$;
