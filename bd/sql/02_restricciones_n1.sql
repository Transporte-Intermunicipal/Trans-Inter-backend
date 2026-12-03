-- =====================================================================
-- Trans-Inter · 02_restricciones_n1.sql
-- Restricciones avanzadas del nucleo (N1): indices unicos parciales,
-- exclusiones, triggers y comprobaciones diferidas.
-- Fuente: docs/05-restricciones.md (v0.2), secciones 6.1 a 6.9.
--
-- Notas de implementacion (05 §4.3):
--   * No se usan % ni format() dentro de las funciones, para que el contenido
--     pueda reutilizarse en migraciones Alembic / SQLAlchemy sin conflictos.
--     Los mensajes se arman con ||.
--   * Los codigos TI0xx son SQLSTATE propios (05 §11).
--   * Los hallazgos H9, H11, H12 ya estan en 01_esquema_n1.sql.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 6.1 Extension y funciones auxiliares
-- ---------------------------------------------------------------------

-- Necesaria para combinar igualdad de enteros con rangos en una exclusion.
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- Lee un parametro entero de parametro_sistema. Si no existe o es NULL, usa el valor por defecto.
CREATE OR REPLACE FUNCTION fn_parametro_entero(p_clave text, p_defecto integer)
RETURNS integer LANGUAGE sql STABLE AS $$
  SELECT COALESCE(
    (SELECT CAST(valor AS integer) FROM parametro_sistema WHERE clave = p_clave AND valor IS NOT NULL),
    p_defecto)
$$;

-- ---------------------------------------------------------------------
-- 6.2 Indices unicos parciales
-- ---------------------------------------------------------------------

-- RN-SIL-01, INV-02, INV-13: una silla de un viaje, a lo sumo en un detalle de reserva activa.
CREATE UNIQUE INDEX uq_detalle_reserva_silla_activa
  ON detalle_reserva (silla_viaje_id) WHERE activo;

-- RN-SIL-01, INV-01: una silla de un viaje, a lo sumo en un tiquete vigente.
CREATE UNIQUE INDEX uq_tiquete_silla_vigente
  ON tiquete (silla_viaje_id) WHERE estado IN ('emitido','abordado','no_presentado');

-- RN-RES-04: un documento no puede tener dos tiquetes vigentes en el mismo viaje.
-- El servicio normaliza el numero de documento (sin espacios, en mayusculas) antes de guardar.
CREATE UNIQUE INDEX uq_tiquete_documento_viaje_vigente
  ON tiquete (viaje_id, pasajero_tipo_documento, pasajero_numero_documento)
  WHERE estado IN ('emitido','abordado','no_presentado');

-- RN-PAG-09, INV-04: un solo pago aprobado por compra.
CREATE UNIQUE INDEX uq_pago_compra_aprobado ON pago (compra_id) WHERE estado = 'aprobado';

-- RN-PAG-12 (H9): un solo pago pendiente por compra.
CREATE UNIQUE INDEX uq_pago_compra_pendiente ON pago (compra_id) WHERE estado = 'pendiente';

-- RN-RUT-05: una ruta activa por origen y destino.
CREATE UNIQUE INDEX uq_ruta_origen_destino_activa
  ON ruta (terminal_origen_id, terminal_destino_id) WHERE estado = 'activa';

-- INV-10: como maximo un viaje en curso por bus y por conductor.
CREATE UNIQUE INDEX uq_viaje_bus_en_curso ON viaje (bus_id) WHERE estado = 'en_curso';
CREATE UNIQUE INDEX uq_viaje_conductor_en_curso ON viaje (conductor_id) WHERE estado = 'en_curso';

-- RN-DAT-08: un solo rango vigente por cada valor de minutos_minimos.
CREATE UNIQUE INDEX uq_politica_reembolso_vigente
  ON politica_reembolso (minutos_minimos) WHERE vigente_hasta IS NULL;

-- ---------------------------------------------------------------------
-- 6.3 Exclusion de cruces de horario (RN-VIA-03, INV-14, H10)
-- bloqueo_hasta ya incluye el margen (PAR-07). Intervalo semiabierto [salida, bloqueo):
-- un viaje puede salir exactamente cuando termina el bloqueo del anterior.
-- ---------------------------------------------------------------------

