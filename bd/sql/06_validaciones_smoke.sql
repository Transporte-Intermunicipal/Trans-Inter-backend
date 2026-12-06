-- =====================================================================
-- Trans-Inter · 06_validaciones_smoke.sql
-- Verificacion del esquema: comprueba que las restricciones CHECK, unicidades,
-- llaves foraneas, no-solapamiento, triggers y reglas principales
--   * RECHAZAN datos invalidos (con el SQLSTATE esperado), y
--   * ACEPTAN flujos validos (E1..E10 de docs/02-maquinas-de-estado.md).
--
-- USO (despues de 00_instalar_todo.sql):
--   psql -d trans_inter -f 06_validaciones_smoke.sql
--
-- NO deja datos: todo corre dentro de una transaccion que termina en ROLLBACK,
-- y cada prueba corre ademas en su propia sub-transaccion. Si alguna prueba
-- falla, el script imprime el detalle y termina con error (codigo de salida != 0).
--
-- Requiere las semillas de 05 (parametros y politica de reembolso).
-- Los escenarios de concurrencia (C-01..C-10 de docs/05 §12.4) necesitan varias
-- conexiones simultaneas y no caben en un script SQL: se cubren en tests/db/ del backend.
-- =====================================================================

\set ON_ERROR_STOP on
\encoding UTF8
\echo '>> Trans-Inter: validaciones smoke...'

BEGIN;
SET LOCAL timezone = 'UTC';
-- Las funciones auxiliares viven en un esquema propio que se crea dentro de la transaccion y
-- desaparece con el ROLLBACK. (No se usa pg_temp: PostgreSQL no resuelve funciones de pg_temp sin calificar.)
CREATE SCHEMA smoke_tmp;
SET LOCAL search_path = smoke_tmp, public;

-- ---------------------------------------------------------------------
-- Infraestructura de pruebas (esquema smoke_tmp y tablas temporales)
-- ---------------------------------------------------------------------

CREATE TEMP TABLE smoke_resultado (
  n         serial PRIMARY KEY,
  nombre    text    NOT NULL,
  esperado  text    NOT NULL,
  obtenido  text    NOT NULL,
  detalle   text,
  ok        boolean NOT NULL
);
CREATE TEMP TABLE fx_ids (k text PRIMARY KEY, id bigint NOT NULL);

CREATE FUNCTION reg(p_k text, p_id bigint) RETURNS void LANGUAGE sql AS $$
  INSERT INTO fx_ids (k, id) VALUES (p_k, p_id)
$$;

-- Devuelve el id de un registro de fixture por su clave (falla si no existe).
CREATE FUNCTION fx(p_k text) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE v bigint;
BEGIN
  SELECT id INTO v FROM fx_ids WHERE k = p_k;
  IF v IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'TI997', MESSAGE = 'fixture desconocida: ' || p_k;
  END IF;
  RETURN v;
END $$;

-- t(): ejecuta p_sql y compara el SQLSTATE obtenido con el esperado ('OK' = debe tener exito).
-- p_esperado puede ser una lista separada por | cuando el codigo depende de la version de PostgreSQL.
-- Tras la sentencia fuerza las comprobaciones diferidas (equivale a hacer COMMIT) y
-- revierte todo con una excepcion centinela (TI999) para que cada prueba sea independiente.
CREATE FUNCTION t(p_nombre text, p_sql text, p_esperado text DEFAULT 'OK') RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  v_cod text;
  v_msg text;
BEGIN
  BEGIN
    EXECUTE p_sql;
    SET CONSTRAINTS ALL IMMEDIATE;
    RAISE EXCEPTION USING ERRCODE = 'TI999', MESSAGE = 'sin error';
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS v_cod = RETURNED_SQLSTATE, v_msg = MESSAGE_TEXT;
  END;
  IF v_cod = 'TI999' THEN
    v_cod := 'OK';
    v_msg := NULL;
  END IF;
  INSERT INTO smoke_resultado (nombre, esperado, obtenido, detalle, ok)
  VALUES (p_nombre, p_esperado, v_cod, v_msg, v_cod = ANY (string_to_array(p_esperado, '|')));
END $$;

-- a(): ejecuta p_setup (opcional) y luego p_consulta, que debe devolver TRUE. Revierte todo.
CREATE FUNCTION a(p_nombre text, p_setup text, p_consulta text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  v_ok boolean;
  v_cod text;
  v_msg text;
  v_res text;
BEGIN
  BEGIN
    IF p_setup IS NOT NULL THEN
      EXECUTE p_setup;
    END IF;
    EXECUTE p_consulta INTO v_ok;
    RAISE EXCEPTION USING ERRCODE = 'TI998', MESSAGE = COALESCE(v_ok::text, 'null');
  EXCEPTION WHEN OTHERS THEN
    GET STACKED DIAGNOSTICS v_cod = RETURNED_SQLSTATE, v_msg = MESSAGE_TEXT;
    IF v_cod = 'TI998' THEN
      v_res := v_msg;
    ELSE
      v_res := 'error ' || v_cod;
    END IF;
  END;
  INSERT INTO smoke_resultado (nombre, esperado, obtenido, detalle, ok)
  VALUES (p_nombre, 'true', v_res, CASE WHEN v_cod = 'TI998' THEN NULL ELSE v_msg END, v_res = 'true');
END $$;

-- ---------------------------------------------------------------------
-- Constructores de datos validos (cumplen todas las comprobaciones diferidas)
-- ---------------------------------------------------------------------

CREATE FUNCTION mk_viaje(k text, p_ruta text, p_bus text, p_conductor text,
                                 p_salida timestamptz, p_duracion interval DEFAULT interval '9 hours')
RETURNS void LANGUAGE plpgsql AS $$
DECLARE v bigint;
BEGIN
  INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, creado_por_id)
  VALUES (fx(p_ruta), fx(p_bus), fx(p_conductor), p_salida, p_salida + p_duracion,
          p_salida + p_duracion + interval '30 minutes', fx('adm'))
  RETURNING id INTO v;
  PERFORM reg(k, v);
END $$;

-- Compra pendiente + reserva activa (sin detalles todavia).
CREATE FUNCTION mk_reserva(k text, p_usuario text, p_viaje text, p_total numeric)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE c bigint; r bigint;
BEGIN
  INSERT INTO compra (usuario_id, viaje_id, total) VALUES (fx(p_usuario), fx(p_viaje), p_total) RETURNING id INTO c;
  INSERT INTO reserva (compra_id, fecha_expiracion) VALUES (c, now() + interval '10 minutes') RETURNING id INTO r;
  PERFORM reg('c_' || k, c);
  PERFORM reg('r_' || k, r);
END $$;

-- Agrega un pasajero a una reserva activa y marca su silla como reservada.
CREATE FUNCTION mk_detalle(p_reserva text, p_silla text, p_doc text, p_precio numeric)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento,
                               pasajero_numero_documento, precio)
  VALUES (fx(p_reserva), fx(p_silla), 'Pasajero ' || p_doc, 'CC', p_doc, p_precio);
  UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx(p_silla);
END $$;

-- Reserva con n pasajeros en las sillas p_prefijo1..p_prefijoN (E1 con varios pasajeros).
CREATE FUNCTION mk_reserva_n(k text, p_usuario text, p_viaje text, p_prefijo text, n integer)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE i integer;
BEGIN
  PERFORM mk_reserva(k, p_usuario, p_viaje, 50000 * n);
  FOR i IN 1..n LOOP
    PERFORM mk_detalle('r_' || k, p_prefijo || i, 'N' || k || i, 50000);
  END LOOP;
END $$;

-- Flujo completo E1 + E2: compra pagada con un tiquete emitido (registra c_k, r_k, p_k, t_k).
CREATE FUNCTION mk_compra_pagada(k text, p_usuario text, p_viaje text, p_silla text, p_doc text, p_precio numeric)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE c bigint; r bigint; p bigint; q bigint;
BEGIN
  INSERT INTO compra (usuario_id, viaje_id, total) VALUES (fx(p_usuario), fx(p_viaje), p_precio) RETURNING id INTO c;
  INSERT INTO reserva (compra_id, fecha_expiracion) VALUES (c, now() + interval '10 minutes') RETURNING id INTO r;
  INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento,
                               pasajero_numero_documento, precio)
  VALUES (r, fx(p_silla), 'Pasajero ' || k, 'CC', p_doc, p_precio);
  UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx(p_silla);
  INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
  VALUES (c, 'REF-SMK-' || k, 'tarjeta', p_precio, 1, now() + interval '10 minutes') RETURNING id INTO p;
  UPDATE pago SET estado = 'aprobado', monto_pasarela = p_precio, fecha_pago = now() WHERE id = p;
  UPDATE reserva SET estado = 'confirmada', cerrada_en = now() WHERE id = r;
  UPDATE compra SET estado = 'pagada', pagada_en = now() WHERE id = c;
  UPDATE silla_viaje SET estado = 'ocupada' WHERE id = fx(p_silla);
  INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento,
                       pasajero_numero_documento, precio)
  VALUES (c, fx(p_viaje), fx(p_silla), 'TQ-SMK-' || k, 'Pasajero ' || k, 'CC', p_doc, p_precio)
  RETURNING id INTO q;
  PERFORM reg('c_' || k, c);
  PERFORM reg('r_' || k, r);
  PERFORM reg('p_' || k, p);
  PERFORM reg('t_' || k, q);
END $$;

-- Cancelacion de un tiquete (solo inserta la fila de cancelacion; el resto del evento E5/E6 lo hace la prueba).
CREATE FUNCTION mk_cancelacion(p_tiquete text, p_origen text, p_regla text, p_pct numeric, p_valor numeric)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE v bigint;
BEGIN
  INSERT INTO cancelacion (tiquete_id, origen, regla_aplicada, solicitada_por_id, minutos_antelacion,
                           porcentaje_reembolso, valor_reembolso)
  VALUES (fx(p_tiquete), p_origen, p_regla,
          CASE WHEN p_origen = 'empresa' THEN fx('adm') ELSE fx('pas2') END,
          2880, p_pct, p_valor)
  RETURNING id INTO v;
  PERFORM reg('can_' || p_tiquete, v);
