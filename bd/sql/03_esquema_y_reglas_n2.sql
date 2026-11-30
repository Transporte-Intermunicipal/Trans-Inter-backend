-- =====================================================================
-- Trans-Inter · 03_esquema_y_reglas_n2.sql
-- Capa de robustez (N2): sesion, documento_bus, reprogramacion_viaje,
-- auditoria y notificacion. Incluye columnas, indices, CHECK y los
-- triggers de actualizado_en de las tablas N2.
-- Fuente: docs/04-diccionario-datos.md (v0.4) §3.3, §5.3, §6.3, §10 y
--         docs/05-restricciones.md (v0.2) §6.6 (M4).
--
-- Ninguna tabla N1 depende de estas tablas (04 §12).
-- La inmutabilidad de auditoria (RN-AUD-02) esta en 04_funciones_y_vistas.sql.
-- =====================================================================

-- RN-CUE-09, RN-CUE-11: refresh tokens revocables.
CREATE TABLE sesion (
  id                  BIGINT GENERATED ALWAYS AS IDENTITY,
  usuario_id          BIGINT       NOT NULL,
  refresh_token_hash  VARCHAR(255) NOT NULL,
  expira_en           TIMESTAMPTZ  NOT NULL,
  revocada_en         TIMESTAMPTZ,
  ip                  VARCHAR(45),
  creado_en           TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en      TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_sesion PRIMARY KEY (id),
  CONSTRAINT fk_sesion_usuario_id FOREIGN KEY (usuario_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT uq_sesion_refresh_hash UNIQUE (refresh_token_hash),
  CONSTRAINT ck_sesion_vigencia CHECK (expira_en > creado_en)
);
CREATE INDEX ix_sesion_activas ON sesion (usuario_id) WHERE revocada_en IS NULL;

-- RN-FLO-03, RN-FLO-09: documentos del bus. Un bus acumula un documento por cada renovacion
-- (no hay UNIQUE (bus_id, tipo)).
CREATE TABLE documento_bus (
  id                 BIGINT GENERATED ALWAYS AS IDENTITY,
  bus_id             BIGINT      NOT NULL,
  tipo               VARCHAR(30) NOT NULL,
  numero             VARCHAR(50) NOT NULL,
  fecha_vencimiento  DATE        NOT NULL,
  creado_en          TIMESTAMPTZ NOT NULL DEFAULT now(),
  actualizado_en     TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT pk_documento_bus PRIMARY KEY (id),
  CONSTRAINT fk_documento_bus_bus_id FOREIGN KEY (bus_id) REFERENCES bus (id) ON DELETE RESTRICT,
  CONSTRAINT ck_documento_bus_tipo CHECK (tipo IN ('soat','revision_tecnomecanica','tarjeta_operacion'))
);
CREATE INDEX ix_documento_bus_vigencia ON documento_bus (bus_id, tipo, fecha_vencimiento DESC);
CREATE INDEX ix_documento_bus_vencimiento ON documento_bus (fecha_vencimiento);

-- RN-CVE-05, RN-CVE-07: historial de cambios de horario de un viaje (evento E9).
CREATE TABLE reprogramacion_viaje (
  id               BIGINT GENERATED ALWAYS AS IDENTITY,
  viaje_id         BIGINT       NOT NULL,
  salida_anterior  TIMESTAMPTZ  NOT NULL,
  salida_nueva     TIMESTAMPTZ  NOT NULL,
  motivo           VARCHAR(300) NOT NULL,
  usuario_id       BIGINT       NOT NULL,
  creado_en        TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en   TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_reprogramacion_viaje PRIMARY KEY (id),
  CONSTRAINT fk_reprogramacion_viaje_viaje_id   FOREIGN KEY (viaje_id)   REFERENCES viaje (id)   ON DELETE RESTRICT,
  CONSTRAINT fk_reprogramacion_viaje_usuario_id FOREIGN KEY (usuario_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT ck_reprogramacion_viaje_salidas CHECK (salida_nueva <> salida_anterior)
);
CREATE INDEX ix_reprogramacion_viaje_viaje ON reprogramacion_viaje (viaje_id, creado_en DESC);

-- RN-AUD-01..03: bitacora de solo insercion. Es la UNICA tabla sin actualizado_en (RN-DAT-04).
-- entidad_id no tiene llave foranea a proposito: apunta a cualquier tabla.
CREATE TABLE auditoria (
  id                  BIGINT GENERATED ALWAYS AS IDENTITY,
  actor_tipo          VARCHAR(20) NOT NULL,
  usuario_id          BIGINT,
  entidad             VARCHAR(50) NOT NULL,
  entidad_id          BIGINT      NOT NULL,
  accion              VARCHAR(50) NOT NULL,
  valores_anteriores  JSONB,
  valores_nuevos      JSONB,
  ip                  VARCHAR(45),
  creado_en           TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT pk_auditoria PRIMARY KEY (id),
  CONSTRAINT fk_auditoria_usuario_id FOREIGN KEY (usuario_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT ck_auditoria_actor_tipo CHECK (actor_tipo IN ('usuario','sistema','pasarela')),
  CONSTRAINT ck_auditoria_actor_usuario CHECK ((actor_tipo = 'usuario') = (usuario_id IS NOT NULL))
);
CREATE INDEX ix_auditoria_entidad ON auditoria (entidad, entidad_id, creado_en DESC);
CREATE INDEX ix_auditoria_usuario ON auditoria (usuario_id, creado_en DESC) WHERE usuario_id IS NOT NULL;
CREATE INDEX ix_auditoria_fecha ON auditoria (creado_en);

-- RN-NOT-01..04: cola de correos dentro de la misma base de datos (decision 6 de 03).
CREATE TABLE notificacion (
  id              BIGINT GENERATED ALWAYS AS IDENTITY,
  usuario_id      BIGINT,
  tipo            VARCHAR(40)  NOT NULL,
  destinatario    VARCHAR(254) NOT NULL,
  carga           JSONB        NOT NULL,
  estado          VARCHAR(20)  NOT NULL DEFAULT 'pendiente',
  intentos        INTEGER      NOT NULL DEFAULT 0,
  enviada_en      TIMESTAMPTZ,
  creado_en       TIMESTAMPTZ  NOT NULL DEFAULT now(),
  actualizado_en  TIMESTAMPTZ  NOT NULL DEFAULT now(),
  CONSTRAINT pk_notificacion PRIMARY KEY (id),
  CONSTRAINT fk_notificacion_usuario_id FOREIGN KEY (usuario_id) REFERENCES usuario (id) ON DELETE RESTRICT,
  CONSTRAINT ck_notificacion_tipo CHECK (tipo IN
    ('registro','recuperacion','compra_confirmada','cancelacion','reembolso','viaje_cancelado','viaje_reprogramado')),
  CONSTRAINT ck_notificacion_estado CHECK (estado IN ('pendiente','enviada','fallida')),
  CONSTRAINT ck_notificacion_intentos CHECK (intentos >= 0),
  CONSTRAINT ck_notificacion_enviada_en CHECK ((estado = 'enviada') = (enviada_en IS NOT NULL))
);
CREATE INDEX ix_notificacion_pendientes ON notificacion (creado_en) WHERE estado = 'pendiente';

-- actualizado_en en las tablas N2 (auditoria no lleva actualizado_en). Reusa fn_set_actualizado_en de 02.
DO $$
DECLARE
  v_tabla text;
BEGIN
  FOREACH v_tabla IN ARRAY ARRAY['sesion','documento_bus','reprogramacion_viaje','notificacion'] LOOP
    EXECUTE 'CREATE TRIGGER trg_' || v_tabla || '_actualizado_en BEFORE UPDATE ON '
         || quote_ident(v_tabla) || ' FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en()';
  END LOOP;
END $$;