ALTER TABLE viaje ADD CONSTRAINT ex_viaje_bus_sin_cruce
  EXCLUDE USING gist (bus_id WITH =, tstzrange(salida_programada, bloqueo_hasta, '[)') WITH &&)
  WHERE (estado <> 'cancelado');

ALTER TABLE viaje ADD CONSTRAINT ex_viaje_conductor_sin_cruce
  EXCLUDE USING gist (conductor_id WITH =, tstzrange(salida_programada, bloqueo_hasta, '[)') WITH &&)
  WHERE (estado <> 'cancelado');

-- ---------------------------------------------------------------------
-- 6.4 Transiciones de estado (02-maquinas-de-estado.md)
-- Cualquier transicion que no este en la lista se rechaza con TI001.
-- ---------------------------------------------------------------------

CREATE OR REPLACE FUNCTION fn_validar_transicion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.estado IS DISTINCT FROM OLD.estado
     AND NOT ((OLD.estado || '>' || NEW.estado) = ANY (TG_ARGV)) THEN
    RAISE EXCEPTION USING ERRCODE = 'TI001',
      MESSAGE = 'Transicion no permitida en ' || TG_TABLE_NAME || ': ' || OLD.estado || ' a ' || NEW.estado;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_viaje_transicion BEFORE UPDATE OF estado ON viaje
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'programado>en_curso','programado>cancelado','en_curso>finalizado');

CREATE TRIGGER trg_silla_viaje_transicion BEFORE UPDATE OF estado ON silla_viaje
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'disponible>reservada','reservada>disponible','reservada>ocupada','ocupada>disponible');

CREATE TRIGGER trg_reserva_transicion BEFORE UPDATE OF estado ON reserva
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'activa>confirmada','activa>expirada','activa>liberada');

CREATE TRIGGER trg_compra_transicion BEFORE UPDATE OF estado ON compra
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'pendiente>pagada','pendiente>expirada','pendiente>abandonada',
    'pagada>parcialmente_cancelada','pagada>cancelada','parcialmente_cancelada>cancelada');

CREATE TRIGGER trg_pago_transicion BEFORE UPDATE OF estado ON pago
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'pendiente>aprobado','pendiente>rechazado','pendiente>expirado','pendiente>en_revision',
    'expirado>aprobado','expirado>en_revision','en_revision>aprobado','en_revision>rechazado');

CREATE TRIGGER trg_tiquete_transicion BEFORE UPDATE OF estado ON tiquete
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'emitido>abordado','emitido>no_presentado','emitido>cancelado','emitido>cancelado_por_empresa');

CREATE TRIGGER trg_reembolso_transicion BEFORE UPDATE OF estado ON reembolso
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'pendiente>solicitado','solicitado>aprobado','solicitado>fallido',
    'fallido>solicitado','fallido>en_revision','en_revision>aprobado','en_revision>anulado');

CREATE TRIGGER trg_usuario_transicion BEFORE UPDATE OF estado ON usuario
  FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
    'pendiente_verificacion>activo','activo>inactivo','inactivo>activo');

-- Bus, conductor, terminal y ruta no llevan este trigger: 02 §10 permite cualquier cambio entre sus estados.

-- ---------------------------------------------------------------------
-- 6.5 Columnas inmutables (RN-DAT-06, RN-TIQ-06, RN-CAN-03, RN-RES-07)
-- ---------------------------------------------------------------------

CREATE OR REPLACE FUNCTION fn_columnas_inmutables() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_col text;
BEGIN
  FOREACH v_col IN ARRAY TG_ARGV LOOP
    IF (to_jsonb(OLD) -> v_col) IS DISTINCT FROM (to_jsonb(NEW) -> v_col) THEN
      RAISE EXCEPTION USING ERRCODE = 'TI002',
        MESSAGE = 'La columna ' || TG_TABLE_NAME || '.' || v_col || ' es inmutable';
    END IF;
  END LOOP;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_tiquete_inmutable BEFORE UPDATE ON tiquete FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('compra_id','viaje_id','silla_viaje_id','codigo',
    'pasajero_nombre','pasajero_tipo_documento','pasajero_numero_documento','precio');

CREATE TRIGGER trg_compra_inmutable BEFORE UPDATE ON compra FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('usuario_id','viaje_id','total');