END $$;

-- ---------------------------------------------------------------------
-- Fixture base (estado S0):
--   v1 (bus b1, 4 sillas): sv1 y sv2 reservadas (compra pendiente A, pas1); sv3 ocupada (compra pagada B, pas2); sv4 libre.
--   v2 (bus b2, 2 sillas): w1, w2 libres.     v3 (bus b3, 8 sillas): u1..u8 libres.
-- ---------------------------------------------------------------------

DO $f$
DECLARE
  v bigint;
  k text;
  n integer;
BEGIN
  FOREACH k IN ARRAY ARRAY['adm','op','pas1','pas2'] LOOP
    INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, rol, estado, terminos_aceptados_en)
    VALUES ('CC', 'S-' || k, 'Smoke ' || k, k || '@smoke.test', '!sin-hash',
            CASE k WHEN 'adm' THEN 'administrador' WHEN 'op' THEN 'operador' ELSE 'pasajero' END,
            'activo', now())
    RETURNING id INTO v;
    PERFORM reg(k, v);
  END LOOP;

  FOREACH k IN ARRAY ARRAY['t1','t2','t3'] LOOP
    INSERT INTO terminal (nombre, ciudad, departamento, direccion)
    VALUES ('Terminal ' || k, 'Ciudad ' || k, 'Depto', 'Calle 1') RETURNING id INTO v;
    PERFORM reg(k, v);
  END LOOP;

  INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
  VALUES (fx('t1'), fx('t2'), 400.50, 540, 50000) RETURNING id INTO v;
  PERFORM reg('r1', v);
  INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
  VALUES (fx('t2'), fx('t1'), 400.50, 540, 50000) RETURNING id INTO v;
  PERFORM reg('r2', v);

  INSERT INTO bus (placa, modelo, terminal_actual_id) VALUES ('SMK001', 'Modelo X', fx('t1')) RETURNING id INTO v;
  PERFORM reg('b1', v);
  FOR n IN 1..4 LOOP INSERT INTO silla (bus_id, numero) VALUES (v, n::text); END LOOP;
  INSERT INTO bus (placa, modelo, terminal_actual_id) VALUES ('SMK002', 'Modelo X', fx('t2')) RETURNING id INTO v;
  PERFORM reg('b2', v);
  FOR n IN 1..2 LOOP INSERT INTO silla (bus_id, numero) VALUES (v, n::text); END LOOP;
  INSERT INTO bus (placa, modelo, terminal_actual_id) VALUES ('SMK003', 'Modelo X', fx('t1')) RETURNING id INTO v;
  PERFORM reg('b3', v);
  FOR n IN 1..8 LOOP INSERT INTO silla (bus_id, numero) VALUES (v, n::text); END LOOP;

  FOREACH k IN ARRAY ARRAY['c1','c2'] LOOP
    INSERT INTO conductor (tipo_documento, numero_documento, nombre, numero_licencia, categoria_licencia, vencimiento_licencia)
    VALUES ('CC', 'S-' || k, 'Conductor ' || k, 'LIC-' || k, 'C2', current_date + 365) RETURNING id INTO v;
    PERFORM reg(k, v);
  END LOOP;

  PERFORM mk_viaje('v1', 'r1', 'b1', 'c1', now() + interval '2 days');
  PERFORM mk_viaje('v2', 'r2', 'b2', 'c2', now() + interval '3 days');
  PERFORM mk_viaje('v3', 'r1', 'b3', 'c2', now() + interval '4 days');

  FOR n IN 1..4 LOOP
    INSERT INTO silla_viaje (viaje_id, silla_id)
    SELECT fx('v1'), s.id FROM silla s WHERE s.bus_id = fx('b1') AND s.numero = n::text RETURNING id INTO v;
    PERFORM reg('sv' || n, v);
  END LOOP;
  FOR n IN 1..2 LOOP
    INSERT INTO silla_viaje (viaje_id, silla_id)
    SELECT fx('v2'), s.id FROM silla s WHERE s.bus_id = fx('b2') AND s.numero = n::text RETURNING id INTO v;
    PERFORM reg('w' || n, v);
  END LOOP;
  FOR n IN 1..8 LOOP
    INSERT INTO silla_viaje (viaje_id, silla_id)
    SELECT fx('v3'), s.id FROM silla s WHERE s.bus_id = fx('b3') AND s.numero = n::text RETURNING id INTO v;
    PERFORM reg('u' || n, v);
  END LOOP;

  -- Compra A: pendiente, reserva activa con sv1 y sv2 (pas1).
  PERFORM mk_reserva('A', 'pas1', 'v1', 100000);
  PERFORM mk_detalle('r_A', 'sv1', '1001', 50000);
  PERFORM mk_detalle('r_A', 'sv2', '1002', 50000);

  -- Compra B: pagada con un tiquete emitido en sv3 (pas2).
  PERFORM mk_compra_pagada('B', 'pas2', 'v1', 'sv3', '2001', 50000);
END $f$;

-- La fixture debe ser un estado valido: se fuerzan las comprobaciones diferidas ahora.
SET CONSTRAINTS ALL IMMEDIATE;
SET CONSTRAINTS ALL DEFERRED;

-- =====================================================================
-- PRUEBAS
-- =====================================================================

-- ---------------------------------------------------------------------
-- ES: estructura y convenciones (RN-DAT-01..05)
-- ---------------------------------------------------------------------
DO $s$
BEGIN
  PERFORM a('ES-01 24 tablas (19 N1 + 5 N2)', NULL,
    $q$ SELECT count(*) = 24 FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name <> 'alembic_version' $q$);
  PERFORM a('ES-02 sin ENUM nativos (RN-DAT-05)', NULL,
    $q$ SELECT count(*) = 0 FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
         WHERE t.typtype = 'e' AND n.nspname = 'public' $q$);
  PERFORM a('ES-03 todas las fechas son TIMESTAMPTZ (RN-DAT-01)', NULL,
    $q$ SELECT count(*) = 0 FROM information_schema.columns
         WHERE table_schema = 'public' AND data_type = 'timestamp without time zone' $q$);
  PERFORM a('ES-04 toda columna id es BIGINT identity', NULL,
    $q$ SELECT count(*) = 0 FROM information_schema.columns
         WHERE table_schema = 'public' AND column_name = 'id' AND (data_type <> 'bigint' OR is_identity <> 'YES') $q$);
  PERFORM a('ES-05 toda FK es ON DELETE RESTRICT (RN-DAT-03)', NULL,
    $q$ SELECT count(*) = 0 FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
         WHERE c.contype = 'f' AND n.nspname = 'public' AND c.confdeltype <> 'r' $q$);
  PERFORM a('ES-06 creado_en y actualizado_en en toda tabla salvo auditoria (RN-DAT-04)', NULL,
    $q$ SELECT count(*) = 0 FROM information_schema.tables t
         WHERE t.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND t.table_name NOT IN ('auditoria', 'alembic_version')
           AND (NOT EXISTS (SELECT 1 FROM information_schema.columns c WHERE c.table_schema = 'public'
                              AND c.table_name = t.table_name AND c.column_name = 'creado_en')
             OR NOT EXISTS (SELECT 1 FROM information_schema.columns c WHERE c.table_schema = 'public'
                              AND c.table_name = t.table_name AND c.column_name = 'actualizado_en')) $q$);
  PERFORM a('ES-07 auditoria no tiene actualizado_en (solo insercion)', NULL,
    $q$ SELECT count(*) = 0 FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = 'auditoria' AND column_name = 'actualizado_en' $q$);
  PERFORM a('ES-08 el dinero es NUMERIC(12,2) (RN-DAT-02)', NULL,
    $q$ SELECT count(*) = 0 FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name <> 'parametro_sistema'
           AND column_name IN ('precio','total','valor','monto_pasarela','valor_reembolso')
           AND NOT (data_type = 'numeric' AND numeric_precision = 12 AND numeric_scale = 2) $q$);
  PERFORM a('ES-09 extension btree_gist instalada', NULL,
    $q$ SELECT count(*) = 1 FROM pg_extension WHERE extname = 'btree_gist' $q$);
  PERFORM a('ES-10 existen las dos restricciones de exclusion de viaje (RN-VIA-03)', NULL,
    $q$ SELECT count(*) = 2 FROM pg_constraint WHERE contype = 'x'
         AND conname IN ('ex_viaje_bus_sin_cruce','ex_viaje_conductor_sin_cruce') $q$);
END $s$;

