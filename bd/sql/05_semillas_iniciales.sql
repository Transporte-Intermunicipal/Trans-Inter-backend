-- =====================================================================
-- Trans-Inter · 05_semillas_iniciales.sql
-- Datos base. IDEMPOTENTE: se puede re-ejecutar sin duplicar registros ni
-- pisar cambios hechos despues por el administrador (ON CONFLICT DO NOTHING).
-- Fuente: docs/04-diccionario-datos.md (v0.4) §11 y docs/01 §2.
--
-- NO contiene secretos: el administrador inicial se crea con un hash
-- INVALIDO a proposito (no es argon2 ni bcrypt), por lo que nadie puede
-- iniciar sesion con el hasta que el backend le asigne un hash real.
-- =====================================================================

-- ---------------------------------------------------------------------
-- 11.1 parametro_sistema (PAR-01 a PAR-21)
-- Tipos: entero | decimal | texto. valor NULL = "sin definir" (solo PAR-16, RN-FLO-08).
-- ---------------------------------------------------------------------
INSERT INTO parametro_sistema (clave, valor, tipo_dato, descripcion) VALUES
  ('reserva_duracion_min',            '10',   'entero',  'PAR-01 Duracion de la reserva de sillas (minutos)'),
  ('pago_gracia_min',                 '10',   'entero',  'PAR-02 Gracia por pago pendiente al vencer la reserva (minutos)'),
  ('venta_cierre_antes_min',          '30',   'entero',  'PAR-03 Cierre de venta antes de la salida (minutos)'),
  ('venta_anticipacion_max_dias',     '7',    'entero',  'PAR-04 Anticipacion maxima de venta (dias)'),
  ('compra_max_pasajeros',            '5',    'entero',  'PAR-05 Maximo de pasajeros por compra'),
  ('reservas_activas_max_usuario',    '1',    'entero',  'PAR-06 Reservas activas simultaneas por usuario'),
  ('viaje_margen_min',                '30',   'entero',  'PAR-07 Margen entre viajes de un mismo bus o conductor (minutos)'),
  ('abordaje_ventana_min',            '60',   'entero',  'PAR-08 Ventana de abordaje antes de la salida (minutos)'),
  ('viaje_inicio_anticipado_max_min', '15',   'entero',  'PAR-09 Inicio anticipado maximo de un viaje (minutos)'),
  ('pago_intentos_max',               '3',    'entero',  'PAR-10 Intentos de pago por reserva'),
  ('reembolso_reintentos_max',        '3',    'entero',  'PAR-11 Reintentos de un reembolso fallido'),
  ('login_intentos_max',              '5',    'entero',  'PAR-12 Intentos de login fallidos antes de bloquear'),
  ('login_bloqueo_min',               '15',   'entero',  'PAR-12 Duracion del bloqueo de cuenta (minutos)'),
  ('token_recuperacion_min',          '30',   'entero',  'PAR-13 Validez del token de recuperacion y de verificacion (minutos)'),
  ('token_acceso_min',                '30',   'entero',  'PAR-14 Vigencia del token de acceso (minutos)'),
  ('token_refresh_dias',              '7',    'entero',  'PAR-14 Vigencia del refresh token (dias)'),
  ('password_longitud_min',           '8',    'entero',  'PAR-15 Longitud minima de contrasena'),
  ('conduccion_max_horas_24h',        NULL,   'decimal', 'PAR-16 Maximo de horas de conduccion en 24 h. Sin valor por defecto: vacio = no se valida (RN-FLO-08)'),
  ('documentos_alerta_dias',          '30',   'entero',  'PAR-17 Alerta de vencimiento de documentos (dias antes)'),
  ('reprogramacion_umbral_min',       '30',   'entero',  'PAR-18 Cambio de horario que se considera reprogramacion (minutos)'),
  ('pasarela_espera_max_min',         '10',   'entero',  'PAR-19 Espera maxima de la respuesta de la pasarela (minutos)'),
  ('parada_duracion_min',             '20',   'entero',  'PAR-20 Duracion de cada parada de una ruta (minutos)'),
  ('licencias_habilitadas',           'C2,C3','texto',   'PAR-21 Categorias de licencia habilitadas para conducir buses, separadas por coma')
ON CONFLICT (clave) DO NOTHING;

-- ---------------------------------------------------------------------
-- 11.2 politica_reembolso: 1440/90, 120/50, 0/0 (vigentes)
-- El 100 % por cancelacion o reprogramacion de la empresa NO es una fila: lo fija cancelacion.regla_aplicada.
-- ---------------------------------------------------------------------
INSERT INTO politica_reembolso (minutos_minimos, porcentaje) VALUES
  (1440, 90),
  (120,  50),
  (0,    0)
ON CONFLICT (minutos_minimos) WHERE vigente_hasta IS NULL DO NOTHING;

-- ---------------------------------------------------------------------
-- Administrador inicial (RN-CUE-06). DATOS DE EJEMPLO: cambialos antes de desplegar.
--   * password_hash es un marcador, NO un hash valido: el login queda imposible hasta que el
--     backend (script de arranque o comando de administracion) asigne un hash argon2/bcrypt real.
--   * correo en example.com (dominio reservado, RFC 2606).
-- ---------------------------------------------------------------------
INSERT INTO usuario (tipo_documento, numero_documento, nombre, correo, password_hash, rol, estado, terminos_aceptados_en)
VALUES ('CC', '0000000000', 'Administrador Inicial', 'admin@example.com',
        '!SIN_CLAVE_ASIGNAR_HASH_EN_BACKEND', 'administrador', 'activo', now())
ON CONFLICT DO NOTHING;