CREATE TRIGGER trg_reserva_inmutable BEFORE UPDATE ON reserva FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('compra_id','fecha_expiracion');

CREATE TRIGGER trg_detalle_reserva_inmutable BEFORE UPDATE ON detalle_reserva FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('reserva_id','silla_viaje_id','pasajero_nombre',
    'pasajero_tipo_documento','pasajero_numero_documento','precio');

CREATE TRIGGER trg_silla_viaje_inmutable BEFORE UPDATE ON silla_viaje FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('viaje_id','silla_id');

CREATE TRIGGER trg_cancelacion_inmutable BEFORE UPDATE ON cancelacion FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('tiquete_id','origen','regla_aplicada','solicitada_por_id',
    'minutos_antelacion','porcentaje_reembolso','valor_reembolso');

CREATE TRIGGER trg_pago_inmutable BEFORE UPDATE ON pago FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('compra_id','referencia_externa','metodo','valor','numero_intento');

CREATE TRIGGER trg_reembolso_inmutable BEFORE UPDATE ON reembolso FOR EACH ROW
  EXECUTE FUNCTION fn_columnas_inmutables('pago_id','cancelacion_id','motivo','valor');

-- ---------------------------------------------------------------------
-- 6.6 actualizado_en (RN-DAT-04). Las tablas N2 se enganchan en 03.
-- ---------------------------------------------------------------------

CREATE OR REPLACE FUNCTION fn_set_actualizado_en() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.actualizado_en = now();
  RETURN NEW;
END $$;

DO $$
DECLARE
  v_tabla text;
BEGIN
  FOREACH v_tabla IN ARRAY ARRAY[
    'usuario','token_usuario','terminal','ruta','parada_ruta','bus','silla','conductor',
    'viaje','silla_viaje','compra','reserva','detalle_reserva','tiquete','cancelacion',
    'pago','reembolso','parametro_sistema','politica_reembolso'] LOOP
    EXECUTE 'CREATE TRIGGER trg_' || v_tabla || '_actualizado_en BEFORE UPDATE ON '
         || quote_ident(v_tabla) || ' FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en()';
  END LOOP;
END $$;

-- ---------------------------------------------------------------------
-- 6.7 Reglas entre tablas (se evaluan al escribir)
-- ---------------------------------------------------------------------

-- INV-05, INV-12: un viaje no se cierra con sillas reservadas, y no se cancela con tiquetes
-- emitidos o abordados. E6 debe convertir antes los tiquetes y liberar las reservas.
CREATE OR REPLACE FUNCTION fn_viaje_cierre() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.estado IN ('cancelado','finalizado') AND OLD.estado IS DISTINCT FROM NEW.estado THEN
    IF EXISTS (SELECT 1 FROM silla_viaje WHERE viaje_id = NEW.id AND estado = 'reservada') THEN
      RAISE EXCEPTION USING ERRCODE = 'TI005',
        MESSAGE = 'El viaje ' || NEW.id || ' tiene sillas reservadas';
    END IF;
  END IF;
  IF NEW.estado = 'cancelado' AND OLD.estado IS DISTINCT FROM NEW.estado THEN
    IF EXISTS (SELECT 1 FROM tiquete WHERE viaje_id = NEW.id AND estado IN ('emitido','abordado')) THEN
      RAISE EXCEPTION USING ERRCODE = 'TI006',
        MESSAGE = 'El viaje ' || NEW.id || ' tiene tiquetes emitidos o abordados';
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_viaje_cierre BEFORE UPDATE OF estado ON viaje
  FOR EACH ROW EXECUTE FUNCTION fn_viaje_cierre();

-- RN-SIL-06 (H8): solo se reserva una silla de un viaje programado.
CREATE OR REPLACE FUNCTION fn_silla_viaje_reservable() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_estado text;
BEGIN
  IF NEW.estado = 'reservada' AND OLD.estado IS DISTINCT FROM NEW.estado THEN
    SELECT estado INTO v_estado FROM viaje WHERE id = NEW.viaje_id;
    IF v_estado IS DISTINCT FROM 'programado' THEN
      RAISE EXCEPTION USING ERRCODE = 'TI007',
        MESSAGE = 'El viaje ' || NEW.viaje_id || ' no esta programado';
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_silla_viaje_reservable BEFORE UPDATE OF estado ON silla_viaje
  FOR EACH ROW EXECUTE FUNCTION fn_silla_viaje_reservable();