-- ---------------------------------------------------------------------
-- D: unicidades parciales, exclusion y llaves compuestas (05 §12.1)
-- ---------------------------------------------------------------------
DO $s$
BEGIN
  PERFORM t('D-01 dos detalles activos sobre la misma silla (RN-SIL-01)',
    $q$ SELECT mk_reserva('x','pas2','v1',50000);
        INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('r_x'), fx('sv1'), 'X', 'CC', '9001', 50000) $q$, '23505');
  PERFORM t('D-02 detalle inactivo sobre una silla ya reservada: permitido',
    $q$ INSERT INTO compra (usuario_id, viaje_id, total, estado) VALUES (fx('pas2'), fx('v1'), 50000, 'expirada');
        INSERT INTO reserva (compra_id, fecha_expiracion, estado, cerrada_en)
          SELECT max(id), now(), 'expirada', now() FROM compra;
        INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio, activo)
          SELECT max(id), fx('sv1'), 'X', 'CC', '9002', 50000, false FROM reserva $q$);
  PERFORM t('D-03 dos tiquetes vigentes sobre la misma silla (RN-SIL-01)',
    $q$ INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('c_B'), fx('v1'), fx('sv3'), 'TQ-D03', 'X', 'CC', '9003', 50000) $q$, '23505');
  PERFORM t('D-04 tiquete cancelado y otro vigente sobre la misma silla: permitido',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('c_B'), fx('v1'), fx('sv3'), 'TQ-D04', 'Pasajero B2', 'CC', '2001', 50000);
        UPDATE compra SET estado = 'parcialmente_cancelada' WHERE id = fx('c_B') $q$);
  PERFORM t('D-05 mismo documento, dos tiquetes vigentes en el mismo viaje (RN-RES-04)',
    $q$ INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('c_B'), fx('v1'), fx('sv4'), 'TQ-D05', 'Dup', 'CC', '2001', 50000) $q$, '23505');
  PERFORM t('D-06 mismo documento en otro viaje: permitido',
    $q$ SELECT mk_compra_pagada('y', 'pas1', 'v2', 'w1', '2001', 50000) $q$);
  PERFORM t('D-07 dos pagos aprobados en la misma compra (RN-PAG-09)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, monto_pasarela, estado, numero_intento, fecha_expiracion, fecha_pago)
        VALUES (fx('c_B'), 'REF-D07', 'pse', 50000, 50000, 'aprobado', 2, now() + interval '10 minutes', now()) $q$, '23505');
  PERFORM t('D-08 dos pagos pendientes en la misma compra (RN-PAG-12)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-D08A', 'pse', 100000, 1, now() + interval '10 minutes');
        INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-D08B', 'pse', 100000, 2, now() + interval '10 minutes') $q$, '23505');
  PERFORM t('D-09 dos rutas activas con el mismo origen y destino (RN-RUT-05)',
    $q$ INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
        VALUES (fx('t1'), fx('t2'), 100, 60, 10000) $q$, '23505');
  PERFORM t('D-10 ruta inactiva con el mismo origen y destino: permitida',
    $q$ INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio, estado)
        VALUES (fx('t1'), fx('t2'), 100, 60, 10000, 'inactiva') $q$);
  PERFORM t('D-11 cruce de horario del mismo bus (RN-VIA-03)',
    $q$ SELECT mk_viaje('x', 'r1', 'b1', 'c2', now() + interval '2 days 1 hour') $q$, '23P01');
  PERFORM t('D-11b cruce de horario del mismo conductor (RN-VIA-03)',
    $q$ SELECT mk_viaje('x', 'r1', 'b2', 'c1', now() + interval '2 days 1 hour') $q$, '23P01');
  PERFORM t('D-12 viaje que sale exactamente en bloqueo_hasta del anterior: permitido (H10)',
    $q$ SELECT mk_viaje('x', 'r1', 'b1', 'c2', now() + interval '2 days 9 hours 30 minutes') $q$);
  PERFORM t('D-12b un minuto antes de bloqueo_hasta: rechazado (H10)',
    $q$ SELECT mk_viaje('x', 'r1', 'b1', 'c2', now() + interval '2 days 9 hours 29 minutes') $q$, '23P01');
  PERFORM t('D-13 viaje cancelado no cuenta para el cruce',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta,
                           estado, creado_por_id, motivo_cancelacion, cancelado_por_id, cancelado_en)
        VALUES (fx('r1'), fx('b1'), fx('c1'), now() + interval '2 days 1 hour', now() + interval '2 days 10 hours',
                now() + interval '2 days 10 hours 30 minutes', 'cancelado', fx('adm'), 'prueba', fx('adm'), now()) $q$);
  PERFORM t('D-14 dos viajes en curso del mismo conductor (INV-10)',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, estado, creado_por_id, salida_real)
        VALUES (fx('r2'), fx('b2'), fx('c1'), now() - interval '3 days', now() - interval '3 days' + interval '9 hours',
                now() - interval '3 days' + interval '9 hours 30 minutes', 'en_curso', fx('adm'), now() - interval '3 days');
        UPDATE viaje SET estado = 'en_curso', salida_real = now() WHERE id = fx('v1') $q$, '23505');
  PERFORM t('D-14b dos viajes en curso del mismo bus (INV-10)',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, estado, creado_por_id, salida_real)
        VALUES (fx('r1'), fx('b1'), fx('c2'), now() - interval '3 days', now() - interval '3 days' + interval '9 hours',
                now() - interval '3 days' + interval '9 hours 30 minutes', 'en_curso', fx('adm'), now() - interval '3 days');
        UPDATE viaje SET estado = 'en_curso', salida_real = now() WHERE id = fx('v1') $q$, '23505');
  PERFORM t('D-15 dos filas vigentes de politica con los mismos minutos (RN-DAT-08)',
    $q$ INSERT INTO politica_reembolso (minutos_minimos, porcentaje) VALUES (1440, 90) $q$, '23505');
  PERFORM t('D-16 precio de ruta con decimales (H12)',
    $q$ INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
        VALUES (fx('t2'), fx('t3'), 100, 60, 50000.50) $q$, '23514');
  PERFORM t('D-17 tiquete cuyo viaje no es el de su compra (H11)',
    $q$ INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('c_B'), fx('v2'), fx('w2'), 'TQ-D17', 'X', 'CC', '9017', 50000) $q$, '23503');
  PERFORM t('D-17b tiquete con silla de otro viaje (FK compuesta viaje-silla)',
    $q$ INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('c_B'), fx('v1'), fx('w2'), 'TQ-D17B', 'X', 'CC', '9018', 50000) $q$, '23503');
  PERFORM t('D-18 total de compra con decimales (H12)',
    $q$ INSERT INTO compra (usuario_id, viaje_id, total) VALUES (fx('pas2'), fx('v1'), 100.50) $q$, '23514');
  PERFORM t('D-19 valor de pago con decimales (H12)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-D19', 'pse', 50000.50, 1, now() + interval '10 minutes') $q$, '23514');
END $s$;

