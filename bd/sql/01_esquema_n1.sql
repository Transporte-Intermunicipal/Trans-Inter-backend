-- =====================================================================
-- Trans-Inter · 01_esquema_n1.sql
-- Esquema fisico del nucleo (N1): 19 tablas.
-- Fuente: docs/04-diccionario-datos.md (v0.4) y docs/03-modelo-logico.md (v0.8).
--
-- Contenido:
--   * Tablas con PK BIGINT identity, FK ON DELETE RESTRICT, UNIQUE y CHECK de fila.
--   * Estados como VARCHAR + CHECK (RN-DAT-05), sin ENUM nativos.
--   * creado_en / actualizado_en TIMESTAMPTZ (RN-DAT-01, RN-DAT-04).
--   * Dinero NUMERIC(12,2) en COP (RN-DAT-02).
--   * Indices de consulta (los indices UNICOS PARCIALES van en 02).
--
-- Los hallazgos H9, H11 y H12 ya estan incorporados aqui:
--   H11: compra UNIQUE (id, viaje_id) y FK compuesta tiquete -> compra.
--   H12: precios, total y valor de pago en pesos enteros.
-- =====================================================================

-- Zona horaria de la base de datos: UTC (04 §2.2, RN-VIA-14).
-- Si el rol no es dueño de la base, se avisa y se continua: la sesion usa UTC igualmente.
SET timezone TO 'UTC';
DO $$
BEGIN
  EXECUTE 'ALTER DATABASE ' || quote_ident(current_database()) || ' SET timezone TO ''UTC''';
EXCEPTION WHEN insufficient_privilege THEN
  RAISE NOTICE 'No se pudo fijar timezone=UTC a nivel de base de datos (falta ser dueño). Hazlo manualmente.';
END $$;

-- ---------------------------------------------------------------------
-- Cuentas
-- ---------------------------------------------------------------------

CREATE TABLE usuario (
  id                      BIGINT GENERATED ALWAYS AS IDENTITY,
  tipo_documento          VARCHAR(10)  NOT NULL,
  numero_documento        VARCHAR(20)  NOT NULL,
  nombre                  VARCHAR(150) NOT NULL,
  correo                  VARCHAR(254) NOT NULL,
  telefono                VARCHAR(20),
  password_hash           VARCHAR(255) NOT NULL,
  rol                     VARCHAR(20)  NOT NULL DEFAULT 'pasajero',
  estado                  VARCHAR(30)  NOT NULL,
  intentos_fallidos       INTEGER      NOT NULL DEFAULT 0,
  bloqueado_hasta         TIMESTAMPTZ,
  ultimo_login_en         TIMESTAMPTZ,
  terminos_aceptados_en   TIMESTAMPTZ  NOT NULL,
  creado_en               TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en          TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_usuario PRIMARY KEY (id),
  CONSTRAINT uq_usuario_documento UNIQUE (tipo_documento, numero_documento),
  CONSTRAINT ck_usuario_tipo_documento CHECK (tipo_documento IN ('CC','CE','PAS')),
  CONSTRAINT ck_usuario_rol CHECK (rol IN ('pasajero','operador','administrador')),
  CONSTRAINT ck_usuario_estado CHECK (estado IN ('pendiente_verificacion','activo','inactivo')),
  CONSTRAINT ck_usuario_intentos CHECK (intentos_fallidos >= 0),
  CONSTRAINT ck_usuario_correo CHECK (correo ~ '^[^@[:space:]]+@[^@[:space:]]+$')
);
-- RN-CUE-03: correo unico sin distinguir mayusculas.
CREATE UNIQUE INDEX uq_usuario_correo_lower ON usuario (lower(correo));