-- INV-03, INV-13: el detalle solo nace activo si su reserva esta activa,
-- y su silla debe ser del mismo viaje que la compra.
CREATE OR REPLACE FUNCTION fn_detalle_reserva_coherente() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_estado_reserva text;
  v_viaje_compra bigint;
  v_viaje_silla bigint;
BEGIN
  SELECT r.estado, c.viaje_id INTO v_estado_reserva, v_viaje_compra
    FROM reserva r JOIN compra c ON c.id = r.compra_id
   WHERE r.id = NEW.reserva_id;
  IF NEW.activo AND v_estado_reserva IS DISTINCT FROM 'activa' THEN
    RAISE EXCEPTION USING ERRCODE = 'TI008',
      MESSAGE = 'No se puede crear un detalle activo sobre una reserva que no esta activa';
  END IF;
  SELECT viaje_id INTO v_viaje_silla FROM silla_viaje WHERE id = NEW.silla_viaje_id;
  IF v_viaje_silla IS DISTINCT FROM v_viaje_compra THEN
    RAISE EXCEPTION USING ERRCODE = 'TI009',
      MESSAGE = 'La silla ' || NEW.silla_viaje_id || ' no pertenece al viaje de la compra';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_detalle_reserva_coherente BEFORE INSERT ON detalle_reserva
  FOR EACH ROW EXECUTE FUNCTION fn_detalle_reserva_coherente();

-- INV-13: cuando una reserva deja de estar activa, sus detalles dejan de estar activos.
CREATE OR REPLACE FUNCTION fn_reserva_cierra_detalles() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE detalle_reserva SET activo = false WHERE reserva_id = NEW.id AND activo;
  RETURN NULL;
END $$;

CREATE TRIGGER trg_reserva_cierra_detalles AFTER UPDATE OF estado ON reserva
  FOR EACH ROW WHEN (OLD.estado = 'activa' AND NEW.estado <> 'activa')
  EXECUTE FUNCTION fn_reserva_cierra_detalles();

-- INV-06: abordar exige viaje programado. No presentado exige viaje finalizado.
CREATE OR REPLACE FUNCTION fn_tiquete_estado_viaje() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_estado text;
BEGIN
  IF TG_OP = 'UPDATE' AND OLD.estado IS NOT DISTINCT FROM NEW.estado THEN
    RETURN NEW;
  END IF;
  SELECT estado INTO v_estado FROM viaje WHERE id = NEW.viaje_id;
  IF NEW.estado = 'abordado' AND v_estado IS DISTINCT FROM 'programado' THEN
    RAISE EXCEPTION USING ERRCODE = 'TI015',
      MESSAGE = 'Solo se aborda con el viaje programado';
  END IF;
  IF NEW.estado = 'no_presentado' AND v_estado IS DISTINCT FROM 'finalizado' THEN
    RAISE EXCEPTION USING ERRCODE = 'TI015',
      MESSAGE = 'Solo se marca no presentado con el viaje finalizado';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_tiquete_estado_viaje BEFORE INSERT OR UPDATE OF estado ON tiquete
  FOR EACH ROW WHEN (NEW.estado IN ('abordado','no_presentado'))
  EXECUTE FUNCTION fn_tiquete_estado_viaje();

-- ---------------------------------------------------------------------
-- 6.8 Comprobaciones diferidas (se evaluan al confirmar la transaccion)
-- Ven el resultado final de un evento (E1..E10): el orden de las sentencias no importa.
-- ---------------------------------------------------------------------

-- INV-01, INV-02: el estado de silla_viaje es el reflejo exacto de lo que la ocupa.
CREATE OR REPLACE FUNCTION fn_verificar_silla_viaje() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_id bigint;
  v_actual text;
  v_esperado text;