-- ---------------------------------------------------------------------
-- CK: restricciones CHECK de fila y unicidades simples (04)
-- ---------------------------------------------------------------------
DO $s$
BEGIN
  PERFORM t('CK-01 usuario con correo sin formato valido',
    $q$ INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, estado, terminos_aceptados_en)
        VALUES ('CC', 'N1', 'n', 'sin-arroba', 'x', 'activo', now()) $q$, '23514');
  PERFORM t('CK-02 usuario con tipo de documento TI (solo CC, CE, PAS)',
    $q$ INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, estado, terminos_aceptados_en)
        VALUES ('TI', 'N2', 'n', 'n2@smoke.test', 'x', 'activo', now()) $q$, '23514');
  PERFORM t('CK-03 correo duplicado sin distinguir mayusculas (RN-CUE-03)',
    $q$ INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, estado, terminos_aceptados_en)
        VALUES ('CC', 'N3', 'n', 'PAS1@SMOKE.TEST', 'x', 'activo', now()) $q$, '23505');
  PERFORM t('CK-04 documento de usuario duplicado (RN-CUE-03)',
    $q$ INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, estado, terminos_aceptados_en)
        VALUES ('CC', 'S-pas1', 'n', 'n4@smoke.test', 'x', 'activo', now()) $q$, '23505');
  PERFORM t('CK-05 usuario con rol invalido',
    $q$ INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, rol, estado, terminos_aceptados_en)
        VALUES ('CC', 'N5', 'n', 'n5@smoke.test', 'x', 'superadmin', 'activo', now()) $q$, '23514');
  PERFORM t('CK-06 usuario con estado invalido',
    $q$ INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, estado, terminos_aceptados_en)
        VALUES ('CC', 'N6', 'n', 'n6@smoke.test', 'x', 'bloqueado', now()) $q$, '23514');
  PERFORM t('CK-07 usuario valido (control positivo)',
    $q$ INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, estado, terminos_aceptados_en)
        VALUES ('PAS', 'N7', 'n', 'n7@smoke.test', 'x', 'pendiente_verificacion', now()) $q$);
  PERFORM t('CK-08 token con tipo invalido',
    $q$ INSERT INTO token_usuario (usuario_id, tipo, token_hash, expira_en)
        VALUES (fx('pas1'), 'otro', 'h1', now() + interval '30 minutes') $q$, '23514');
  PERFORM t('CK-09 terminal duplicada en la misma ciudad (RN-RUT-01)',
    $q$ INSERT INTO terminal (nombre, ciudad, departamento, direccion) VALUES ('Terminal t1', 'Ciudad t1', 'D', 'C') $q$, '23505');
  PERFORM t('CK-10 ruta con el mismo origen y destino (RN-RUT-04)',
    $q$ INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
        VALUES (fx('t3'), fx('t3'), 100, 60, 10000) $q$, '23514');
  PERFORM t('CK-11 ruta con precio 0 (RN-RUT-06)',
    $q$ INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
        VALUES (fx('t2'), fx('t3'), 100, 60, 0) $q$, '23514');
  PERFORM t('CK-12 ruta con distancia 0 (RN-RUT-06)',
    $q$ INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
        VALUES (fx('t2'), fx('t3'), 0, 60, 10000) $q$, '23514');
  PERFORM t('CK-13 ruta con duracion 0 (RN-RUT-06)',
    $q$ INSERT INTO ruta (terminal_origen_id, terminal_destino_id, distancia_km, duracion_estimada_min, precio)
        VALUES (fx('t2'), fx('t3'), 100, 0, 10000) $q$, '23514');
  PERFORM t('CK-14 parada con orden repetido en la ruta (RN-RUT-15)',
    $q$ INSERT INTO parada_ruta (ruta_id, orden, tipo, nombre, minutos_desde_origen) VALUES (fx('r1'), 1, 'planilla', 'P1', 120);
        INSERT INTO parada_ruta (ruta_id, orden, tipo, nombre, minutos_desde_origen) VALUES (fx('r1'), 1, 'descanso', 'P2', 240) $q$, '23505');
  PERFORM t('CK-15 parada con tipo invalido',
    $q$ INSERT INTO parada_ruta (ruta_id, orden, tipo, nombre, minutos_desde_origen) VALUES (fx('r1'), 1, 'otra', 'P1', 120) $q$, '23514');
  PERFORM t('CK-16 parada con minutos 0',
    $q$ INSERT INTO parada_ruta (ruta_id, orden, tipo, nombre, minutos_desde_origen) VALUES (fx('r1'), 1, 'planilla', 'P1', 0) $q$, '23514');
  PERFORM t('CK-17 parada valida (control positivo)',
    $q$ INSERT INTO parada_ruta (ruta_id, orden, tipo, nombre, terminal_id, minutos_desde_origen)
        VALUES (fx('r1'), 1, 'planilla', 'P1', fx('t3'), 120) $q$);
  PERFORM t('CK-18 bus con placa en minusculas (RN-FLO-01)',
    $q$ INSERT INTO bus (placa, modelo, terminal_actual_id) VALUES ('abc123', 'M', fx('t1')) $q$, '23514');
  PERFORM t('CK-19 bus con placa repetida (RN-FLO-01)',
    $q$ INSERT INTO bus (placa, modelo, terminal_actual_id) VALUES ('SMK001', 'M', fx('t1')) $q$, '23505');
  PERFORM t('CK-20 silla con numero repetido en el bus (RN-FLO-02)',
    $q$ INSERT INTO silla (bus_id, numero) VALUES (fx('b1'), '1') $q$, '23505');
  PERFORM t('CK-21 conductor con tipo de documento TI (RN-FLO-06)',
    $q$ INSERT INTO conductor (tipo_documento, numero_documento, nombre, numero_licencia, categoria_licencia, vencimiento_licencia)
        VALUES ('TI', 'X1', 'n', 'L', 'C2', current_date + 30) $q$, '23514');
  PERFORM t('CK-22 conductor con documento repetido (RN-FLO-06)',
    $q$ INSERT INTO conductor (tipo_documento, numero_documento, nombre, numero_licencia, categoria_licencia, vencimiento_licencia)
        VALUES ('CC', 'S-c1', 'n', 'L', 'C2', current_date + 30) $q$, '23505');
  PERFORM t('CK-23 viaje con llegada estimada no posterior a la salida (RN-VIA-02)',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, creado_por_id)
        VALUES (fx('r1'), fx('b3'), fx('c1'), now() + interval '9 days', now() + interval '9 days', now() + interval '9 days 1 hour', fx('adm')) $q$, '23514');
  PERFORM t('CK-24 viaje con bloqueo_hasta anterior a la llegada estimada (RN-VIA-03)',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, creado_por_id)
        VALUES (fx('r1'), fx('b3'), fx('c1'), now() + interval '9 days', now() + interval '9 days 5 hours', now() + interval '9 days 4 hours', fx('adm')) $q$, '23514');
  PERFORM t('CK-25 viaje cancelado sin motivo (RN-CVE-01)',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, estado, creado_por_id)
        VALUES (fx('r1'), fx('b3'), fx('c1'), now() + interval '9 days', now() + interval '9 days 5 hours', now() + interval '9 days 6 hours', 'cancelado', fx('adm')) $q$, '23514');
  PERFORM t('CK-26 viaje en curso sin salida real (INV-08)',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, estado, creado_por_id)
        VALUES (fx('r1'), fx('b3'), fx('c1'), now() + interval '9 days', now() + interval '9 days 5 hours', now() + interval '9 days 6 hours', 'en_curso', fx('adm')) $q$, '23514');
  PERFORM t('CK-27 silla_viaje repetida para el mismo viaje y silla',
    $q$ INSERT INTO silla_viaje (viaje_id, silla_id) SELECT viaje_id, silla_id FROM silla_viaje WHERE id = fx('sv4') $q$, '23505');
  PERFORM t('CK-28 reserva liberada sin motivo de cierre (02 §4)',
    $q$ SELECT mk_reserva('x', 'pas2', 'v1', 50000);
        UPDATE reserva SET estado = 'liberada', cerrada_en = now() WHERE id = fx('r_x') $q$, '23514');
  PERFORM t('CK-29 reserva activa con cerrada_en',
    $q$ INSERT INTO compra (usuario_id, viaje_id, total) VALUES (fx('pas2'), fx('v1'), 50000);
        INSERT INTO reserva (compra_id, fecha_expiracion, cerrada_en) SELECT max(id), now(), now() FROM compra $q$, '23514');
  PERFORM t('CK-30 compra pagada sin pagada_en (H6)',
    $q$ INSERT INTO compra (usuario_id, viaje_id, total, estado) VALUES (fx('pas2'), fx('v1'), 50000, 'pagada') $q$, '23514');
  PERFORM t('CK-31 detalle con tipo de documento invalido (RN-RES-03)',
    $q$ SELECT mk_reserva('x', 'pas2', 'v1', 50000);
        INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('r_x'), fx('sv4'), 'X', 'XX', '1', 50000) $q$, '23514');
  PERFORM t('CK-32 detalle con tipo TI (menor de edad): permitido (RN-RES-03)',
    $q$ SELECT mk_reserva('x', 'pas2', 'v1', 50000);
        INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('r_x'), fx('sv4'), 'Menor', 'TI', '1', 50000);
        UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('sv4') $q$);
  PERFORM t('CK-33 tiquete con codigo repetido (RN-TIQ-01)',
    $q$ INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('c_B'), fx('v1'), fx('sv4'), 'TQ-SMK-B', 'X', 'CC', '7777', 50000) $q$, '23505');
  PERFORM t('CK-34 tiquete abordado sin abordado_en (RN-TIQ-04)',
    $q$ INSERT INTO tiquete (compra_id, viaje_id, silla_viaje_id, codigo, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio, estado)
        VALUES (fx('c_B'), fx('v1'), fx('sv4'), 'TQ-CK34', 'X', 'CC', '7778', 50000, 'abordado') $q$, '23514');
  PERFORM t('CK-35 cancelacion con porcentaje mayor a 100',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 150, 0) $q$, '23514');
  PERFORM t('CK-36 cancelacion de la empresa con regla estandar (INV-09)',
    $q$ SELECT mk_cancelacion('t_B', 'empresa', 'estandar', 100, 50000) $q$, '23514');
  PERFORM t('CK-37 regla reprogramacion con porcentaje distinto de 100 (RN-CVE-05)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'reprogramacion', 90, 45000) $q$, '23514');
  PERFORM t('CK-38 cancelacion con valor de reembolso decimal (RN-CAN-04)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000.50) $q$, '23514');
  PERFORM t('CK-39 cancelacion de un tiquete dos veces (RN-CAN-06)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000) $q$, '23505');
  PERFORM t('CK-40 pago aprobado sin monto_pasarela (RN-PAG-05)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, estado, numero_intento, fecha_expiracion, fecha_pago)
        VALUES (fx('c_A'), 'REF-CK40', 'pse', 100000, 'aprobado', 1, now() + interval '10 minutes', now()) $q$, '23514');
  PERFORM t('CK-41 pago con metodo invalido (RN-PAG-01)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-CK41', 'efectivo', 100000, 1, now() + interval '10 minutes') $q$, '23514');
  PERFORM t('CK-42 pago con referencia externa repetida (RN-PAG-02)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-SMK-B', 'pse', 100000, 1, now() + interval '10 minutes') $q$, '23505');
  PERFORM t('CK-43 pago con numero de intento 0',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-CK43', 'pse', 100000, 0, now() + interval '10 minutes') $q$, '23514');
  PERFORM t('CK-44 reembolso con motivo invalido',
    $q$ INSERT INTO reembolso (pago_id, motivo, valor) VALUES (fx('p_B'), 'capricho', 1000) $q$, '23514');
  PERFORM t('CK-45 reembolso por cancelacion sin cancelacion_id',
    $q$ INSERT INTO reembolso (pago_id, motivo, valor) VALUES (fx('p_B'), 'cancelacion_usuario', 1000) $q$, '23514');
  PERFORM t('CK-46 reembolso con valor 0 (RN-CAN-07)',
    $q$ INSERT INTO reembolso (pago_id, motivo, valor) VALUES (fx('p_B'), 'pago_tardio', 0) $q$, '23514');
  PERFORM t('CK-47 parametro entero con valor no numerico',
    $q$ INSERT INTO parametro_sistema (clave, valor, tipo_dato, descripcion) VALUES ('prueba_x', 'abc', 'entero', 'x') $q$, '23514');
  PERFORM t('CK-48 parametro con valor NULL (sin definir, PAR-16): permitido',
    $q$ INSERT INTO parametro_sistema (clave, valor, tipo_dato, descripcion) VALUES ('prueba_y', NULL, 'decimal', 'y') $q$);
  PERFORM t('CK-49 politica con porcentaje mayor a 100',
    $q$ INSERT INTO politica_reembolso (minutos_minimos, porcentaje) VALUES (500, 120) $q$, '23514');
  PERFORM t('CK-50 auditoria de un usuario sin usuario_id',
    $q$ INSERT INTO auditoria (actor_tipo, entidad, entidad_id, accion) VALUES ('usuario', 'viaje', 1, 'x') $q$, '23514');
  PERFORM t('CK-51 auditoria del sistema con usuario_id',
    $q$ INSERT INTO auditoria (actor_tipo, usuario_id, entidad, entidad_id, accion) VALUES ('sistema', fx('adm'), 'viaje', 1, 'x') $q$, '23514');
  PERFORM t('CK-52 notificacion enviada sin enviada_en',
    $q$ INSERT INTO notificacion (tipo, destinatario, carga, estado) VALUES ('registro', 'a@b.test', '{}', 'enviada') $q$, '23514');
  PERFORM t('CK-53 notificacion con tipo invalido',
    $q$ INSERT INTO notificacion (tipo, destinatario, carga) VALUES ('spam', 'a@b.test', '{}') $q$, '23514');
  PERFORM t('CK-54 documento_bus con tipo invalido',
    $q$ INSERT INTO documento_bus (bus_id, tipo, numero, fecha_vencimiento) VALUES (fx('b1'), 'otro', '1', current_date + 30) $q$, '23514');
  PERFORM t('CK-55 reprogramacion con la misma salida (RN-CVE-05)',
    $q$ INSERT INTO reprogramacion_viaje (viaje_id, salida_anterior, salida_nueva, motivo, usuario_id)
        VALUES (fx('v2'), now(), now(), 'm', fx('adm')) $q$, '23514');
  PERFORM t('CK-56 sesion que vence antes de crearse',
    $q$ INSERT INTO sesion (usuario_id, refresh_token_hash, expira_en) VALUES (fx('pas1'), 'h', now() - interval '1 hour') $q$, '23514');
  -- ON DELETE RESTRICT: PostgreSQL <= 18 informa 23503 (foreign_key_violation); PostgreSQL 19 informa 23001 (restrict_violation).
  PERFORM t('CK-57 no se borra fisicamente una terminal con rutas (RN-DAT-03, FK RESTRICT)',
    $q$ DELETE FROM terminal WHERE id = fx('t1') $q$, '23503|23001');
  PERFORM t('CK-58 no se borra fisicamente un usuario con compras (RN-DAT-03, FK RESTRICT)',
    $q$ DELETE FROM usuario WHERE id = fx('pas1') $q$, '23503|23001');
  PERFORM t('CK-59 auditoria valida de un usuario y del sistema (control positivo)',
    $q$ INSERT INTO auditoria (actor_tipo, usuario_id, entidad, entidad_id, accion) VALUES ('usuario', fx('adm'), 'viaje', 1, 'crear');
        INSERT INTO auditoria (actor_tipo, entidad, entidad_id, accion, valores_nuevos) VALUES ('sistema', 'reserva', 1, 'expirar', '{"a":1}') $q$);
END $s$;

-- ---------------------------------------------------------------------
-- T: triggers inmediatos (05 §12.2)
-- ---------------------------------------------------------------------
DO $s$
BEGIN
  PERFORM t('T-02a viaje finalizado a programado (transicion inversa)',
    $q$ INSERT INTO viaje (ruta_id, bus_id, conductor_id, salida_programada, llegada_estimada, bloqueo_hasta, estado, creado_por_id, salida_real, llegada_real)
        VALUES (fx('r2'), fx('b2'), fx('c1'), now() - interval '10 days', now() - interval '10 days' + interval '9 hours',
                now() - interval '10 days' + interval '9 hours 30 minutes', 'finalizado', fx('adm'),
                now() - interval '10 days', now() - interval '10 days' + interval '9 hours');
        UPDATE viaje SET estado = 'programado' WHERE id = (SELECT max(id) FROM viaje) $q$, 'TI001');
  PERFORM t('T-02b viaje programado a finalizado (salta en_curso)',
    $q$ UPDATE viaje SET estado = 'finalizado', salida_real = now(), llegada_real = now() WHERE id = fx('v2') $q$, 'TI001');
  PERFORM t('T-02c viaje en_curso a programado (retroceso)',
    $q$ UPDATE viaje SET estado = 'en_curso', salida_real = now() WHERE id = fx('v2');
        UPDATE viaje SET estado = 'programado', salida_real = NULL WHERE id = fx('v2') $q$, 'TI001');
  PERFORM t('T-02d reserva confirmada a activa',
    $q$ UPDATE reserva SET estado = 'activa', cerrada_en = NULL WHERE id = fx('r_B') $q$, 'TI001');
  PERFORM t('T-02e compra pagada a pendiente',
    $q$ UPDATE compra SET estado = 'pendiente', pagada_en = NULL WHERE id = fx('c_B') $q$, 'TI001');
  PERFORM t('T-02f pago aprobado a rechazado',
    $q$ UPDATE pago SET estado = 'rechazado' WHERE id = fx('p_B') $q$, 'TI001');
  PERFORM t('T-02g silla ocupada a reservada',
    $q$ UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('sv3') $q$, 'TI001');
  PERFORM t('T-02h tiquete cancelado a emitido',
    $q$ UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        UPDATE tiquete SET estado = 'emitido' WHERE id = fx('t_B') $q$, 'TI001');
  PERFORM t('T-02i usuario inactivo a pendiente_verificacion',
    $q$ UPDATE usuario SET estado = 'inactivo' WHERE id = fx('pas1');
        UPDATE usuario SET estado = 'pendiente_verificacion' WHERE id = fx('pas1') $q$, 'TI001');
  PERFORM t('T-02j reembolso pendiente a aprobado (salta solicitado)',
    $q$ INSERT INTO reembolso (pago_id, motivo, valor) VALUES (fx('p_B'), 'pago_tardio', 1000);
        UPDATE reembolso SET estado = 'aprobado', fecha_solicitud = now(), fecha_resolucion = now() WHERE pago_id = fx('p_B') $q$, 'TI001');
  PERFORM t('T-03a precio de tiquete inmutable (RN-DAT-06)',
    $q$ UPDATE tiquete SET precio = 1000 WHERE id = fx('t_B') $q$, 'TI002');
  PERFORM t('T-03b codigo de tiquete inmutable',
    $q$ UPDATE tiquete SET codigo = 'OTRO' WHERE id = fx('t_B') $q$, 'TI002');
  PERFORM t('T-03c datos del pasajero inmutables tras la emision (RN-TIQ-06)',
    $q$ UPDATE tiquete SET pasajero_nombre = 'Otro' WHERE id = fx('t_B') $q$, 'TI002');
  PERFORM t('T-04a total de la compra inmutable (RN-RES-07)',
    $q$ UPDATE compra SET total = 1000 WHERE id = fx('c_B') $q$, 'TI002');
  PERFORM t('T-04b fecha_expiracion de la reserva inmutable',
    $q$ UPDATE reserva SET fecha_expiracion = now() + interval '1 day' WHERE id = fx('r_A') $q$, 'TI002');
  PERFORM t('T-04c valor del pago inmutable',
    $q$ UPDATE pago SET valor = 1000 WHERE id = fx('p_B') $q$, 'TI002');
  PERFORM t('T-04d precio del detalle inmutable',
    $q$ UPDATE detalle_reserva SET precio = 1000 WHERE id = (SELECT min(id) FROM detalle_reserva WHERE reserva_id = fx('r_A')) $q$, 'TI002');
  PERFORM t('T-04e cancelacion inmutable una vez creada (RN-CAN-03)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        UPDATE cancelacion SET porcentaje_reembolso = 50 WHERE id = fx('can_t_B') $q$, 'TI002');
  PERFORM t('T-05a insertar en auditoria: permitido (RN-AUD-02)',
    $q$ INSERT INTO auditoria (actor_tipo, entidad, entidad_id, accion) VALUES ('sistema', 'viaje', 1, 'x') $q$);
  PERFORM t('T-05b UPDATE sobre auditoria rechazado (RN-AUD-02)',
    $q$ INSERT INTO auditoria (actor_tipo, entidad, entidad_id, accion) VALUES ('sistema', 'viaje', 1, 'x');
        UPDATE auditoria SET accion = 'y' $q$, 'TI003');
  PERFORM t('T-05c DELETE sobre auditoria rechazado (RN-AUD-02)',
    $q$ INSERT INTO auditoria (actor_tipo, entidad, entidad_id, accion) VALUES ('sistema', 'viaje', 1, 'x');
        DELETE FROM auditoria $q$, 'TI003');
  PERFORM t('T-05d TRUNCATE sobre auditoria rechazado (RN-AUD-02)',
    $q$ TRUNCATE auditoria $q$, 'TI003');
  PERFORM a('T-06a actualizado_en se refresca en cada UPDATE (N1, RN-DAT-04)',
    $q$ UPDATE terminal SET actualizado_en = '2000-01-01', estado = 'inactiva' WHERE id = fx('t3') $q$,
    $q$ SELECT actualizado_en >= now() FROM terminal WHERE id = fx('t3') $q$);
  PERFORM a('T-06b actualizado_en se refresca en cada UPDATE (N2, RN-DAT-04)',
    $q$ INSERT INTO documento_bus (bus_id, tipo, numero, fecha_vencimiento) VALUES (fx('b1'), 'soat', 'S1', current_date + 200);
        UPDATE documento_bus SET actualizado_en = '2000-01-01', numero = 'S2' WHERE bus_id = fx('b1') $q$,
    $q$ SELECT actualizado_en >= now() FROM documento_bus WHERE bus_id = fx('b1') $q$);
  PERFORM t('T-07 cancelar un viaje con sillas reservadas (INV-05)',
    $q$ UPDATE viaje SET estado = 'cancelado', motivo_cancelacion = 'm', cancelado_por_id = fx('adm'), cancelado_en = now() WHERE id = fx('v1') $q$, 'TI005');
  PERFORM t('T-08 cancelar un viaje con tiquetes emitidos (INV-12)',
    $q$ SELECT mk_compra_pagada('z', 'pas1', 'v2', 'w1', '3001', 50000);
        UPDATE viaje SET estado = 'cancelado', motivo_cancelacion = 'm', cancelado_por_id = fx('adm'), cancelado_en = now() WHERE id = fx('v2') $q$, 'TI006');
  PERFORM t('T-09 reservar una silla de un viaje en curso (RN-SIL-06)',
    $q$ UPDATE viaje SET estado = 'en_curso', salida_real = now() WHERE id = fx('v2');
        UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('w2') $q$, 'TI007');
  PERFORM t('T-09b reservar una silla de un viaje cancelado (RN-SIL-06)',
    $q$ UPDATE viaje SET estado = 'cancelado', motivo_cancelacion = 'm', cancelado_por_id = fx('adm'), cancelado_en = now() WHERE id = fx('v2');
        UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('w2') $q$, 'TI007');
  PERFORM t('T-10 detalle con silla de otro viaje (INV-03)',
    $q$ INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('r_A'), fx('w1'), 'X', 'CC', '1', 50000) $q$, 'TI009');
  PERFORM t('T-10b detalle activo sobre una reserva que no esta activa (INV-13)',
    $q$ INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
        VALUES (fx('r_B'), fx('sv4'), 'X', 'CC', '1', 50000) $q$, 'TI008');
  PERFORM a('T-11 al salir de activa, los detalles de la reserva dejan de estar activos (INV-13)',
    $q$ UPDATE reserva SET estado = 'expirada', cerrada_en = now() WHERE id = fx('r_A') $q$,
    $q$ SELECT NOT EXISTS (SELECT 1 FROM detalle_reserva WHERE reserva_id = fx('r_A') AND activo) $q$);
  PERFORM t('T-12 abordar con el viaje en curso (INV-06, RN-TIQ-04)',
    $q$ UPDATE viaje SET estado = 'en_curso', salida_real = now() WHERE id = fx('v1');
        UPDATE tiquete SET estado = 'abordado', abordado_en = now(), abordado_por_id = fx('op') WHERE id = fx('t_B') $q$, 'TI015');
  PERFORM t('T-13 marcar no_presentado con el viaje programado (INV-06)',
    $q$ UPDATE tiquete SET estado = 'no_presentado' WHERE id = fx('t_B') $q$, 'TI015');
  PERFORM t('T-13b abordar con el viaje programado: permitido (RN-TIQ-04)',
    $q$ UPDATE tiquete SET estado = 'abordado', abordado_en = now(), abordado_por_id = fx('op') WHERE id = fx('t_B') $q$);
  PERFORM t('T-14 cancelacion con reembolso mayor al precio del tiquete (RN-CAN-04)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 60000) $q$, 'TI010');
  PERFORM t('T-15 reembolso de una cancelacion contra el pago de otra compra',
    $q$ SELECT mk_compra_pagada('z', 'pas1', 'v2', 'w1', '3001', 50000);
        SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_z'), fx('can_t_B'), 'cancelacion_usuario', 45000) $q$, 'TI012');
  PERFORM t('T-15b valor del reembolso distinto del de la cancelacion',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_B'), fx('can_t_B'), 'cancelacion_usuario', 40000) $q$, 'TI013');
  PERFORM t('T-16 reembolsos que superan lo cobrado (RN-CAN-11)',
    $q$ INSERT INTO reembolso (pago_id, motivo, valor) VALUES (fx('p_B'), 'pago_tardio', 50000);
        INSERT INTO reembolso (pago_id, motivo, valor) VALUES (fx('p_B'), 'monto_inconsistente', 1) $q$, 'TI014');
  PERFORM t('T-17 reembolso sobre un pago sin monto cobrado (RN-PAG-05)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-T17', 'pse', 100000, 1, now() + interval '10 minutes');
        INSERT INTO reembolso (pago_id, motivo, valor) VALUES ((SELECT max(id) FROM pago), 'pago_tardio', 1000) $q$, 'TI011');
  PERFORM t('T-18 reembolso pago_duplicado sobre un pago que no duplica a otro aprobado (RN-PAG-14)',
    $q$ INSERT INTO reembolso (pago_id, motivo, valor) VALUES (fx('p_B'), 'pago_duplicado', 1000) $q$, 'TI021');
END $s$;

-- ---------------------------------------------------------------------
-- DF: comprobaciones diferidas, evaluadas al "confirmar" (05 §12.3)
-- ---------------------------------------------------------------------
DO $s$
BEGIN
  PERFORM t('DF-01 silla ocupada sin tiquete vigente (INV-02)',
    $q$ UPDATE silla_viaje SET estado = 'ocupada' WHERE id = fx('sv1') $q$, 'TI004');
  PERFORM t('DF-02 tiquete vigente con la silla disponible (INV-01)',
    $q$ UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3') $q$, 'TI004');
  PERFORM t('DF-03 silla reservada sin detalle activo (INV-02)',
    $q$ UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('sv4') $q$, 'TI004');
  PERFORM t('DF-04 reserva sin detalles (RN-RES-03)',
    $q$ SELECT mk_reserva('x', 'pas2', 'v1', 50000) $q$, 'TI016');
  PERFORM t('DF-05 reserva con 6 pasajeros, maximo 5 (RN-RES-03, PAR-05)',
    $q$ SELECT mk_reserva_n('x', 'pas2', 'v3', 'u', 6) $q$, 'TI016');
  PERFORM t('DF-05b reserva con 5 pasajeros: permitida (PAR-05)',
    $q$ SELECT mk_reserva_n('x', 'pas2', 'v3', 'u', 5) $q$);
  PERFORM t('DF-06 reserva con 6 pasajeros tras subir el parametro a 6',
    $q$ UPDATE parametro_sistema SET valor = '6' WHERE clave = 'compra_max_pasajeros';
        SELECT mk_reserva_n('x', 'pas2', 'v3', 'u', 6) $q$);
  PERFORM t('DF-07 reserva confirmada con la compra pendiente (INV-04)',
    $q$ UPDATE reserva SET estado = 'confirmada', cerrada_en = now() WHERE id = fx('r_A') $q$, 'TI016');
  PERFORM t('DF-08 compra pagada sin tiquetes (INV-03)',
    $q$ UPDATE compra SET estado = 'pagada', pagada_en = now() WHERE id = fx('c_A') $q$, 'TI017');
  PERFORM t('DF-09 compra pagada cuyo unico tiquete esta cancelado (RN-RES-13)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3') $q$, 'TI017');
  PERFORM t('DF-10 tiquete cancelado sin fila de cancelacion (INV-09)',
    $q$ UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3');
        UPDATE compra SET estado = 'cancelada' WHERE id = fx('c_B') $q$, 'TI018');
  PERFORM t('DF-11 tiquete cancelado_por_empresa con cancelacion de origen usuario (INV-09)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        UPDATE tiquete SET estado = 'cancelado_por_empresa' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3');
        UPDATE compra SET estado = 'cancelada' WHERE id = fx('c_B') $q$, 'TI018');
  PERFORM t('DF-12 bus sin sillas (RN-FLO-02)',
    $q$ INSERT INTO bus (placa, modelo, terminal_actual_id) VALUES ('SMK099', 'M', fx('t1')) $q$, 'TI019');
  PERFORM t('DF-13 politica vigente sin el rango de 0 minutos (RN-DAT-08)',
    $q$ DELETE FROM politica_reembolso WHERE minutos_minimos = 0 AND vigente_hasta IS NULL $q$, 'TI020');
  PERFORM t('DF-14 cerrar la politica vigente y abrir una nueva en la misma transaccion: permitido',
    $q$ UPDATE politica_reembolso SET vigente_hasta = now() + interval '1 second' WHERE vigente_hasta IS NULL;
        INSERT INTO politica_reembolso (minutos_minimos, porcentaje) VALUES (1440, 80), (120, 40), (0, 0) $q$);
END $s$;

-- ---------------------------------------------------------------------
-- E: flujos validos de la maquina de estados (02 §11). Todos deben ser ACEPTADOS.
-- ---------------------------------------------------------------------
DO $s$
BEGIN
  PERFORM t('E1 reservar sillas (reserva + compra + detalle + silla reservada)',
    $q$ SELECT mk_reserva('x', 'pas2', 'v1', 50000);
        SELECT mk_detalle('r_x', 'sv4', '3001', 50000) $q$);
  PERFORM t('E1b reservar 5 sillas en una sola compra',
    $q$ SELECT mk_reserva_n('x', 'pas2', 'v3', 'u', 5) $q$);
  PERFORM t('E2 pago aprobado en vigencia: compra pagada y tiquete emitido',
    $q$ SELECT mk_compra_pagada('x', 'pas1', 'v2', 'w2', '4001', 50000) $q$);
  PERFORM t('E3 pago rechazado: la reserva sigue activa',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-E3', 'pse', 100000, 1, now() + interval '10 minutes');
        UPDATE pago SET estado = 'rechazado' WHERE referencia_externa = 'REF-E3' $q$);
  PERFORM t('E3b intentos agotados: reserva liberada, compra abandonada, sillas libres',
    $q$ UPDATE reserva SET estado = 'liberada', motivo_cierre = 'intentos_agotados', cerrada_en = now() WHERE id = fx('r_A');
        UPDATE compra SET estado = 'abandonada' WHERE id = fx('c_A');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id IN (fx('sv1'), fx('sv2')) $q$);
  PERFORM t('E4 reserva expirada: compra expirada y sillas liberadas',
    $q$ UPDATE reserva SET estado = 'expirada', cerrada_en = now() WHERE id = fx('r_A');
        UPDATE compra SET estado = 'expirada' WHERE id = fx('c_A');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id IN (fx('sv1'), fx('sv2')) $q$);
  PERFORM t('E4b pago pendiente expira solo con la reserva ya cerrada',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-E4B', 'pse', 100000, 1, now() + interval '10 minutes');
        UPDATE pago SET estado = 'expirado' WHERE referencia_externa = 'REF-E4B';
        UPDATE reserva SET estado = 'expirada', cerrada_en = now() WHERE id = fx('r_A');
        UPDATE compra SET estado = 'expirada' WHERE id = fx('c_A');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id IN (fx('sv1'), fx('sv2')) $q$);
  PERFORM t('E5 cancelar un tiquete: cancelacion + tiquete cancelado + silla libre + compra cancelada + reembolso pendiente',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3');
        UPDATE compra SET estado = 'cancelada' WHERE id = fx('c_B');
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_B'), fx('can_t_B'), 'cancelacion_usuario', 45000) $q$);
  PERFORM t('E5b cancelar con 0 % de reembolso: cancela y libera la silla sin crear reembolso (RN-CAN-07)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 0, 0);
        UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3');
        UPDATE compra SET estado = 'cancelada' WHERE id = fx('c_B') $q$);
  PERFORM t('E5c ciclo completo del reembolso: pendiente, solicitado, aprobado',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3');
        UPDATE compra SET estado = 'cancelada' WHERE id = fx('c_B');
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_B'), fx('can_t_B'), 'cancelacion_usuario', 45000);
        UPDATE reembolso SET estado = 'solicitado', fecha_solicitud = now(), intentos = 1 WHERE pago_id = fx('p_B');
        UPDATE reembolso SET estado = 'fallido' WHERE pago_id = fx('p_B');
        UPDATE reembolso SET estado = 'solicitado', intentos = 2 WHERE pago_id = fx('p_B');
        UPDATE reembolso SET estado = 'aprobado', fecha_resolucion = now() WHERE pago_id = fx('p_B') $q$);
  PERFORM t('E5d reembolso fallido que agota reintentos pasa a revision y se anula',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        UPDATE tiquete SET estado = 'cancelado' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3');
        UPDATE compra SET estado = 'cancelada' WHERE id = fx('c_B');
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_B'), fx('can_t_B'), 'cancelacion_usuario', 45000);
        UPDATE reembolso SET estado = 'solicitado', fecha_solicitud = now() WHERE pago_id = fx('p_B');
        UPDATE reembolso SET estado = 'fallido' WHERE pago_id = fx('p_B');
        UPDATE reembolso SET estado = 'en_revision' WHERE pago_id = fx('p_B');
        UPDATE reembolso SET estado = 'anulado', fecha_resolucion = now() WHERE pago_id = fx('p_B') $q$);
  PERFORM t('E6 cancelar un viaje con ventas: reservas liberadas, tiquetes de la empresa, 100 % de reembolso, viaje cancelado al final',
    $q$ UPDATE reserva SET estado = 'liberada', motivo_cierre = 'viaje_cancelado', cerrada_en = now() WHERE id = fx('r_A');
        UPDATE compra SET estado = 'abandonada' WHERE id = fx('c_A');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id IN (fx('sv1'), fx('sv2'));
        SELECT mk_cancelacion('t_B', 'empresa', 'cancelacion_viaje', 100, 50000);
        UPDATE tiquete SET estado = 'cancelado_por_empresa' WHERE id = fx('t_B');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id = fx('sv3');
        UPDATE compra SET estado = 'cancelada' WHERE id = fx('c_B');
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_B'), fx('can_t_B'), 'cancelacion_empresa', 50000);
        UPDATE viaje SET estado = 'cancelado', motivo_cancelacion = 'Falla mecanica', cancelado_por_id = fx('adm'), cancelado_en = now()
         WHERE id = fx('v1') $q$);
  PERFORM t('E6b cancelar un viaje sin ventas',
    $q$ UPDATE viaje SET estado = 'cancelado', motivo_cancelacion = 'Sin demanda', cancelado_por_id = fx('adm'), cancelado_en = now()
         WHERE id = fx('v2') $q$);
  PERFORM t('E7 finalizar un viaje: tiquetes emitidos pasan a no_presentado y la compra sigue pagada',
    $q$ SELECT mk_compra_pagada('w', 'pas1', 'v2', 'w1', '5001', 50000);
        UPDATE viaje SET estado = 'en_curso', salida_real = now() WHERE id = fx('v2');
        UPDATE viaje SET estado = 'finalizado', llegada_real = now() WHERE id = fx('v2');
        UPDATE tiquete SET estado = 'no_presentado' WHERE id = fx('t_w');
        UPDATE bus SET terminal_actual_id = fx('t1') WHERE id = fx('b2') $q$);
  PERFORM t('E7b abordar con el viaje programado y luego iniciarlo y finalizarlo',
    $q$ SELECT mk_compra_pagada('w', 'pas1', 'v2', 'w1', '5001', 50000);
        UPDATE tiquete SET estado = 'abordado', abordado_en = now(), abordado_por_id = fx('op') WHERE id = fx('t_w');
        UPDATE viaje SET estado = 'en_curso', salida_real = now() WHERE id = fx('v2');
        UPDATE viaje SET estado = 'finalizado', llegada_real = now() WHERE id = fx('v2') $q$);
  PERFORM t('E8 pago tardio: pago aprobado con la reserva cerrada y reembolso del 100 % (pago_tardio)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-E8', 'pse', 100000, 1, now() + interval '10 minutes');
        UPDATE reserva SET estado = 'expirada', cerrada_en = now() WHERE id = fx('r_A');
        UPDATE compra SET estado = 'expirada' WHERE id = fx('c_A');
        UPDATE silla_viaje SET estado = 'disponible' WHERE id IN (fx('sv1'), fx('sv2'));
        UPDATE pago SET estado = 'aprobado', monto_pasarela = 100000, fecha_pago = now() WHERE referencia_externa = 'REF-E8';
        INSERT INTO reembolso (pago_id, motivo, valor)
        VALUES ((SELECT id FROM pago WHERE referencia_externa = 'REF-E8'), 'pago_tardio', 100000) $q$);
  PERFORM t('E8b monto inconsistente: pago en revision y reembolso de lo realmente cobrado',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_A'), 'REF-E8B', 'pse', 100000, 1, now() + interval '10 minutes');
        UPDATE pago SET estado = 'en_revision', monto_pasarela = 90000 WHERE referencia_externa = 'REF-E8B';
        INSERT INTO reembolso (pago_id, motivo, valor)
        VALUES ((SELECT id FROM pago WHERE referencia_externa = 'REF-E8B'), 'monto_inconsistente', 90000) $q$);
  PERFORM t('E9 reprogramar un viaje: nueva salida, nuevo bloqueo e historial',
    $q$ UPDATE viaje SET salida_programada = salida_programada + interval '1 hour',
                         llegada_estimada = llegada_estimada + interval '1 hour',
                         bloqueo_hasta = bloqueo_hasta + interval '1 hour' WHERE id = fx('v2');
        INSERT INTO reprogramacion_viaje (viaje_id, salida_anterior, salida_nueva, motivo, usuario_id)
        VALUES (fx('v2'), now() + interval '3 days', now() + interval '3 days 1 hour', 'Cambio de bus', fx('adm')) $q$);
  PERFORM t('E10 pago duplicado: pago en revision, reembolso pago_duplicado y pago rechazado al aprobarse',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_B'), 'REF-DUP', 'pse', 50000, 2, now() + interval '10 minutes');
        UPDATE pago SET estado = 'en_revision', monto_pasarela = 50000 WHERE referencia_externa = 'REF-DUP';
        INSERT INTO reembolso (pago_id, motivo, valor)
        VALUES ((SELECT id FROM pago WHERE referencia_externa = 'REF-DUP'), 'pago_duplicado', 50000);
        UPDATE reembolso SET estado = 'solicitado', fecha_solicitud = now()
         WHERE pago_id = (SELECT id FROM pago WHERE referencia_externa = 'REF-DUP');
        UPDATE reembolso SET estado = 'aprobado', fecha_resolucion = now()
         WHERE pago_id = (SELECT id FROM pago WHERE referencia_externa = 'REF-DUP');
        UPDATE pago SET estado = 'rechazado' WHERE referencia_externa = 'REF-DUP' $q$);
  PERFORM t('E10b el segundo pago aprobado no puede coexistir con el primero (RN-PAG-09)',
    $q$ INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
        VALUES (fx('c_B'), 'REF-DUP2', 'pse', 50000, 2, now() + interval '10 minutes');
        UPDATE pago SET estado = 'aprobado', monto_pasarela = 50000, fecha_pago = now() WHERE referencia_externa = 'REF-DUP2' $q$, '23505');
END $s$;

-- ---------------------------------------------------------------------
-- S: semillas, funciones y vistas
-- ---------------------------------------------------------------------
DO $s$
BEGIN
  PERFORM a('S-01 parametros PAR-01 a PAR-21 sembrados (23 claves)', NULL,
    $q$ SELECT count(*) = 23 FROM parametro_sistema WHERE clave IN (
          'reserva_duracion_min','pago_gracia_min','venta_cierre_antes_min','venta_anticipacion_max_dias',
          'compra_max_pasajeros','reservas_activas_max_usuario','viaje_margen_min','abordaje_ventana_min',
          'viaje_inicio_anticipado_max_min','pago_intentos_max','reembolso_reintentos_max','login_intentos_max',
          'login_bloqueo_min','token_recuperacion_min','token_acceso_min','token_refresh_dias',
          'password_longitud_min','conduccion_max_horas_24h','documentos_alerta_dias','reprogramacion_umbral_min',
          'pasarela_espera_max_min','parada_duracion_min','licencias_habilitadas') $q$);
  PERFORM a('S-02 valores clave: PAR-01=10, PAR-03=30, PAR-05=5, PAR-07=30, PAR-21=C2,C3', NULL,
    $q$ SELECT (SELECT valor FROM parametro_sistema WHERE clave = 'reserva_duracion_min') = '10'
          AND (SELECT valor FROM parametro_sistema WHERE clave = 'venta_cierre_antes_min') = '30'
          AND (SELECT valor FROM parametro_sistema WHERE clave = 'compra_max_pasajeros') = '5'
          AND (SELECT valor FROM parametro_sistema WHERE clave = 'viaje_margen_min') = '30'
          AND (SELECT valor FROM parametro_sistema WHERE clave = 'licencias_habilitadas') = 'C2,C3' $q$);
  PERFORM a('S-03 PAR-16 existe y esta sin definir (NULL, RN-FLO-08)', NULL,
    $q$ SELECT count(*) = 1 FROM parametro_sistema WHERE clave = 'conduccion_max_horas_24h' AND valor IS NULL $q$);
  PERFORM a('S-04 politica de reembolso vigente 1440/90, 120/50, 0/0', NULL,
    $q$ SELECT count(*) = 3 FROM politica_reembolso WHERE vigente_hasta IS NULL
         AND (minutos_minimos, porcentaje) IN ((1440, 90), (120, 50), (0, 0)) $q$);
  PERFORM a('S-05 existe al menos un administrador activo (RN-CUE-06)', NULL,
    $q$ SELECT count(*) >= 1 FROM usuario WHERE rol = 'administrador' AND estado = 'activo' $q$);
  PERFORM a('S-06 el administrador sembrado no tiene un hash utilizable (sin secretos)', NULL,
    $q$ SELECT count(*) = 0 FROM usuario WHERE correo = 'admin@example.com'
         AND (password_hash LIKE '$argon2%' OR password_hash LIKE '$2%') $q$);
  PERFORM a('S-07 fn_porcentaje_reembolso respeta los limites (1440=90, 1439=50, 120=50, 119=0, 0=0)', NULL,
    $q$ SELECT fn_porcentaje_reembolso(1440) = 90 AND fn_porcentaje_reembolso(1439) = 50
          AND fn_porcentaje_reembolso(120) = 50 AND fn_porcentaje_reembolso(119) = 0
          AND fn_porcentaje_reembolso(0) = 0 AND fn_porcentaje_reembolso(100000) = 90
          AND fn_porcentaje_reembolso(-1) IS NULL $q$);
  PERFORM a('V-01 la fixture base no tiene hallazgos de conciliacion (C1 a C8)', NULL,
    $q$ SELECT NOT EXISTS (SELECT 1 FROM vw_conciliacion) $q$);
  PERFORM a('V-02 vw_viaje_disponibilidad: v1 tiene 4 sillas, 1 libre, no agotado, venta abierta', NULL,
    $q$ SELECT sillas_total = 4 AND sillas_libres = 1 AND NOT agotado AND venta_abierta
          FROM vw_viaje_disponibilidad WHERE viaje_id = fx('v1') $q$);
  PERFORM a('V-03 vw_viaje_disponibilidad: una reserva vigente ocupa la silla',
    $q$ SELECT mk_reserva('v', 'pas2', 'v3', 50000);
        SELECT mk_detalle('r_v', 'u1', '8001', 50000) $q$,
    $q$ SELECT sillas_libres = 8 - 1 FROM vw_viaje_disponibilidad WHERE viaje_id = fx('v3') $q$);
  PERFORM a('V-03b vw_viaje_disponibilidad: una reserva vencida sin pago pendiente cuenta como silla libre (RN-RES-09)',
    $q$ INSERT INTO compra (usuario_id, viaje_id, total) VALUES (fx('pas2'), fx('v3'), 50000);
        INSERT INTO reserva (compra_id, fecha_expiracion) SELECT max(id), now() - interval '1 minute' FROM compra;
        INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
          SELECT max(id), fx('u1'), 'X', 'CC', '8001', 50000 FROM reserva;
        UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('u1') $q$,
    $q$ SELECT sillas_libres = 8 FROM vw_viaje_disponibilidad WHERE viaje_id = fx('v3') $q$);
  PERFORM a('V-03c vw_viaje_disponibilidad: reserva vencida con pago pendiente en gracia sigue ocupando la silla (RN-RES-10)',
    $q$ INSERT INTO compra (usuario_id, viaje_id, total) VALUES (fx('pas2'), fx('v3'), 50000);
        INSERT INTO reserva (compra_id, fecha_expiracion) SELECT max(id), now() - interval '1 minute' FROM compra;
        INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
          SELECT max(id), fx('u1'), 'X', 'CC', '8001', 50000 FROM reserva;
        UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('u1');
        INSERT INTO pago (compra_id, referencia_externa, metodo, valor, numero_intento, fecha_expiracion)
          SELECT max(id), 'REF-V03C', 'pse', 50000, 1, now() + interval '5 minutes' FROM compra $q$,
    $q$ SELECT sillas_libres = 8 - 1 FROM vw_viaje_disponibilidad WHERE viaje_id = fx('v3') $q$);
  PERFORM a('V-04 vw_ocupacion_viaje: v1 con 1 tiquete de 4 sillas = 25 %', NULL,
    $q$ SELECT sillas_total = 4 AND tiquetes_vigentes = 1 AND ocupacion_pct = 25.00
          FROM vw_ocupacion_viaje WHERE viaje_id = fx('v1') $q$);
  PERFORM a('V-05 vw_ingresos_pago: cobrado 50000, sin reembolsos, neto 50000 (RN-REP-03)', NULL,
    $q$ SELECT cobrado = 50000 AND reembolsado = 0 AND ingreso_neto = 50000
          FROM vw_ingresos_pago WHERE pago_id = fx('p_B') $q$);
  PERFORM a('V-06 vw_ingresos_pago descuenta solo reembolsos aprobados (RN-REP-03)',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_B'), fx('can_t_B'), 'cancelacion_usuario', 45000) $q$,
    $q$ SELECT reembolsado = 0 AND ingreso_neto = 50000 FROM vw_ingresos_pago WHERE pago_id = fx('p_B') $q$);
  PERFORM a('V-07 vw_ventas_ruta_dia agrupa los tiquetes emitidos por ruta', NULL,
    $q$ SELECT sum(tiquetes_emitidos) >= 1 AND sum(valor_bruto) >= 50000
          FROM vw_ventas_ruta_dia WHERE ruta_id = fx('r1') $q$);
  PERFORM a('V-08 vw_cancelaciones_reembolsos une cancelacion y reembolso',
    $q$ SELECT mk_cancelacion('t_B', 'usuario', 'estandar', 90, 45000);
        INSERT INTO reembolso (pago_id, cancelacion_id, motivo, valor)
        VALUES (fx('p_B'), fx('can_t_B'), 'cancelacion_usuario', 45000) $q$,
    $q$ SELECT reembolso_estado = 'pendiente' AND porcentaje_reembolso = 90
          FROM vw_cancelaciones_reembolsos WHERE tiquete_id = fx('t_B') $q$);
  PERFORM a('V-09 vw_puntualidad_viaje calcula el retraso en minutos (02 §2)',
    $q$ UPDATE viaje SET estado = 'en_curso', salida_real = salida_programada + interval '10 minutes' WHERE id = fx('v2') $q$,
    $q$ SELECT retraso_min = 10 FROM vw_puntualidad_viaje WHERE viaje_id = fx('v2') $q$);
  PERFORM a('V-10 vw_documentos_por_vencer alerta un SOAT que vence en 10 dias (RN-FLO-09, PAR-17)',
    $q$ INSERT INTO documento_bus (bus_id, tipo, numero, fecha_vencimiento) VALUES (fx('b1'), 'soat', 'S1', current_date + 10) $q$,
    $q$ SELECT count(*) = 1 FROM vw_documentos_por_vencer WHERE origen = 'bus' AND entidad_id = fx('b1') $q$);
  PERFORM a('V-11 vw_documentos_por_vencer usa el ultimo documento de cada tipo (renovacion)',
    $q$ INSERT INTO documento_bus (bus_id, tipo, numero, fecha_vencimiento) VALUES (fx('b1'), 'soat', 'S1', current_date + 10);
        INSERT INTO documento_bus (bus_id, tipo, numero, fecha_vencimiento) VALUES (fx('b1'), 'soat', 'S2', current_date + 400) $q$,
    $q$ SELECT count(*) = 0 FROM vw_documentos_por_vencer WHERE origen = 'bus' AND entidad_id = fx('b1') $q$);
  PERFORM a('V-12 vw_conciliacion detecta una reserva activa vencida (C1)',
    $q$ INSERT INTO compra (usuario_id, viaje_id, total) VALUES (fx('pas2'), fx('v3'), 50000);
        INSERT INTO reserva (compra_id, fecha_expiracion) SELECT max(id), now() - interval '2 hours' FROM compra;
        INSERT INTO detalle_reserva (reserva_id, silla_viaje_id, pasajero_nombre, pasajero_tipo_documento, pasajero_numero_documento, precio)
          SELECT max(id), fx('u2'), 'X', 'CC', '8002', 50000 FROM reserva;
        UPDATE silla_viaje SET estado = 'reservada' WHERE id = fx('u2') $q$,
    $q$ SELECT count(*) = 1 FROM vw_conciliacion WHERE codigo = 'C1' $q$);
END $s$;

-- ---------------------------------------------------------------------
-- Informe
-- ---------------------------------------------------------------------
\echo ''
\echo '>> Resultado de cada prueba:'
SELECT n AS "#",
       CASE WHEN ok THEN 'OK   ' ELSE 'FALLA' END AS resultado,
       nombre
  FROM smoke_resultado
 ORDER BY n;

\echo ''
\echo '>> Detalle de las pruebas fallidas (vacio si todo paso):'
SELECT n AS "#", nombre, esperado, obtenido, left(detalle, 160) AS detalle
  FROM smoke_resultado
 WHERE NOT ok
 ORDER BY n;

\echo ''
SELECT count(*)                         AS pruebas,
       count(*) FILTER (WHERE ok)       AS "pasaron",
       count(*) FILTER (WHERE NOT ok)   AS "fallaron"
  FROM smoke_resultado;

DO $fin$
DECLARE
  v_fallas integer;
BEGIN
  SELECT count(*) INTO v_fallas FROM smoke_resultado WHERE NOT ok;
  IF v_fallas > 0 THEN
    RAISE EXCEPTION 'SMOKE FALLO: % prueba(s) no pasaron. Revisa el detalle de arriba.', v_fallas;
  END IF;
END $fin$;

-- Todo paso: se descarta cualquier rastro de las pruebas.
ROLLBACK;
\echo '>> Smoke OK: el esquema rechaza lo invalido y acepta lo valido. No se dejaron datos.'