CREATE TABLE token_usuario (
  id              BIGINT GENERATED ALWAYS AS IDENTITY,
  usuario_id      BIGINT       NOT NULL,
  tipo            VARCHAR(20)  NOT NULL,
  token_hash      VARCHAR(255) NOT NULL,
  expira_en       TIMESTAMPTZ  NOT NULL,
  usado_en        TIMESTAMPTZ,
  creado_en       TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en  TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_token_usuario PRIMARY KEY (id),
  CONSTRAINT fk_token_usuario_usuario_id FOREIGN KEY (usuario_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT uq_token_usuario_hash UNIQUE (token_hash),
  CONSTRAINT ck_token_usuario_tipo CHECK (tipo IN ('recuperacion','verificacion')),
  CONSTRAINT ck_token_usuario_vigencia CHECK (expira_en > creado_en)
);
CREATE INDEX ix_token_usuario_pendientes ON token_usuario (usuario_id, tipo) WHERE usado_en IS NULL;

-- ---------------------------------------------------------------------
-- Catalogo
-- ---------------------------------------------------------------------

CREATE TABLE terminal (
  id              BIGINT GENERATED ALWAYS AS IDENTITY,
  nombre          VARCHAR(120) NOT NULL,
  ciudad          VARCHAR(100) NOT NULL,
  departamento    VARCHAR(100) NOT NULL,
  direccion       VARCHAR(200) NOT NULL,
  estado          VARCHAR(20)  NOT NULL DEFAULT 'activa',
  creado_en       TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en  TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_terminal PRIMARY KEY (id),
  CONSTRAINT uq_terminal_ciudad_nombre UNIQUE (ciudad, nombre),
  CONSTRAINT ck_terminal_estado CHECK (estado IN ('activa','inactiva'))
);

CREATE TABLE ruta (
  id                     BIGINT GENERATED ALWAYS AS IDENTITY,
  terminal_origen_id     BIGINT        NOT NULL,
  terminal_destino_id    BIGINT        NOT NULL,
  distancia_km           NUMERIC(8,2)  NOT NULL,
  duracion_estimada_min  INTEGER       NOT NULL,
  precio                 NUMERIC(12,2) NOT NULL,
  estado                 VARCHAR(20)   NOT NULL DEFAULT 'activa',
  creado_en              TIMESTAMPTZ   NOT NULL DEFAULT now(),
  actualizado_en         TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT pk_ruta PRIMARY KEY (id),
  CONSTRAINT fk_ruta_terminal_origen_id  FOREIGN KEY (terminal_origen_id)  REFERENCES terminal (id) ON DELETE RESTRICT,
  CONSTRAINT fk_ruta_terminal_destino_id FOREIGN KEY (terminal_destino_id) REFERENCES terminal (id) ON DELETE RESTRICT,
  CONSTRAINT ck_ruta_terminales CHECK (terminal_origen_id <> terminal_destino_id),
  CONSTRAINT ck_ruta_distancia CHECK (distancia_km > 0),
  CONSTRAINT ck_ruta_duracion CHECK (duracion_estimada_min > 0),
  CONSTRAINT ck_ruta_precio CHECK (precio > 0),
  CONSTRAINT ck_ruta_precio_entero CHECK (precio = round(precio, 0)),
  CONSTRAINT ck_ruta_estado CHECK (estado IN ('activa','inactiva'))
);
CREATE INDEX ix_ruta_origen_destino ON ruta (terminal_origen_id, terminal_destino_id);
CREATE INDEX ix_ruta_destino ON ruta (terminal_destino_id);

CREATE TABLE parada_ruta (
  id                    BIGINT GENERATED ALWAYS AS IDENTITY,
  ruta_id               BIGINT       NOT NULL,
  orden                 INTEGER      NOT NULL,
  tipo                  VARCHAR(20)  NOT NULL,
  nombre                VARCHAR(150) NOT NULL,
  terminal_id           BIGINT,
  minutos_desde_origen  INTEGER      NOT NULL,
  creado_en             TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en        TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_parada_ruta PRIMARY KEY (id),
  CONSTRAINT fk_parada_ruta_ruta_id     FOREIGN KEY (ruta_id)     REFERENCES ruta (id)     ON DELETE RESTRICT,
  CONSTRAINT fk_parada_ruta_terminal_id FOREIGN KEY (terminal_id) REFERENCES terminal (id) ON DELETE RESTRICT,
  CONSTRAINT uq_parada_ruta_orden UNIQUE (ruta_id, orden),
  CONSTRAINT ck_parada_ruta_orden CHECK (orden >= 1),
  CONSTRAINT ck_parada_ruta_tipo CHECK (tipo IN ('planilla','descanso')),
  CONSTRAINT ck_parada_ruta_minutos CHECK (minutos_desde_origen > 0)
);
CREATE INDEX ix_parada_ruta_terminal ON parada_ruta (terminal_id) WHERE terminal_id IS NOT NULL;

-- ---------------------------------------------------------------------
-- Flota
-- ---------------------------------------------------------------------

CREATE TABLE bus (
  id                  BIGINT GENERATED ALWAYS AS IDENTITY,
  placa               VARCHAR(10)  NOT NULL,
  modelo              VARCHAR(100) NOT NULL,
  terminal_actual_id  BIGINT       NOT NULL,
  estado              VARCHAR(20)  NOT NULL DEFAULT 'activo',
  creado_en           TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en      TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_bus PRIMARY KEY (id),
  CONSTRAINT fk_bus_terminal_actual_id FOREIGN KEY (terminal_actual_id) REFERENCES terminal (id) ON DELETE RESTRICT,
  CONSTRAINT uq_bus_placa UNIQUE (placa),
  CONSTRAINT ck_bus_placa CHECK (placa = upper(placa)),
  CONSTRAINT ck_bus_estado CHECK (estado IN ('activo','mantenimiento','inactivo'))
);
CREATE INDEX ix_bus_ubicacion ON bus (terminal_actual_id, estado);

CREATE TABLE silla (
  id              BIGINT GENERATED ALWAYS AS IDENTITY,
  bus_id          BIGINT      NOT NULL,
  numero          VARCHAR(10) NOT NULL,
  tipo            VARCHAR(20) NOT NULL DEFAULT 'estandar',
  creado_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
  actualizado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT pk_silla PRIMARY KEY (id),
  CONSTRAINT fk_silla_bus_id FOREIGN KEY (bus_id) REFERENCES bus (id) ON DELETE RESTRICT,
  CONSTRAINT uq_silla_bus_numero UNIQUE (bus_id, numero),
  CONSTRAINT ck_silla_tipo CHECK (tipo IN ('estandar'))
);

CREATE TABLE conductor (
  id                    BIGINT GENERATED ALWAYS AS IDENTITY,
  tipo_documento        VARCHAR(10)  NOT NULL,
  numero_documento      VARCHAR(20)  NOT NULL,
  nombre                VARCHAR(150) NOT NULL,
  telefono              VARCHAR(20),
  numero_licencia       VARCHAR(30)  NOT NULL,
  categoria_licencia    VARCHAR(10)  NOT NULL,
  vencimiento_licencia  DATE         NOT NULL,
  estado                VARCHAR(20)  NOT NULL DEFAULT 'activo',
  creado_en             TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en        TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_conductor PRIMARY KEY (id),
  CONSTRAINT uq_conductor_documento UNIQUE (tipo_documento, numero_documento),
  CONSTRAINT ck_conductor_tipo_documento CHECK (tipo_documento IN ('CC','CE','PAS')),
  CONSTRAINT ck_conductor_estado CHECK (estado IN ('activo','inactivo','suspendido'))
);
CREATE INDEX ix_conductor_vencimiento ON conductor (vencimiento_licencia);

-- ---------------------------------------------------------------------
-- Viajes
-- ---------------------------------------------------------------------

CREATE TABLE viaje (
  id                  BIGINT GENERATED ALWAYS AS IDENTITY,
  ruta_id             BIGINT       NOT NULL,
  bus_id              BIGINT       NOT NULL,
  conductor_id        BIGINT       NOT NULL,
  salida_programada   TIMESTAMPTZ  NOT NULL,
  llegada_estimada    TIMESTAMPTZ  NOT NULL,
  bloqueo_hasta       TIMESTAMPTZ  NOT NULL,
  salida_real         TIMESTAMPTZ,
  llegada_real        TIMESTAMPTZ,
  estado              VARCHAR(20)  NOT NULL DEFAULT 'programado',
  creado_por_id       BIGINT       NOT NULL,
  motivo_cancelacion  VARCHAR(300),
  cancelado_por_id    BIGINT,
  cancelado_en        TIMESTAMPTZ,
  creado_en           TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en      TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_viaje PRIMARY KEY (id),
  CONSTRAINT fk_viaje_ruta_id         FOREIGN KEY (ruta_id)          REFERENCES ruta (id)      ON DELETE RESTRICT,
  CONSTRAINT fk_viaje_bus_id          FOREIGN KEY (bus_id)           REFERENCES bus (id)       ON DELETE RESTRICT,
  CONSTRAINT fk_viaje_conductor_id    FOREIGN KEY (conductor_id)     REFERENCES conductor (id) ON DELETE RESTRICT,
  CONSTRAINT fk_viaje_creado_por_id   FOREIGN KEY (creado_por_id)    REFERENCES usuario (id)   ON DELETE RESTRICT,
  CONSTRAINT fk_viaje_cancelado_por_id FOREIGN KEY (cancelado_por_id) REFERENCES usuario (id)  ON DELETE RESTRICT,
  CONSTRAINT ck_viaje_estado CHECK (estado IN ('programado','en_curso','finalizado','cancelado')),
  CONSTRAINT ck_viaje_llegada_estimada CHECK (llegada_estimada > salida_programada),
  CONSTRAINT ck_viaje_bloqueo CHECK (bloqueo_hasta >= llegada_estimada),
  -- INV-08: en_curso y finalizado tienen salida_real; finalizado tiene llegada_real.
  CONSTRAINT ck_viaje_tiempos_reales CHECK (
    ((estado IN ('en_curso','finalizado')) = (salida_real IS NOT NULL))
    AND ((estado = 'finalizado') = (llegada_real IS NOT NULL))
  ),
  CONSTRAINT ck_viaje_llegada_real CHECK (llegada_real IS NULL OR llegada_real >= salida_real),
  -- RN-CVE-01, RN-CVE-07: los datos de cancelacion existen si y solo si el viaje esta cancelado.
  CONSTRAINT ck_viaje_cancelacion CHECK (
    ((estado = 'cancelado') = (motivo_cancelacion IS NOT NULL AND cancelado_por_id IS NOT NULL AND cancelado_en IS NOT NULL))
    AND (estado = 'cancelado' OR (motivo_cancelacion IS NULL AND cancelado_por_id IS NULL AND cancelado_en IS NULL))
  )
);
CREATE INDEX ix_viaje_busqueda ON viaje (ruta_id, salida_programada) WHERE estado = 'programado';
CREATE INDEX ix_viaje_estado_salida ON viaje (estado, salida_programada);
CREATE INDEX ix_viaje_bus ON viaje (bus_id, salida_programada) WHERE estado <> 'cancelado';
CREATE INDEX ix_viaje_conductor ON viaje (conductor_id, salida_programada) WHERE estado <> 'cancelado';

CREATE TABLE silla_viaje (
  id              BIGINT GENERATED ALWAYS AS IDENTITY,
  viaje_id        BIGINT      NOT NULL,
  silla_id        BIGINT      NOT NULL,
  estado          VARCHAR(20) NOT NULL DEFAULT 'disponible',
  creado_en       TIMESTAMPTZ NOT NULL DEFAULT now(),
  actualizado_en  TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT pk_silla_viaje PRIMARY KEY (id),
  CONSTRAINT fk_silla_viaje_viaje_id FOREIGN KEY (viaje_id) REFERENCES viaje (id) ON DELETE RESTRICT,
  CONSTRAINT fk_silla_viaje_silla_id FOREIGN KEY (silla_id) REFERENCES silla (id) ON DELETE RESTRICT,
  CONSTRAINT uq_silla_viaje_viaje_silla UNIQUE (viaje_id, silla_id),
  -- Destino de la FK compuesta de tiquete (garantiza que tiquete.viaje_id coincide con el de su silla).
  CONSTRAINT uq_silla_viaje_viaje_id UNIQUE (viaje_id, id),
  CONSTRAINT ck_silla_viaje_estado CHECK (estado IN ('disponible','reservada','ocupada'))
);
CREATE INDEX ix_silla_viaje_estado ON silla_viaje (viaje_id, estado);

-- ---------------------------------------------------------------------
-- Ventas
-- ---------------------------------------------------------------------

CREATE TABLE compra (
  id              BIGINT GENERATED ALWAYS AS IDENTITY,
  usuario_id      BIGINT        NOT NULL,
  viaje_id        BIGINT        NOT NULL,
  total           NUMERIC(12,2) NOT NULL,
  estado          VARCHAR(30)   NOT NULL DEFAULT 'pendiente',
  pagada_en       TIMESTAMPTZ,
  creado_en       TIMESTAMPTZ   NOT NULL DEFAULT now(),
  actualizado_en  TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT pk_compra PRIMARY KEY (id),
  CONSTRAINT fk_compra_usuario_id FOREIGN KEY (usuario_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT fk_compra_viaje_id   FOREIGN KEY (viaje_id)   REFERENCES viaje (id)   ON DELETE RESTRICT,
  CONSTRAINT ck_compra_total CHECK (total > 0),
  CONSTRAINT ck_compra_total_entero CHECK (total = round(total, 0)),
  -- H11: destino de la FK compuesta de tiquete (INV-03).
  CONSTRAINT uq_compra_id_viaje UNIQUE (id, viaje_id),
  CONSTRAINT ck_compra_estado CHECK (estado IN ('pendiente','pagada','parcialmente_cancelada','cancelada','expirada','abandonada')),
  CONSTRAINT ck_compra_pagada_en CHECK ((estado IN ('pagada','parcialmente_cancelada','cancelada')) = (pagada_en IS NOT NULL))
);
CREATE INDEX ix_compra_usuario ON compra (usuario_id, creado_en DESC);
CREATE INDEX ix_compra_viaje ON compra (viaje_id, estado);
CREATE INDEX ix_compra_pendientes ON compra (usuario_id) WHERE estado = 'pendiente';

CREATE TABLE reserva (
  id                BIGINT GENERATED ALWAYS AS IDENTITY,
  compra_id         BIGINT      NOT NULL,
  fecha_expiracion  TIMESTAMPTZ NOT NULL,
  estado            VARCHAR(20) NOT NULL DEFAULT 'activa',
  motivo_cierre     VARCHAR(30),
  cerrada_en        TIMESTAMPTZ,
  creado_en         TIMESTAMPTZ NOT NULL DEFAULT now(),
  actualizado_en    TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT pk_reserva PRIMARY KEY (id),
  CONSTRAINT fk_reserva_compra_id FOREIGN KEY (compra_id) REFERENCES compra (id) ON DELETE RESTRICT,
  CONSTRAINT uq_reserva_compra_id UNIQUE (compra_id),
  CONSTRAINT ck_reserva_estado CHECK (estado IN ('activa','confirmada','expirada','liberada')),
  CONSTRAINT ck_reserva_motivo_cierre CHECK (
    ((estado = 'liberada') = (motivo_cierre IS NOT NULL))
    AND (motivo_cierre IS NULL OR motivo_cierre IN ('voluntaria','intentos_agotados','viaje_cancelado'))
  ),
  CONSTRAINT ck_reserva_cerrada_en CHECK ((estado = 'activa') = (cerrada_en IS NULL))
);
CREATE INDEX ix_reserva_activas ON reserva (fecha_expiracion) WHERE estado = 'activa';

CREATE TABLE detalle_reserva (
  id                         BIGINT GENERATED ALWAYS AS IDENTITY,
  reserva_id                 BIGINT        NOT NULL,
  silla_viaje_id             BIGINT        NOT NULL,
  pasajero_nombre            VARCHAR(150)  NOT NULL,
  pasajero_tipo_documento    VARCHAR(10)   NOT NULL,
  pasajero_numero_documento  VARCHAR(20)   NOT NULL,
  precio                     NUMERIC(12,2) NOT NULL,
  activo                     BOOLEAN       NOT NULL DEFAULT true,
  creado_en                  TIMESTAMPTZ   NOT NULL DEFAULT now(),
  actualizado_en             TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT pk_detalle_reserva PRIMARY KEY (id),
  CONSTRAINT fk_detalle_reserva_reserva_id     FOREIGN KEY (reserva_id)     REFERENCES reserva (id)     ON DELETE RESTRICT,
  CONSTRAINT fk_detalle_reserva_silla_viaje_id FOREIGN KEY (silla_viaje_id) REFERENCES silla_viaje (id) ON DELETE RESTRICT,
  CONSTRAINT uq_detalle_reserva_silla UNIQUE (reserva_id, silla_viaje_id),
  CONSTRAINT ck_detalle_reserva_tipo_documento CHECK (pasajero_tipo_documento IN ('CC','TI','CE','PAS','RC')),
  CONSTRAINT ck_detalle_reserva_precio CHECK (precio > 0),
  CONSTRAINT ck_detalle_reserva_precio_entero CHECK (precio = round(precio, 0))
);
CREATE INDEX ix_detalle_reserva_silla ON detalle_reserva (silla_viaje_id);

CREATE TABLE tiquete (
  id                         BIGINT GENERATED ALWAYS AS IDENTITY,
  compra_id                  BIGINT        NOT NULL,
  viaje_id                   BIGINT        NOT NULL,
  silla_viaje_id             BIGINT        NOT NULL,
  codigo                     VARCHAR(40)   NOT NULL,
  pasajero_nombre            VARCHAR(150)  NOT NULL,
  pasajero_tipo_documento    VARCHAR(10)   NOT NULL,
  pasajero_numero_documento  VARCHAR(20)   NOT NULL,
  precio                     NUMERIC(12,2) NOT NULL,
  estado                     VARCHAR(30)   NOT NULL DEFAULT 'emitido',
  abordado_en                TIMESTAMPTZ,
  abordado_por_id            BIGINT,
  creado_en                  TIMESTAMPTZ   NOT NULL DEFAULT now(),
  actualizado_en             TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT pk_tiquete PRIMARY KEY (id),
  -- INV-03 (H11): todos los tiquetes de una compra son del mismo viaje. Reemplaza la FK simple a compra.
  CONSTRAINT fk_tiquete_compra_viaje FOREIGN KEY (compra_id, viaje_id)
    REFERENCES compra (id, viaje_id) ON DELETE RESTRICT,
  -- tiquete.viaje_id coincide con el viaje de su silla. Reemplaza la FK simple a silla_viaje.
  CONSTRAINT fk_tiquete_viaje_silla FOREIGN KEY (viaje_id, silla_viaje_id)
    REFERENCES silla_viaje (viaje_id, id) ON DELETE RESTRICT,
  CONSTRAINT fk_tiquete_abordado_por_id FOREIGN KEY (abordado_por_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT uq_tiquete_codigo UNIQUE (codigo),
  CONSTRAINT ck_tiquete_estado CHECK (estado IN ('emitido','abordado','no_presentado','cancelado','cancelado_por_empresa')),
  CONSTRAINT ck_tiquete_tipo_documento CHECK (pasajero_tipo_documento IN ('CC','TI','CE','PAS','RC')),
  CONSTRAINT ck_tiquete_precio CHECK (precio > 0),
  CONSTRAINT ck_tiquete_precio_entero CHECK (precio = round(precio, 0)),
  CONSTRAINT ck_tiquete_abordaje CHECK (
    ((estado = 'abordado') = (abordado_en IS NOT NULL))
    AND ((abordado_en IS NULL) = (abordado_por_id IS NULL))
  )
);
CREATE INDEX ix_tiquete_compra ON tiquete (compra_id);
CREATE INDEX ix_tiquete_viaje_estado ON tiquete (viaje_id, estado);
CREATE INDEX ix_tiquete_silla_viaje ON tiquete (silla_viaje_id);
CREATE INDEX ix_tiquete_documento ON tiquete (pasajero_tipo_documento, pasajero_numero_documento);

CREATE TABLE cancelacion (
  id                    BIGINT GENERATED ALWAYS AS IDENTITY,
  tiquete_id            BIGINT        NOT NULL,
  origen                VARCHAR(20)   NOT NULL,
  regla_aplicada        VARCHAR(30)   NOT NULL,
  solicitada_por_id     BIGINT        NOT NULL,
  minutos_antelacion    INTEGER       NOT NULL,
  porcentaje_reembolso  NUMERIC(5,2)  NOT NULL,
  valor_reembolso       NUMERIC(12,2) NOT NULL,
  creado_en             TIMESTAMPTZ   NOT NULL DEFAULT now(),
  actualizado_en        TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT pk_cancelacion PRIMARY KEY (id),
  CONSTRAINT fk_cancelacion_tiquete_id        FOREIGN KEY (tiquete_id)        REFERENCES tiquete (id) ON DELETE RESTRICT,
  CONSTRAINT fk_cancelacion_solicitada_por_id FOREIGN KEY (solicitada_por_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT uq_cancelacion_tiquete_id UNIQUE (tiquete_id),
  CONSTRAINT ck_cancelacion_origen CHECK (origen IN ('usuario','empresa')),
  CONSTRAINT ck_cancelacion_regla CHECK (regla_aplicada IN ('estandar','reprogramacion','cancelacion_viaje')),
  CONSTRAINT ck_cancelacion_origen_regla CHECK ((origen = 'empresa') = (regla_aplicada = 'cancelacion_viaje')),
  CONSTRAINT ck_cancelacion_porcentaje CHECK (porcentaje_reembolso BETWEEN 0 AND 100),
  CONSTRAINT ck_cancelacion_cien CHECK (regla_aplicada = 'estandar' OR porcentaje_reembolso = 100),
  CONSTRAINT ck_cancelacion_valor CHECK (valor_reembolso >= 0 AND valor_reembolso = round(valor_reembolso, 0)),
  CONSTRAINT ck_cancelacion_antelacion CHECK (origen = 'empresa' OR minutos_antelacion >= 0)
);

-- ---------------------------------------------------------------------
-- Pagos y reembolsos
-- ---------------------------------------------------------------------

CREATE TABLE pago (
  id                  BIGINT GENERATED ALWAYS AS IDENTITY,
  compra_id           BIGINT        NOT NULL,
  referencia_externa  VARCHAR(100)  NOT NULL,
  metodo              VARCHAR(10)   NOT NULL,
  valor               NUMERIC(12,2) NOT NULL,
  monto_pasarela      NUMERIC(12,2),
  estado              VARCHAR(20)   NOT NULL DEFAULT 'pendiente',
  numero_intento      INTEGER       NOT NULL,
  fecha_expiracion    TIMESTAMPTZ   NOT NULL,
  fecha_pago          TIMESTAMPTZ,
  respuesta_pasarela  JSONB,
  creado_en           TIMESTAMPTZ   NOT NULL DEFAULT now(),
  actualizado_en      TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT pk_pago PRIMARY KEY (id),
  CONSTRAINT fk_pago_compra_id FOREIGN KEY (compra_id) REFERENCES compra (id) ON DELETE RESTRICT,
  CONSTRAINT uq_pago_referencia_externa UNIQUE (referencia_externa),
  CONSTRAINT uq_pago_compra_intento UNIQUE (compra_id, numero_intento),
  CONSTRAINT ck_pago_metodo CHECK (metodo IN ('tarjeta','pse')),
  CONSTRAINT ck_pago_estado CHECK (estado IN ('pendiente','aprobado','rechazado','expirado','en_revision')),
  CONSTRAINT ck_pago_valor CHECK (valor > 0),
  CONSTRAINT ck_pago_valor_entero CHECK (valor = round(valor, 0)),
  CONSTRAINT ck_pago_monto_pasarela CHECK (monto_pasarela IS NULL OR monto_pasarela > 0),
  CONSTRAINT ck_pago_monto_aprobado CHECK (estado <> 'aprobado' OR monto_pasarela IS NOT NULL),
  CONSTRAINT ck_pago_intento CHECK (numero_intento >= 1),
  CONSTRAINT ck_pago_vigencia CHECK (fecha_expiracion > creado_en),
  CONSTRAINT ck_pago_fecha_pago CHECK (estado <> 'aprobado' OR fecha_pago IS NOT NULL)
);
CREATE INDEX ix_pago_pendientes ON pago (fecha_expiracion) WHERE estado = 'pendiente';
CREATE INDEX ix_pago_en_revision ON pago (creado_en) WHERE estado = 'en_revision';

CREATE TABLE reembolso (
  id                  BIGINT GENERATED ALWAYS AS IDENTITY,
  pago_id             BIGINT        NOT NULL,
  cancelacion_id      BIGINT,
  motivo              VARCHAR(30)   NOT NULL,
  valor               NUMERIC(12,2) NOT NULL,
  estado              VARCHAR(20)   NOT NULL DEFAULT 'pendiente',
  referencia_externa  VARCHAR(100),
  intentos            INTEGER       NOT NULL DEFAULT 0,
  fecha_solicitud     TIMESTAMPTZ,
  fecha_resolucion    TIMESTAMPTZ,
  creado_en           TIMESTAMPTZ   NOT NULL DEFAULT now(),
  actualizado_en      TIMESTAMPTZ   NOT NULL DEFAULT now(),
  CONSTRAINT pk_reembolso PRIMARY KEY (id),
  CONSTRAINT fk_reembolso_pago_id        FOREIGN KEY (pago_id)        REFERENCES pago (id)        ON DELETE RESTRICT,
  CONSTRAINT fk_reembolso_cancelacion_id FOREIGN KEY (cancelacion_id) REFERENCES cancelacion (id) ON DELETE RESTRICT,
  CONSTRAINT uq_reembolso_cancelacion_id UNIQUE (cancelacion_id),
  CONSTRAINT uq_reembolso_referencia_externa UNIQUE (referencia_externa),
  CONSTRAINT ck_reembolso_motivo CHECK (motivo IN
    ('cancelacion_usuario','cancelacion_empresa','pago_tardio','monto_inconsistente','pago_duplicado')),
  CONSTRAINT ck_reembolso_motivo_cancelacion CHECK (
    (motivo IN ('cancelacion_usuario','cancelacion_empresa')) = (cancelacion_id IS NOT NULL)),
  CONSTRAINT ck_reembolso_estado CHECK (estado IN ('pendiente','solicitado','aprobado','fallido','en_revision','anulado')),
  CONSTRAINT ck_reembolso_valor CHECK (valor > 0),
  CONSTRAINT ck_reembolso_intentos CHECK (intentos >= 0),
  CONSTRAINT ck_reembolso_fechas CHECK (
    ((estado = 'pendiente') = (fecha_solicitud IS NULL))
    AND ((estado IN ('aprobado','anulado')) = (fecha_resolucion IS NOT NULL))
  )
);
CREATE INDEX ix_reembolso_pago ON reembolso (pago_id);
CREATE INDEX ix_reembolso_abiertos ON reembolso (estado, creado_en) WHERE estado IN ('pendiente','fallido','en_revision');

-- ---------------------------------------------------------------------
-- Configuracion
-- ---------------------------------------------------------------------

CREATE TABLE parametro_sistema (
  clave               VARCHAR(60)  NOT NULL,
  valor               VARCHAR(100),
  tipo_dato           VARCHAR(20)  NOT NULL,
  descripcion         VARCHAR(200) NOT NULL,
  actualizado_por_id  BIGINT,
  creado_en           TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en      TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_parametro_sistema PRIMARY KEY (clave),
  CONSTRAINT fk_parametro_sistema_actualizado_por_id FOREIGN KEY (actualizado_por_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT ck_parametro_sistema_tipo_dato CHECK (tipo_dato IN ('entero','decimal','texto')),
  CONSTRAINT ck_parametro_sistema_valor CHECK (
    valor IS NULL
    OR tipo_dato = 'texto'
    OR (tipo_dato = 'entero'  AND valor ~ '^-?[0-9]+$')
    OR (tipo_dato = 'decimal' AND valor ~ '^-?[0-9]+(\.[0-9]+)?$')
  )
);

CREATE TABLE politica_reembolso (
  id               BIGINT GENERATED ALWAYS AS IDENTITY,
  minutos_minimos  INTEGER      NOT NULL,
  porcentaje       NUMERIC(5,2) NOT NULL,
  vigente_desde    TIMESTAMPTZ  NOT NULL DEFAULT now(),
  vigente_hasta    TIMESTAMPTZ,
  creado_en        TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en   TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_politica_reembolso PRIMARY KEY (id),
  CONSTRAINT ck_politica_reembolso_minutos CHECK (minutos_minimos >= 0),
  CONSTRAINT ck_politica_reembolso_porcentaje CHECK (porcentaje BETWEEN 0 AND 100),
  CONSTRAINT ck_politica_reembolso_vigencia CHECK (vigente_hasta IS NULL OR vigente_hasta > vigente_desde)
);
-- La unicidad de la politica vigente (RN-DAT-08) es un indice unico parcial: va en 02.