BEGIN
  IF TG_TABLE_NAME = 'silla_viaje' THEN
    v_id = NEW.id;
  ELSE
    v_id = NEW.silla_viaje_id;
  END IF;
  SELECT estado INTO v_actual FROM silla_viaje WHERE id = v_id;
  IF EXISTS (SELECT 1 FROM tiquete
              WHERE silla_viaje_id = v_id AND estado IN ('emitido','abordado','no_presentado')) THEN
    v_esperado = 'ocupada';
  ELSIF EXISTS (SELECT 1 FROM detalle_reserva WHERE silla_viaje_id = v_id AND activo) THEN
    v_esperado = 'reservada';
  ELSE
    v_esperado = 'disponible';
  END IF;
  IF v_actual IS DISTINCT FROM v_esperado THEN
    RAISE EXCEPTION USING ERRCODE = 'TI004',
      MESSAGE = 'silla_viaje ' || v_id || ' esta ' || COALESCE(v_actual, 'inexistente')
             || ' y deberia estar ' || v_esperado;
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ctrg_silla_viaje_espejo
  AFTER INSERT OR UPDATE OF estado ON silla_viaje
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_silla_viaje();
CREATE CONSTRAINT TRIGGER ctrg_detalle_reserva_espejo
  AFTER INSERT OR UPDATE OF activo ON detalle_reserva
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_silla_viaje();
CREATE CONSTRAINT TRIGGER ctrg_tiquete_espejo
  AFTER INSERT OR UPDATE OF estado ON tiquete
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_silla_viaje();

-- RN-RES-03, INV-03, INV-04: reserva con 1 a N detalles. Si esta confirmada,
-- su compra no puede estar pendiente y debe existir un pago aprobado.
CREATE OR REPLACE FUNCTION fn_verificar_reserva() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_reserva bigint;
  v_estado text;
  v_compra bigint;
  v_estado_compra text;
  v_n integer;
BEGIN
  IF TG_TABLE_NAME = 'reserva' THEN
    v_reserva = NEW.id;
  ELSE
    v_reserva = NEW.reserva_id;
  END IF;
  SELECT estado, compra_id INTO v_estado, v_compra FROM reserva WHERE id = v_reserva;
  SELECT count(*) INTO v_n FROM detalle_reserva WHERE reserva_id = v_reserva;
  IF v_n < 1 OR v_n > fn_parametro_entero('compra_max_pasajeros', 5) THEN
    RAISE EXCEPTION USING ERRCODE = 'TI016',
      MESSAGE = 'La reserva ' || v_reserva || ' tiene ' || v_n || ' detalles';
  END IF;
  IF v_estado = 'confirmada' THEN
    SELECT estado INTO v_estado_compra FROM compra WHERE id = v_compra;
    IF v_estado_compra NOT IN ('pagada','parcialmente_cancelada','cancelada')
       OR NOT EXISTS (SELECT 1 FROM pago WHERE compra_id = v_compra AND estado = 'aprobado') THEN
      RAISE EXCEPTION USING ERRCODE = 'TI016',
        MESSAGE = 'La reserva ' || v_reserva || ' esta confirmada sin compra pagada y pago aprobado';
    END IF;
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ctrg_reserva_cupo
  AFTER INSERT OR UPDATE OF estado ON reserva
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_reserva();
CREATE CONSTRAINT TRIGGER ctrg_detalle_reserva_cupo
  AFTER INSERT ON detalle_reserva
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_reserva();

-- RN-RES-03, RN-RES-13, INV-03, INV-04: de 1 a N tiquetes, pago aprobado y estado de la compra derivado de sus tiquetes.
CREATE OR REPLACE FUNCTION fn_verificar_compra() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_compra bigint;
  v_estado text;
  v_total integer;
  v_cancelados integer;
  v_esperado text;
BEGIN
  IF TG_TABLE_NAME = 'compra' THEN
    v_compra = NEW.id;
  ELSE
    v_compra = NEW.compra_id;
  END IF;
  SELECT estado INTO v_estado FROM compra WHERE id = v_compra;
  SELECT count(*), count(*) FILTER (WHERE estado IN ('cancelado','cancelado_por_empresa'))
    INTO v_total, v_cancelados FROM tiquete WHERE compra_id = v_compra;
  IF v_total > fn_parametro_entero('compra_max_pasajeros', 5) THEN
    RAISE EXCEPTION USING ERRCODE = 'TI017',
      MESSAGE = 'La compra ' || v_compra || ' supera el maximo de tiquetes';
  END IF;
  IF v_estado IN ('pagada','parcialmente_cancelada','cancelada') THEN
    IF NOT EXISTS (SELECT 1 FROM pago WHERE compra_id = v_compra AND estado = 'aprobado') THEN
      RAISE EXCEPTION USING ERRCODE = 'TI017',
        MESSAGE = 'La compra ' || v_compra || ' esta ' || v_estado || ' sin pago aprobado';
    END IF;
    IF v_total < 1 THEN
      RAISE EXCEPTION USING ERRCODE = 'TI017',
        MESSAGE = 'La compra ' || v_compra || ' esta ' || v_estado || ' sin tiquetes';
    END IF;
    IF v_cancelados = v_total THEN
      v_esperado = 'cancelada';
    ELSIF v_cancelados > 0 THEN
      v_esperado = 'parcialmente_cancelada';
    ELSE
      v_esperado = 'pagada';
    END IF;
    IF v_estado <> v_esperado THEN
      RAISE EXCEPTION USING ERRCODE = 'TI017',
        MESSAGE = 'La compra ' || v_compra || ' esta ' || v_estado || ' y deberia estar ' || v_esperado;
    END IF;
  ELSIF v_total > 0 THEN
    RAISE EXCEPTION USING ERRCODE = 'TI017',
      MESSAGE = 'La compra ' || v_compra || ' esta ' || v_estado || ' y no puede tener tiquetes';
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ctrg_compra_cupo
  AFTER INSERT OR UPDATE OF estado ON compra
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_compra();
CREATE CONSTRAINT TRIGGER ctrg_tiquete_compra
  AFTER INSERT OR UPDATE OF estado ON tiquete
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_compra();

-- INV-09, INV-11: un tiquete cancelado tiene su cancelacion con el origen correcto,
-- y un tiquete no cancelado no tiene cancelacion.
CREATE OR REPLACE FUNCTION fn_verificar_cancelacion_tiquete() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_tiquete bigint;
  v_estado text;
  v_origen text;
  v_porcentaje numeric;
BEGIN
  IF TG_TABLE_NAME = 'tiquete' THEN
    v_tiquete = NEW.id;
  ELSE
    v_tiquete = NEW.tiquete_id;
  END IF;
  SELECT estado INTO v_estado FROM tiquete WHERE id = v_tiquete;
  SELECT origen, porcentaje_reembolso INTO v_origen, v_porcentaje
    FROM cancelacion WHERE tiquete_id = v_tiquete;
  IF (v_estado = 'cancelado' AND v_origen IS DISTINCT FROM 'usuario')
     OR (v_estado = 'cancelado_por_empresa'
         AND (v_origen IS DISTINCT FROM 'empresa' OR v_porcentaje IS DISTINCT FROM 100))
     OR (v_estado NOT IN ('cancelado','cancelado_por_empresa') AND v_origen IS NOT NULL) THEN
    RAISE EXCEPTION USING ERRCODE = 'TI018',
      MESSAGE = 'El tiquete ' || v_tiquete || ' esta ' || v_estado || ' y su cancelacion no coincide';
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ctrg_tiquete_cancelacion
  AFTER INSERT OR UPDATE OF estado ON tiquete
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_cancelacion_tiquete();
CREATE CONSTRAINT TRIGGER ctrg_cancelacion_tiquete
  AFTER INSERT ON cancelacion
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_cancelacion_tiquete();

-- RN-FLO-02: todo bus nace con al menos una silla (en la misma transaccion).
CREATE OR REPLACE FUNCTION fn_verificar_bus_sillas() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM silla WHERE bus_id = NEW.id) THEN
    RAISE EXCEPTION USING ERRCODE = 'TI019',
      MESSAGE = 'El bus ' || NEW.id || ' no tiene sillas';
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ctrg_bus_sillas AFTER INSERT ON bus
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_bus_sillas();

-- RN-DAT-08: la politica vigente siempre tiene el rango que empieza en 0 minutos,
-- asi que cubre todo el tiempo posible. La unicidad la da uq_politica_reembolso_vigente.
CREATE OR REPLACE FUNCTION fn_verificar_politica_cobertura() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM politica_reembolso
                  WHERE vigente_hasta IS NULL AND minutos_minimos = 0) THEN
    RAISE EXCEPTION USING ERRCODE = 'TI020',
      MESSAGE = 'La politica de reembolso vigente no tiene el rango de 0 minutos';
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER ctrg_politica_cobertura
  AFTER INSERT OR UPDATE OR DELETE ON politica_reembolso
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_politica_cobertura();

-- ---------------------------------------------------------------------
-- 6.9 Cancelacion y reembolso (RN-CAN-04, RN-CAN-11, INV-07)
-- ---------------------------------------------------------------------

-- El reembolso de una cancelacion nunca supera el precio del tiquete.
CREATE OR REPLACE FUNCTION fn_cancelacion_valida() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_precio numeric;
BEGIN
  SELECT precio INTO v_precio FROM tiquete WHERE id = NEW.tiquete_id;
  IF NEW.valor_reembolso > v_precio THEN
    RAISE EXCEPTION USING ERRCODE = 'TI010',
      MESSAGE = 'El reembolso supera el precio del tiquete ' || NEW.tiquete_id;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_cancelacion_valida BEFORE INSERT ON cancelacion
  FOR EACH ROW EXECUTE FUNCTION fn_cancelacion_valida();

-- Un reembolso nunca compromete mas de lo que cobro la pasarela.
-- Se cuentan todos los reembolsos no anulados (mas estricto que INV-07, que solo cuenta
-- los aprobados): asi un reembolso excesivo se rechaza al crearse y no al pagarse.
CREATE OR REPLACE FUNCTION fn_reembolso_valida() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  v_monto numeric;
  v_compra_pago bigint;
  v_compra_tiquete bigint;
  v_valor_cancelacion numeric;
  v_comprometido numeric;
BEGIN
  SELECT monto_pasarela, compra_id INTO v_monto, v_compra_pago
    FROM pago WHERE id = NEW.pago_id FOR UPDATE;
  IF v_monto IS NULL THEN
    RAISE EXCEPTION USING ERRCODE = 'TI011',
      MESSAGE = 'El pago ' || NEW.pago_id || ' no tiene monto cobrado';
  END IF;
  IF NEW.cancelacion_id IS NOT NULL THEN
    SELECT t.compra_id, c.valor_reembolso INTO v_compra_tiquete, v_valor_cancelacion
      FROM cancelacion c JOIN tiquete t ON t.id = c.tiquete_id
     WHERE c.id = NEW.cancelacion_id;
    IF v_compra_tiquete IS DISTINCT FROM v_compra_pago THEN
      RAISE EXCEPTION USING ERRCODE = 'TI012',
        MESSAGE = 'El pago ' || NEW.pago_id || ' no corresponde a la compra del tiquete';
    END IF;
    IF NEW.valor <> v_valor_cancelacion THEN
      RAISE EXCEPTION USING ERRCODE = 'TI013',
        MESSAGE = 'El valor del reembolso no coincide con la cancelacion';
    END IF;
  END IF;
  -- RN-PAG-14: un reembolso por pago duplicado solo procede si el pago esta en revision (o ya rechazado
  -- tras el reembolso) y la misma compra tiene otro pago aprobado.
  IF NEW.motivo = 'pago_duplicado' THEN
    IF NOT EXISTS (SELECT 1 FROM pago d
                    WHERE d.id = NEW.pago_id AND d.estado IN ('en_revision','rechazado'))
       OR NOT EXISTS (SELECT 1 FROM pago a
                       WHERE a.compra_id = v_compra_pago AND a.estado = 'aprobado' AND a.id <> NEW.pago_id) THEN
      RAISE EXCEPTION USING ERRCODE = 'TI021',
        MESSAGE = 'El pago ' || NEW.pago_id || ' no duplica a otro pago aprobado';
    END IF;
  END IF;
  IF NEW.estado <> 'anulado' THEN
    SELECT COALESCE(sum(valor), 0) INTO v_comprometido
      FROM reembolso
     WHERE pago_id = NEW.pago_id AND estado <> 'anulado' AND id IS DISTINCT FROM NEW.id;
    IF v_comprometido + NEW.valor > v_monto THEN
      RAISE EXCEPTION USING ERRCODE = 'TI014',
        MESSAGE = 'Los reembolsos del pago ' || NEW.pago_id || ' superan lo cobrado';
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER trg_reembolso_valida BEFORE INSERT OR UPDATE OF valor, estado, pago_id, cancelacion_id
  ON reembolso FOR EACH ROW EXECUTE FUNCTION fn_reembolso_valida();
