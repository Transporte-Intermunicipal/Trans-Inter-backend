"""esquema_inicial

Revision ID: 95668379dcaa
Revises: 
Create Date: 2026-12-02 18:27:32.116934

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '95668379dcaa'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
    op.execute("""
    DO $$
    BEGIN
      EXECUTE 'ALTER DATABASE ' || quote_ident(current_database()) || ' SET timezone TO ''UTC''';
    EXCEPTION WHEN insufficient_privilege THEN
      RAISE NOTICE 'No se pudo fijar timezone=UTC a nivel de base de datos.';
    END $$;
    """)
    op.create_table('conductor',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('tipo_documento', sa.String(length=10), nullable=False),
    sa.Column('numero_documento', sa.String(length=20), nullable=False),
    sa.Column('nombre', sa.String(length=150), nullable=False),
    sa.Column('telefono', sa.String(length=20), nullable=True),
    sa.Column('numero_licencia', sa.String(length=30), nullable=False),
    sa.Column('categoria_licencia', sa.String(length=10), nullable=False),
    sa.Column('vencimiento_licencia', sa.Date(), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'activo'"), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("estado IN ('activo','inactivo','suspendido')", name='ck_conductor_estado'),
    sa.CheckConstraint("tipo_documento IN ('CC','CE','PAS')", name='ck_conductor_tipo_documento'),
    sa.PrimaryKeyConstraint('id', name='pk_conductor'),
    sa.UniqueConstraint('tipo_documento', 'numero_documento', name='uq_conductor_documento')
    )
    op.create_index('ix_conductor_vencimiento', 'conductor', ['vencimiento_licencia'], unique=False)
    op.create_table('politica_reembolso',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('minutos_minimos', sa.Integer(), nullable=False),
    sa.Column('porcentaje', sa.Numeric(precision=5, scale=2), nullable=False),
    sa.Column('vigente_desde', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('vigente_hasta', sa.DateTime(timezone=True), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('minutos_minimos >= 0', name='ck_politica_reembolso_minutos'),
    sa.CheckConstraint('porcentaje BETWEEN 0 AND 100', name='ck_politica_reembolso_porcentaje'),
    sa.CheckConstraint('vigente_hasta IS NULL OR vigente_hasta > vigente_desde', name='ck_politica_reembolso_vigencia'),
    sa.PrimaryKeyConstraint('id', name='pk_politica_reembolso')
    )
    op.create_index('uq_politica_reembolso_vigente', 'politica_reembolso', ['minutos_minimos'], unique=True, postgresql_where=sa.text('vigente_hasta IS NULL'))
    op.create_table('terminal',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('nombre', sa.String(length=120), nullable=False),
    sa.Column('ciudad', sa.String(length=100), nullable=False),
    sa.Column('departamento', sa.String(length=100), nullable=False),
    sa.Column('direccion', sa.String(length=200), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'activa'"), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("estado IN ('activa','inactiva')", name='ck_terminal_estado'),
    sa.PrimaryKeyConstraint('id', name='pk_terminal'),
    sa.UniqueConstraint('ciudad', 'nombre', name='uq_terminal_ciudad_nombre')
    )
    op.create_table('usuario',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('tipo_documento', sa.String(length=10), nullable=False),
    sa.Column('numero_documento', sa.String(length=20), nullable=False),
    sa.Column('nombre', sa.String(length=150), nullable=False),
    sa.Column('correo', sa.String(length=254), nullable=False),
    sa.Column('telefono', sa.String(length=20), nullable=True),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('rol', sa.String(length=20), server_default=sa.text("'pasajero'"), nullable=False),
    sa.Column('estado', sa.String(length=30), nullable=False),
    sa.Column('intentos_fallidos', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('bloqueado_hasta', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ultimo_login_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('terminos_aceptados_en', sa.DateTime(timezone=True), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("correo ~ '^[^@[:space:]]+@[^@[:space:]]+$'", name='ck_usuario_correo'),
    sa.CheckConstraint("estado IN ('pendiente_verificacion','activo','inactivo')", name='ck_usuario_estado'),
    sa.CheckConstraint("rol IN ('pasajero','operador','administrador')", name='ck_usuario_rol'),
    sa.CheckConstraint("tipo_documento IN ('CC','CE','PAS')", name='ck_usuario_tipo_documento'),
    sa.CheckConstraint('intentos_fallidos >= 0', name='ck_usuario_intentos'),
    sa.PrimaryKeyConstraint('id', name='pk_usuario'),
    sa.UniqueConstraint('tipo_documento', 'numero_documento', name='uq_usuario_documento')
    )
    op.create_index('uq_usuario_correo_lower', 'usuario', [sa.literal_column('lower(correo)')], unique=True)
    op.create_table('auditoria',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('actor_tipo', sa.String(length=20), nullable=False),
    sa.Column('usuario_id', sa.BigInteger(), nullable=True),
    sa.Column('entidad', sa.String(length=50), nullable=False),
    sa.Column('entidad_id', sa.BigInteger(), nullable=False),
    sa.Column('accion', sa.String(length=50), nullable=False),
    sa.Column('valores_anteriores', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('valores_nuevos', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('ip', sa.String(length=45), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(actor_tipo = 'usuario') = (usuario_id IS NOT NULL)", name='ck_auditoria_actor_usuario'),
    sa.CheckConstraint("actor_tipo IN ('usuario','sistema','pasarela')", name='ck_auditoria_actor_tipo'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuario.id'], name='fk_auditoria_usuario_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_auditoria')
    )
    op.create_index('ix_auditoria_entidad', 'auditoria', ['entidad', 'entidad_id', sa.literal_column('creado_en DESC')], unique=False)
    op.create_index('ix_auditoria_fecha', 'auditoria', ['creado_en'], unique=False)
    op.create_index('ix_auditoria_usuario', 'auditoria', ['usuario_id', sa.literal_column('creado_en DESC')], unique=False, postgresql_where=sa.text('usuario_id IS NOT NULL'))
    op.create_table('bus',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('placa', sa.String(length=10), nullable=False),
    sa.Column('modelo', sa.String(length=100), nullable=False),
    sa.Column('terminal_actual_id', sa.BigInteger(), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'activo'"), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("estado IN ('activo','mantenimiento','inactivo')", name='ck_bus_estado'),
    sa.CheckConstraint('placa = upper(placa)', name='ck_bus_placa'),
    sa.ForeignKeyConstraint(['terminal_actual_id'], ['terminal.id'], name='fk_bus_terminal_actual_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_bus'),
    sa.UniqueConstraint('placa', name='uq_bus_placa')
    )
    op.create_index('ix_bus_ubicacion', 'bus', ['terminal_actual_id', 'estado'], unique=False)
    op.create_table('notificacion',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('usuario_id', sa.BigInteger(), nullable=True),
    sa.Column('tipo', sa.String(length=40), nullable=False),
    sa.Column('destinatario', sa.String(length=254), nullable=False),
    sa.Column('carga', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'pendiente'"), nullable=False),
    sa.Column('intentos', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('enviada_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(estado = 'enviada') = (enviada_en IS NOT NULL)", name='ck_notificacion_enviada_en'),
    sa.CheckConstraint("estado IN ('pendiente','enviada','fallida')", name='ck_notificacion_estado'),
    sa.CheckConstraint("tipo IN ('registro','recuperacion','compra_confirmada','cancelacion','reembolso','viaje_cancelado','viaje_reprogramado')", name='ck_notificacion_tipo'),
    sa.CheckConstraint('intentos >= 0', name='ck_notificacion_intentos'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuario.id'], name='fk_notificacion_usuario_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_notificacion')
    )
    op.create_index('ix_notificacion_pendientes', 'notificacion', ['creado_en'], unique=False, postgresql_where=sa.text("estado = 'pendiente'"))
    op.create_table('parametro_sistema',
    sa.Column('clave', sa.String(length=60), nullable=False),
    sa.Column('valor', sa.String(length=100), nullable=True),
    sa.Column('tipo_dato', sa.String(length=20), nullable=False),
    sa.Column('descripcion', sa.String(length=200), nullable=False),
    sa.Column('actualizado_por_id', sa.BigInteger(), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("tipo_dato IN ('entero','decimal','texto')", name='ck_parametro_sistema_tipo_dato'),
    sa.CheckConstraint("valor IS NULL OR tipo_dato = 'texto' OR (tipo_dato = 'entero' AND valor ~ '^-?[0-9]+$') OR (tipo_dato = 'decimal' AND valor ~ '^-?[0-9]+(\\.[0-9]+)?$')", name='ck_parametro_sistema_valor'),
    sa.ForeignKeyConstraint(['actualizado_por_id'], ['usuario.id'], name='fk_parametro_sistema_actualizado_por_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('clave', name='pk_parametro_sistema')
    )
    op.create_table('ruta',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('terminal_origen_id', sa.BigInteger(), nullable=False),
    sa.Column('terminal_destino_id', sa.BigInteger(), nullable=False),
    sa.Column('distancia_km', sa.Numeric(precision=8, scale=2), nullable=False),
    sa.Column('duracion_estimada_min', sa.Integer(), nullable=False),
    sa.Column('precio', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'activa'"), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("estado IN ('activa','inactiva')", name='ck_ruta_estado'),
    sa.CheckConstraint('distancia_km > 0', name='ck_ruta_distancia'),
    sa.CheckConstraint('duracion_estimada_min > 0', name='ck_ruta_duracion'),
    sa.CheckConstraint('precio = round(precio, 0)', name='ck_ruta_precio_entero'),
    sa.CheckConstraint('precio > 0', name='ck_ruta_precio'),
    sa.CheckConstraint('terminal_origen_id <> terminal_destino_id', name='ck_ruta_terminales'),
    sa.ForeignKeyConstraint(['terminal_destino_id'], ['terminal.id'], name='fk_ruta_terminal_destino_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['terminal_origen_id'], ['terminal.id'], name='fk_ruta_terminal_origen_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_ruta')
    )
    op.create_index('ix_ruta_destino', 'ruta', ['terminal_destino_id'], unique=False)
    op.create_index('ix_ruta_origen_destino', 'ruta', ['terminal_origen_id', 'terminal_destino_id'], unique=False)
    op.create_index('uq_ruta_origen_destino_activa', 'ruta', ['terminal_origen_id', 'terminal_destino_id'], unique=True, postgresql_where=sa.text("estado = 'activa'"))
    op.create_table('sesion',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('usuario_id', sa.BigInteger(), nullable=False),
    sa.Column('refresh_token_hash', sa.String(length=255), nullable=False),
    sa.Column('expira_en', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revocada_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ip', sa.String(length=45), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('expira_en > creado_en', name='ck_sesion_vigencia'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuario.id'], name='fk_sesion_usuario_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_sesion'),
    sa.UniqueConstraint('refresh_token_hash', name='uq_sesion_refresh_hash')
    )
    op.create_index('ix_sesion_activas', 'sesion', ['usuario_id'], unique=False, postgresql_where=sa.text('revocada_en IS NULL'))
    op.create_table('token_usuario',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('usuario_id', sa.BigInteger(), nullable=False),
    sa.Column('tipo', sa.String(length=20), nullable=False),
    sa.Column('token_hash', sa.String(length=255), nullable=False),
    sa.Column('expira_en', sa.DateTime(timezone=True), nullable=False),
    sa.Column('usado_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("tipo IN ('recuperacion','verificacion')", name='ck_token_usuario_tipo'),
    sa.CheckConstraint('expira_en > creado_en', name='ck_token_usuario_vigencia'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuario.id'], name='fk_token_usuario_usuario_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_token_usuario'),
    sa.UniqueConstraint('token_hash', name='uq_token_usuario_hash')
    )
    op.create_index('ix_token_usuario_pendientes', 'token_usuario', ['usuario_id', 'tipo'], unique=False, postgresql_where=sa.text('usado_en IS NULL'))
    op.create_table('documento_bus',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('bus_id', sa.BigInteger(), nullable=False),
    sa.Column('tipo', sa.String(length=30), nullable=False),
    sa.Column('numero', sa.String(length=50), nullable=False),
    sa.Column('fecha_vencimiento', sa.Date(), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("tipo IN ('soat','revision_tecnomecanica','tarjeta_operacion')", name='ck_documento_bus_tipo'),
    sa.ForeignKeyConstraint(['bus_id'], ['bus.id'], name='fk_documento_bus_bus_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_documento_bus')
    )
    op.create_index('ix_documento_bus_vencimiento', 'documento_bus', ['fecha_vencimiento'], unique=False)
    op.create_index('ix_documento_bus_vigencia', 'documento_bus', ['bus_id', 'tipo', sa.literal_column('fecha_vencimiento DESC')], unique=False)
    op.create_table('parada_ruta',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('ruta_id', sa.BigInteger(), nullable=False),
    sa.Column('orden', sa.Integer(), nullable=False),
    sa.Column('tipo', sa.String(length=20), nullable=False),
    sa.Column('nombre', sa.String(length=150), nullable=False),
    sa.Column('terminal_id', sa.BigInteger(), nullable=True),
    sa.Column('minutos_desde_origen', sa.Integer(), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("tipo IN ('planilla','descanso')", name='ck_parada_ruta_tipo'),
    sa.CheckConstraint('minutos_desde_origen > 0', name='ck_parada_ruta_minutos'),
    sa.CheckConstraint('orden >= 1', name='ck_parada_ruta_orden'),
    sa.ForeignKeyConstraint(['ruta_id'], ['ruta.id'], name='fk_parada_ruta_ruta_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['terminal_id'], ['terminal.id'], name='fk_parada_ruta_terminal_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_parada_ruta'),
    sa.UniqueConstraint('ruta_id', 'orden', name='uq_parada_ruta_orden')
    )
    op.create_index('ix_parada_ruta_terminal', 'parada_ruta', ['terminal_id'], unique=False, postgresql_where=sa.text('terminal_id IS NOT NULL'))
    op.create_table('silla',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('bus_id', sa.BigInteger(), nullable=False),
    sa.Column('numero', sa.String(length=10), nullable=False),
    sa.Column('tipo', sa.String(length=20), server_default=sa.text("'estandar'"), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("tipo IN ('estandar')", name='ck_silla_tipo'),
    sa.ForeignKeyConstraint(['bus_id'], ['bus.id'], name='fk_silla_bus_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_silla'),
    sa.UniqueConstraint('bus_id', 'numero', name='uq_silla_bus_numero')
    )
    op.create_table('viaje',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('ruta_id', sa.BigInteger(), nullable=False),
    sa.Column('bus_id', sa.BigInteger(), nullable=False),
    sa.Column('conductor_id', sa.BigInteger(), nullable=False),
    sa.Column('salida_programada', sa.DateTime(timezone=True), nullable=False),
    sa.Column('llegada_estimada', sa.DateTime(timezone=True), nullable=False),
    sa.Column('bloqueo_hasta', sa.DateTime(timezone=True), nullable=False),
    sa.Column('salida_real', sa.DateTime(timezone=True), nullable=True),
    sa.Column('llegada_real', sa.DateTime(timezone=True), nullable=True),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'programado'"), nullable=False),
    sa.Column('creado_por_id', sa.BigInteger(), nullable=False),
    sa.Column('motivo_cancelacion', sa.String(length=300), nullable=True),
    sa.Column('cancelado_por_id', sa.BigInteger(), nullable=True),
    sa.Column('cancelado_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    postgresql.ExcludeConstraint((sa.column('bus_id'), '='), (sa.text("tstzrange(salida_programada, bloqueo_hasta, '[)')"), '&&'), where=sa.text("estado <> 'cancelado'"), using='gist', name='ex_viaje_bus_sin_cruce'),
    postgresql.ExcludeConstraint((sa.column('conductor_id'), '='), (sa.text("tstzrange(salida_programada, bloqueo_hasta, '[)')"), '&&'), where=sa.text("estado <> 'cancelado'"), using='gist', name='ex_viaje_conductor_sin_cruce'),
    sa.CheckConstraint("((estado = 'cancelado') = (motivo_cancelacion IS NOT NULL AND cancelado_por_id IS NOT NULL AND cancelado_en IS NOT NULL)) AND (estado = 'cancelado' OR (motivo_cancelacion IS NULL AND cancelado_por_id IS NULL AND cancelado_en IS NULL))", name='ck_viaje_cancelacion'),
    sa.CheckConstraint("((estado IN ('en_curso','finalizado')) = (salida_real IS NOT NULL)) AND ((estado = 'finalizado') = (llegada_real IS NOT NULL))", name='ck_viaje_tiempos_reales'),
    sa.CheckConstraint("estado IN ('programado','en_curso','finalizado','cancelado')", name='ck_viaje_estado'),
    sa.CheckConstraint('bloqueo_hasta >= llegada_estimada', name='ck_viaje_bloqueo'),
    sa.CheckConstraint('llegada_estimada > salida_programada', name='ck_viaje_llegada_estimada'),
    sa.CheckConstraint('llegada_real IS NULL OR llegada_real >= salida_real', name='ck_viaje_llegada_real'),
    sa.ForeignKeyConstraint(['bus_id'], ['bus.id'], name='fk_viaje_bus_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['cancelado_por_id'], ['usuario.id'], name='fk_viaje_cancelado_por_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['conductor_id'], ['conductor.id'], name='fk_viaje_conductor_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['creado_por_id'], ['usuario.id'], name='fk_viaje_creado_por_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['ruta_id'], ['ruta.id'], name='fk_viaje_ruta_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_viaje')
    )
    op.create_index('ix_viaje_bus', 'viaje', ['bus_id', 'salida_programada'], unique=False, postgresql_where=sa.text("estado <> 'cancelado'"))
    op.create_index('ix_viaje_busqueda', 'viaje', ['ruta_id', 'salida_programada'], unique=False, postgresql_where=sa.text("estado = 'programado'"))
    op.create_index('ix_viaje_conductor', 'viaje', ['conductor_id', 'salida_programada'], unique=False, postgresql_where=sa.text("estado <> 'cancelado'"))
    op.create_index('ix_viaje_estado_salida', 'viaje', ['estado', 'salida_programada'], unique=False)
    op.create_index('uq_viaje_bus_en_curso', 'viaje', ['bus_id'], unique=True, postgresql_where=sa.text("estado = 'en_curso'"))
    op.create_index('uq_viaje_conductor_en_curso', 'viaje', ['conductor_id'], unique=True, postgresql_where=sa.text("estado = 'en_curso'"))
    op.create_table('compra',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('usuario_id', sa.BigInteger(), nullable=False),
    sa.Column('viaje_id', sa.BigInteger(), nullable=False),
    sa.Column('total', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('estado', sa.String(length=30), server_default=sa.text("'pendiente'"), nullable=False),
    sa.Column('pagada_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(estado IN ('pagada','parcialmente_cancelada','cancelada')) = (pagada_en IS NOT NULL)", name='ck_compra_pagada_en'),
    sa.CheckConstraint("estado IN ('pendiente','pagada','parcialmente_cancelada','cancelada','expirada','abandonada')", name='ck_compra_estado'),
    sa.CheckConstraint('total = round(total, 0)', name='ck_compra_total_entero'),
    sa.CheckConstraint('total > 0', name='ck_compra_total'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuario.id'], name='fk_compra_usuario_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['viaje_id'], ['viaje.id'], name='fk_compra_viaje_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_compra'),
    sa.UniqueConstraint('id', 'viaje_id', name='uq_compra_id_viaje')
    )
    op.create_index('ix_compra_pendientes', 'compra', ['usuario_id'], unique=False, postgresql_where=sa.text("estado = 'pendiente'"))
    op.create_index('ix_compra_usuario', 'compra', ['usuario_id', sa.literal_column('creado_en DESC')], unique=False)
    op.create_index('ix_compra_viaje', 'compra', ['viaje_id', 'estado'], unique=False)
    op.create_table('reprogramacion_viaje',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('viaje_id', sa.BigInteger(), nullable=False),
    sa.Column('salida_anterior', sa.DateTime(timezone=True), nullable=False),
    sa.Column('salida_nueva', sa.DateTime(timezone=True), nullable=False),
    sa.Column('motivo', sa.String(length=300), nullable=False),
    sa.Column('usuario_id', sa.BigInteger(), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('salida_nueva <> salida_anterior', name='ck_reprogramacion_viaje_salidas'),
    sa.ForeignKeyConstraint(['usuario_id'], ['usuario.id'], name='fk_reprogramacion_viaje_usuario_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['viaje_id'], ['viaje.id'], name='fk_reprogramacion_viaje_viaje_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_reprogramacion_viaje')
    )
    op.create_index('ix_reprogramacion_viaje_viaje', 'reprogramacion_viaje', ['viaje_id', sa.literal_column('creado_en DESC')], unique=False)
    op.create_table('silla_viaje',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('viaje_id', sa.BigInteger(), nullable=False),
    sa.Column('silla_id', sa.BigInteger(), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'disponible'"), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("estado IN ('disponible','reservada','ocupada')", name='ck_silla_viaje_estado'),
    sa.ForeignKeyConstraint(['silla_id'], ['silla.id'], name='fk_silla_viaje_silla_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['viaje_id'], ['viaje.id'], name='fk_silla_viaje_viaje_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_silla_viaje'),
    sa.UniqueConstraint('viaje_id', 'id', name='uq_silla_viaje_viaje_id'),
    sa.UniqueConstraint('viaje_id', 'silla_id', name='uq_silla_viaje_viaje_silla')
    )
    op.create_index('ix_silla_viaje_estado', 'silla_viaje', ['viaje_id', 'estado'], unique=False)
    op.create_table('pago',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('compra_id', sa.BigInteger(), nullable=False),
    sa.Column('referencia_externa', sa.String(length=100), nullable=False),
    sa.Column('metodo', sa.String(length=10), nullable=False),
    sa.Column('valor', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('monto_pasarela', sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'pendiente'"), nullable=False),
    sa.Column('numero_intento', sa.Integer(), nullable=False),
    sa.Column('fecha_expiracion', sa.DateTime(timezone=True), nullable=False),
    sa.Column('fecha_pago', sa.DateTime(timezone=True), nullable=True),
    sa.Column('respuesta_pasarela', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("estado <> 'aprobado' OR fecha_pago IS NOT NULL", name='ck_pago_fecha_pago'),
    sa.CheckConstraint("estado <> 'aprobado' OR monto_pasarela IS NOT NULL", name='ck_pago_monto_aprobado'),
    sa.CheckConstraint("estado IN ('pendiente','aprobado','rechazado','expirado','en_revision')", name='ck_pago_estado'),
    sa.CheckConstraint("metodo IN ('tarjeta','pse')", name='ck_pago_metodo'),
    sa.CheckConstraint('fecha_expiracion > creado_en', name='ck_pago_vigencia'),
    sa.CheckConstraint('monto_pasarela IS NULL OR monto_pasarela > 0', name='ck_pago_monto_pasarela'),
    sa.CheckConstraint('numero_intento >= 1', name='ck_pago_intento'),
    sa.CheckConstraint('valor = round(valor, 0)', name='ck_pago_valor_entero'),
    sa.CheckConstraint('valor > 0', name='ck_pago_valor'),
    sa.ForeignKeyConstraint(['compra_id'], ['compra.id'], name='fk_pago_compra_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_pago'),
    sa.UniqueConstraint('compra_id', 'numero_intento', name='uq_pago_compra_intento'),
    sa.UniqueConstraint('referencia_externa', name='uq_pago_referencia_externa')
    )
    op.create_index('ix_pago_en_revision', 'pago', ['creado_en'], unique=False, postgresql_where=sa.text("estado = 'en_revision'"))
    op.create_index('ix_pago_pendientes', 'pago', ['fecha_expiracion'], unique=False, postgresql_where=sa.text("estado = 'pendiente'"))
    op.create_index('uq_pago_compra_aprobado', 'pago', ['compra_id'], unique=True, postgresql_where=sa.text("estado = 'aprobado'"))
    op.create_index('uq_pago_compra_pendiente', 'pago', ['compra_id'], unique=True, postgresql_where=sa.text("estado = 'pendiente'"))
    op.create_table('reserva',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('compra_id', sa.BigInteger(), nullable=False),
    sa.Column('fecha_expiracion', sa.DateTime(timezone=True), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'activa'"), nullable=False),
    sa.Column('motivo_cierre', sa.String(length=30), nullable=True),
    sa.Column('cerrada_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("((estado = 'liberada') = (motivo_cierre IS NOT NULL)) AND (motivo_cierre IS NULL OR motivo_cierre IN ('voluntaria','intentos_agotados','viaje_cancelado'))", name='ck_reserva_motivo_cierre'),
    sa.CheckConstraint("(estado = 'activa') = (cerrada_en IS NULL)", name='ck_reserva_cerrada_en'),
    sa.CheckConstraint("estado IN ('activa','confirmada','expirada','liberada')", name='ck_reserva_estado'),
    sa.ForeignKeyConstraint(['compra_id'], ['compra.id'], name='fk_reserva_compra_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_reserva'),
    sa.UniqueConstraint('compra_id', name='uq_reserva_compra_id')
    )
    op.create_index('ix_reserva_activas', 'reserva', ['fecha_expiracion'], unique=False, postgresql_where=sa.text("estado = 'activa'"))
    op.create_table('tiquete',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('compra_id', sa.BigInteger(), nullable=False),
    sa.Column('viaje_id', sa.BigInteger(), nullable=False),
    sa.Column('silla_viaje_id', sa.BigInteger(), nullable=False),
    sa.Column('codigo', sa.String(length=40), nullable=False),
    sa.Column('pasajero_nombre', sa.String(length=150), nullable=False),
    sa.Column('pasajero_tipo_documento', sa.String(length=10), nullable=False),
    sa.Column('pasajero_numero_documento', sa.String(length=20), nullable=False),
    sa.Column('precio', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('estado', sa.String(length=30), server_default=sa.text("'emitido'"), nullable=False),
    sa.Column('abordado_en', sa.DateTime(timezone=True), nullable=True),
    sa.Column('abordado_por_id', sa.BigInteger(), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("((estado = 'abordado') = (abordado_en IS NOT NULL)) AND ((abordado_en IS NULL) = (abordado_por_id IS NULL))", name='ck_tiquete_abordaje'),
    sa.CheckConstraint("estado IN ('emitido','abordado','no_presentado','cancelado','cancelado_por_empresa')", name='ck_tiquete_estado'),
    sa.CheckConstraint("pasajero_tipo_documento IN ('CC','TI','CE','PAS','RC')", name='ck_tiquete_tipo_documento'),
    sa.CheckConstraint('precio = round(precio, 0)', name='ck_tiquete_precio_entero'),
    sa.CheckConstraint('precio > 0', name='ck_tiquete_precio'),
    sa.ForeignKeyConstraint(['abordado_por_id'], ['usuario.id'], name='fk_tiquete_abordado_por_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['compra_id', 'viaje_id'], ['compra.id', 'compra.viaje_id'], name='fk_tiquete_compra_viaje', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['viaje_id', 'silla_viaje_id'], ['silla_viaje.viaje_id', 'silla_viaje.id'], name='fk_tiquete_viaje_silla', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_tiquete'),
    sa.UniqueConstraint('codigo', name='uq_tiquete_codigo')
    )
    op.create_index('ix_tiquete_compra', 'tiquete', ['compra_id'], unique=False)
    op.create_index('ix_tiquete_documento', 'tiquete', ['pasajero_tipo_documento', 'pasajero_numero_documento'], unique=False)
    op.create_index('ix_tiquete_silla_viaje', 'tiquete', ['silla_viaje_id'], unique=False)
    op.create_index('ix_tiquete_viaje_estado', 'tiquete', ['viaje_id', 'estado'], unique=False)
    op.create_index('uq_tiquete_documento_viaje_vigente', 'tiquete', ['viaje_id', 'pasajero_tipo_documento', 'pasajero_numero_documento'], unique=True, postgresql_where=sa.text("estado IN ('emitido','abordado','no_presentado')"))
    op.create_index('uq_tiquete_silla_vigente', 'tiquete', ['silla_viaje_id'], unique=True, postgresql_where=sa.text("estado IN ('emitido','abordado','no_presentado')"))
    op.create_table('cancelacion',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('tiquete_id', sa.BigInteger(), nullable=False),
    sa.Column('origen', sa.String(length=20), nullable=False),
    sa.Column('regla_aplicada', sa.String(length=30), nullable=False),
    sa.Column('solicitada_por_id', sa.BigInteger(), nullable=False),
    sa.Column('minutos_antelacion', sa.Integer(), nullable=False),
    sa.Column('porcentaje_reembolso', sa.Numeric(precision=5, scale=2), nullable=False),
    sa.Column('valor_reembolso', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(origen = 'empresa') = (regla_aplicada = 'cancelacion_viaje')", name='ck_cancelacion_origen_regla'),
    sa.CheckConstraint("origen = 'empresa' OR minutos_antelacion >= 0", name='ck_cancelacion_antelacion'),
    sa.CheckConstraint("origen IN ('usuario','empresa')", name='ck_cancelacion_origen'),
    sa.CheckConstraint("regla_aplicada = 'estandar' OR porcentaje_reembolso = 100", name='ck_cancelacion_cien'),
    sa.CheckConstraint("regla_aplicada IN ('estandar','reprogramacion','cancelacion_viaje')", name='ck_cancelacion_regla'),
    sa.CheckConstraint('porcentaje_reembolso BETWEEN 0 AND 100', name='ck_cancelacion_porcentaje'),
    sa.CheckConstraint('valor_reembolso >= 0 AND valor_reembolso = round(valor_reembolso, 0)', name='ck_cancelacion_valor'),
    sa.ForeignKeyConstraint(['solicitada_por_id'], ['usuario.id'], name='fk_cancelacion_solicitada_por_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['tiquete_id'], ['tiquete.id'], name='fk_cancelacion_tiquete_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_cancelacion'),
    sa.UniqueConstraint('tiquete_id', name='uq_cancelacion_tiquete_id')
    )
    op.create_table('detalle_reserva',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('reserva_id', sa.BigInteger(), nullable=False),
    sa.Column('silla_viaje_id', sa.BigInteger(), nullable=False),
    sa.Column('pasajero_nombre', sa.String(length=150), nullable=False),
    sa.Column('pasajero_tipo_documento', sa.String(length=10), nullable=False),
    sa.Column('pasajero_numero_documento', sa.String(length=20), nullable=False),
    sa.Column('precio', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('activo', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("pasajero_tipo_documento IN ('CC','TI','CE','PAS','RC')", name='ck_detalle_reserva_tipo_documento'),
    sa.CheckConstraint('precio = round(precio, 0)', name='ck_detalle_reserva_precio_entero'),
    sa.CheckConstraint('precio > 0', name='ck_detalle_reserva_precio'),
    sa.ForeignKeyConstraint(['reserva_id'], ['reserva.id'], name='fk_detalle_reserva_reserva_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['silla_viaje_id'], ['silla_viaje.id'], name='fk_detalle_reserva_silla_viaje_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_detalle_reserva'),
    sa.UniqueConstraint('reserva_id', 'silla_viaje_id', name='uq_detalle_reserva_silla')
    )
    op.create_index('ix_detalle_reserva_silla', 'detalle_reserva', ['silla_viaje_id'], unique=False)
    op.create_index('uq_detalle_reserva_silla_activa', 'detalle_reserva', ['silla_viaje_id'], unique=True, postgresql_where=sa.text('activo'))
    op.create_table('reembolso',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('pago_id', sa.BigInteger(), nullable=False),
    sa.Column('cancelacion_id', sa.BigInteger(), nullable=True),
    sa.Column('motivo', sa.String(length=30), nullable=False),
    sa.Column('valor', sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column('estado', sa.String(length=20), server_default=sa.text("'pendiente'"), nullable=False),
    sa.Column('referencia_externa', sa.String(length=100), nullable=True),
    sa.Column('intentos', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('fecha_solicitud', sa.DateTime(timezone=True), nullable=True),
    sa.Column('fecha_resolucion', sa.DateTime(timezone=True), nullable=True),
    sa.Column('creado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actualizado_en', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("((estado = 'pendiente') = (fecha_solicitud IS NULL)) AND ((estado IN ('aprobado','anulado')) = (fecha_resolucion IS NOT NULL))", name='ck_reembolso_fechas'),
    sa.CheckConstraint("(motivo IN ('cancelacion_usuario','cancelacion_empresa')) = (cancelacion_id IS NOT NULL)", name='ck_reembolso_motivo_cancelacion'),
    sa.CheckConstraint("estado IN ('pendiente','solicitado','aprobado','fallido','en_revision','anulado')", name='ck_reembolso_estado'),
    sa.CheckConstraint("motivo IN ('cancelacion_usuario','cancelacion_empresa','pago_tardio','monto_inconsistente','pago_duplicado')", name='ck_reembolso_motivo'),
    sa.CheckConstraint('intentos >= 0', name='ck_reembolso_intentos'),
    sa.CheckConstraint('valor > 0', name='ck_reembolso_valor'),
    sa.ForeignKeyConstraint(['cancelacion_id'], ['cancelacion.id'], name='fk_reembolso_cancelacion_id', ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['pago_id'], ['pago.id'], name='fk_reembolso_pago_id', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name='pk_reembolso'),
    sa.UniqueConstraint('cancelacion_id', name='uq_reembolso_cancelacion_id'),
    sa.UniqueConstraint('referencia_externa', name='uq_reembolso_referencia_externa')
    )
    op.create_index('ix_reembolso_abiertos', 'reembolso', ['estado', 'creado_en'], unique=False, postgresql_where=sa.text("estado IN ('pendiente','fallido','en_revision')"))
    op.create_index('ix_reembolso_pago', 'reembolso', ['pago_id'], unique=False)
    
    ddl_objetos = [
        # 6.1 Auxiliares
        """
        CREATE OR REPLACE FUNCTION fn_parametro_entero(p_clave text, p_defecto integer)
        RETURNS integer LANGUAGE sql STABLE AS $$
          SELECT COALESCE(
            (SELECT CAST(valor AS integer) FROM parametro_sistema WHERE clave = p_clave AND valor IS NOT NULL),
            p_defecto)
        $$;
        """,
        # 6.4 Transiciones de estado
        """
        CREATE OR REPLACE FUNCTION fn_validar_transicion() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.estado IS DISTINCT FROM OLD.estado
             AND NOT ((OLD.estado || '>' || NEW.estado) = ANY (TG_ARGV)) THEN
            RAISE EXCEPTION USING ERRCODE = 'TI001',
              MESSAGE = 'Transicion no permitida en ' || TG_TABLE_NAME || ': ' || OLD.estado || ' a ' || NEW.estado;
          END IF;
          RETURN NEW;
        END $$;
        """,
        """
        CREATE TRIGGER trg_viaje_transicion BEFORE UPDATE OF estado ON viaje
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'programado>en_curso','programado>cancelado','en_curso>finalizado');
        """,
        """
        CREATE TRIGGER trg_silla_viaje_transicion BEFORE UPDATE OF estado ON silla_viaje
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'disponible>reservada','reservada>disponible','reservada>ocupada','ocupada>disponible');
        """,
        """
        CREATE TRIGGER trg_reserva_transicion BEFORE UPDATE OF estado ON reserva
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'activa>confirmada','activa>expirada','activa>liberada');
        """,
        """
        CREATE TRIGGER trg_compra_transicion BEFORE UPDATE OF estado ON compra
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'pendiente>pagada','pendiente>expirada','pendiente>abandonada',
            'pagada>parcialmente_cancelada','pagada>cancelada','parcialmente_cancelada>cancelada');
        """,
        """
        CREATE TRIGGER trg_pago_transicion BEFORE UPDATE OF estado ON pago
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'pendiente>aprobado','pendiente>rechazado','pendiente>expirado','pendiente>en_revision',
            'expirado>aprobado','expirado>en_revision','en_revision>aprobado','en_revision>rechazado');
        """,
        """
        CREATE TRIGGER trg_tiquete_transicion BEFORE UPDATE OF estado ON tiquete
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'emitido>abordado','emitido>no_presentado','emitido>cancelado','emitido>cancelado_por_empresa');
        """,
        """
        CREATE TRIGGER trg_reembolso_transicion BEFORE UPDATE OF estado ON reembolso
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'pendiente>solicitado','solicitado>aprobado','solicitado>fallido',
            'fallido>solicitado','fallido>en_revision','en_revision>aprobado','en_revision>anulado');
        """,
        """
        CREATE TRIGGER trg_usuario_transicion BEFORE UPDATE OF estado ON usuario
          FOR EACH ROW EXECUTE FUNCTION fn_validar_transicion(
            'pendiente_verificacion>activo','activo>inactivo','inactivo>activo');
        """,
        # 6.5 Columnas inmutables
        """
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
        """,
        """
        CREATE TRIGGER trg_tiquete_inmutable BEFORE UPDATE ON tiquete FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('compra_id','viaje_id','silla_viaje_id','codigo',
            'pasajero_nombre','pasajero_tipo_documento','pasajero_numero_documento','precio');
        """,
        """
        CREATE TRIGGER trg_compra_inmutable BEFORE UPDATE ON compra FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('usuario_id','viaje_id','total');
        """,
        """
        CREATE TRIGGER trg_reserva_inmutable BEFORE UPDATE ON reserva FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('compra_id','fecha_expiracion');
        """,
        """
        CREATE TRIGGER trg_detalle_reserva_inmutable BEFORE UPDATE ON detalle_reserva FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('reserva_id','silla_viaje_id','pasajero_nombre',
            'pasajero_tipo_documento','pasajero_numero_documento','precio');
        """,
        """
        CREATE TRIGGER trg_silla_viaje_inmutable BEFORE UPDATE ON silla_viaje FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('viaje_id','silla_id');
        """,
        """
        CREATE TRIGGER trg_cancelacion_inmutable BEFORE UPDATE ON cancelacion FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('tiquete_id','origen','regla_aplicada','solicitada_por_id',
            'minutos_antelacion','porcentaje_reembolso','valor_reembolso');
        """,
        """
        CREATE TRIGGER trg_pago_inmutable BEFORE UPDATE ON pago FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('compra_id','referencia_externa','metodo','valor','numero_intento');
        """,
        """
        CREATE TRIGGER trg_reembolso_inmutable BEFORE UPDATE ON reembolso FOR EACH ROW
          EXECUTE FUNCTION fn_columnas_inmutables('pago_id','cancelacion_id','motivo','valor');
        """,
        # 6.6 actualizado_en (N1 + N2 excepto auditoria)
        """
        CREATE OR REPLACE FUNCTION fn_set_actualizado_en() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          NEW.actualizado_en = now();
          RETURN NEW;
        END $$;
        """,
        """
        DO $$
        DECLARE
          v_tabla text;
        BEGIN
          FOREACH v_tabla IN ARRAY ARRAY[
            'usuario','token_usuario','terminal','ruta','parada_ruta','bus','silla','conductor',
            'viaje','silla_viaje','compra','reserva','detalle_reserva','tiquete','cancelacion',
            'pago','reembolso','parametro_sistema','politica_reembolso',
            'sesion','documento_bus','reprogramacion_viaje','notificacion'] LOOP
            EXECUTE 'CREATE TRIGGER trg_' || v_tabla || '_actualizado_en BEFORE UPDATE ON '
                 || quote_ident(v_tabla) || ' FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en()';
          END LOOP;
        END $$;
        """,
        # 6.7 Reglas entre tablas
        """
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
        """,
        """
        CREATE TRIGGER trg_viaje_cierre BEFORE UPDATE OF estado ON viaje
          FOR EACH ROW EXECUTE FUNCTION fn_viaje_cierre();
        """,
        """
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
        """,
        """
        CREATE TRIGGER trg_silla_viaje_reservable BEFORE UPDATE OF estado ON silla_viaje
          FOR EACH ROW EXECUTE FUNCTION fn_silla_viaje_reservable();
        """,
        """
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
        """,
        """
        CREATE TRIGGER trg_detalle_reserva_coherente BEFORE INSERT ON detalle_reserva
          FOR EACH ROW EXECUTE FUNCTION fn_detalle_reserva_coherente();
        """,
        """
        CREATE OR REPLACE FUNCTION fn_reserva_cierra_detalles() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          UPDATE detalle_reserva SET activo = false WHERE reserva_id = NEW.id AND activo;
          RETURN NULL;
        END $$;
        """,
        """
        CREATE TRIGGER trg_reserva_cierra_detalles AFTER UPDATE OF estado ON reserva
          FOR EACH ROW WHEN (OLD.estado = 'activa' AND NEW.estado <> 'activa')
          EXECUTE FUNCTION fn_reserva_cierra_detalles();
        """,
        # INV-06 (con el ajuste para INSERT y UPDATE)
        """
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
        """,
        """
        CREATE TRIGGER trg_tiquete_estado_viaje BEFORE INSERT OR UPDATE OF estado ON tiquete
          FOR EACH ROW WHEN (NEW.estado IN ('abordado','no_presentado'))
          EXECUTE FUNCTION fn_tiquete_estado_viaje();
        """,
        # 6.8 Comprobaciones diferidas
        """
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
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_silla_viaje_espejo
          AFTER INSERT OR UPDATE OF estado ON silla_viaje
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_silla_viaje();
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_detalle_reserva_espejo
          AFTER INSERT OR UPDATE OF activo ON detalle_reserva
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_silla_viaje();
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_tiquete_espejo
          AFTER INSERT OR UPDATE OF estado ON tiquete
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_silla_viaje();
        """,
        """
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
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_reserva_cupo
          AFTER INSERT OR UPDATE OF estado ON reserva
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_reserva();
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_detalle_reserva_cupo
          AFTER INSERT ON detalle_reserva
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_reserva();
        """,
        # Compra + pago aprobado (con el ajuste de alta prioridad)
        """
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
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_compra_cupo
          AFTER INSERT OR UPDATE OF estado ON compra
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_compra();
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_tiquete_compra
          AFTER INSERT OR UPDATE OF estado ON tiquete
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_compra();
        """,
        """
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
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_tiquete_cancelacion
          AFTER INSERT OR UPDATE OF estado ON tiquete
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_cancelacion_tiquete();
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_cancelacion_tiquete
          AFTER INSERT ON cancelacion
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_cancelacion_tiquete();
        """,
        """
        CREATE OR REPLACE FUNCTION fn_verificar_bus_sillas() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM silla WHERE bus_id = NEW.id) THEN
            RAISE EXCEPTION USING ERRCODE = 'TI019',
              MESSAGE = 'El bus ' || NEW.id || ' no tiene sillas';
          END IF;
          RETURN NULL;
        END $$;
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_bus_sillas AFTER INSERT ON bus
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_bus_sillas();
        """,
        """
        CREATE OR REPLACE FUNCTION fn_verificar_politica_cobertura() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM politica_reembolso
                          WHERE vigente_hasta IS NULL AND minutos_minimos = 0) THEN
            RAISE EXCEPTION USING ERRCODE = 'TI020',
              MESSAGE = 'La politica de reembolso vigente no tiene el rango de 0 minutos';
          END IF;
          RETURN NULL;
        END $$;
        """,
        """
        CREATE CONSTRAINT TRIGGER ctrg_politica_cobertura
          AFTER INSERT OR UPDATE OR DELETE ON politica_reembolso
          DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_verificar_politica_cobertura();
        """,
        # 6.9 Cancelacion y reembolso
        """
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
        """,
        """
        CREATE TRIGGER trg_cancelacion_valida BEFORE INSERT ON cancelacion
          FOR EACH ROW EXECUTE FUNCTION fn_cancelacion_valida();
        """,
        """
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
        """,
        """
        CREATE TRIGGER trg_reembolso_valida BEFORE INSERT OR UPDATE OF valor, estado, pago_id, cancelacion_id
          ON reembolso FOR EACH ROW EXECUTE FUNCTION fn_reembolso_valida();
        """,
        # Auditoria inmutable + funcion porcentaje (de 04)
        """
        CREATE OR REPLACE FUNCTION fn_auditoria_inmutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION USING ERRCODE = 'TI003', MESSAGE = 'auditoria es de solo insercion';
        END $$;
        """,
        """
        CREATE TRIGGER trg_auditoria_inmutable BEFORE UPDATE OR DELETE ON auditoria
          FOR EACH ROW EXECUTE FUNCTION fn_auditoria_inmutable();
        """,
        """
        CREATE TRIGGER trg_auditoria_sin_truncate BEFORE TRUNCATE ON auditoria
          FOR EACH STATEMENT EXECUTE FUNCTION fn_auditoria_inmutable();
        """,
        """
        CREATE OR REPLACE FUNCTION fn_porcentaje_reembolso(p_minutos_restantes integer)
        RETURNS numeric LANGUAGE sql STABLE AS $$
          SELECT porcentaje
            FROM politica_reembolso
           WHERE vigente_hasta IS NULL AND minutos_minimos <= p_minutos_restantes
           ORDER BY minutos_minimos DESC
           LIMIT 1
        $$;
        """,
        # Vistas (de 04)
        """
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
        """,
        """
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
        """,
        """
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
        """,
        """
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
        """,
        """
        CREATE OR REPLACE VIEW vw_ventas_ruta_dia AS
        SELECT v.ruta_id,
               (t.creado_en AT TIME ZONE 'America/Bogota')::date AS fecha,
               count(*)      AS tiquetes_emitidos,
               sum(t.precio) AS valor_bruto
          FROM tiquete t
          JOIN viaje v ON v.id = t.viaje_id
         GROUP BY v.ruta_id, (t.creado_en AT TIME ZONE 'America/Bogota')::date;
        """,
        """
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
        """,
        """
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
        """,
        """
        CREATE OR REPLACE VIEW vw_conciliacion AS
        SELECT 'C1'::text AS codigo, 'reserva'::text AS entidad, r.id AS entidad_id,
               'reserva activa vencida el ' || r.fecha_expiracion AS detalle
          FROM reserva r
         WHERE r.estado = 'activa'
           AND r.fecha_expiracion < now() - make_interval(mins => fn_parametro_entero('pago_gracia_min', 10) + 5)
        UNION ALL
        SELECT 'C2', 'pago', p.id, 'pago pendiente vencido el ' || p.fecha_expiracion
          FROM pago p
         WHERE p.estado = 'pendiente' AND p.fecha_expiracion < now() - interval '5 minutes'
        UNION ALL
        SELECT 'C3', 'pago', p.id, 'pago aprobado con compra ' || c.estado || ' y sin reembolso'
          FROM pago p
          JOIN compra c ON c.id = p.compra_id
         WHERE p.estado = 'aprobado'
           AND c.estado IN ('pendiente','expirada','abandonada')
           AND NOT EXISTS (SELECT 1 FROM reembolso r WHERE r.pago_id = p.id AND r.estado <> 'anulado')
        UNION ALL
        SELECT 'C4', 'viaje', v.id, 'viaje en curso desde mucho antes de la llegada estimada'
          FROM viaje v
         WHERE v.estado = 'en_curso' AND v.llegada_estimada < now() - interval '12 hours'
        UNION ALL
        SELECT 'C5', 'viaje', v.id, 'las sillas del viaje no coinciden con las del bus'
          FROM viaje v
         WHERE (SELECT count(*) FROM silla s WHERE s.bus_id = v.bus_id)
            <> (SELECT count(*) FROM silla_viaje sv WHERE sv.viaje_id = v.id)
        UNION ALL
        SELECT 'C6', 'reembolso', r.id, 'reembolso ' || r.estado || ' desde ' || r.creado_en
          FROM reembolso r
         WHERE r.estado IN ('pendiente','fallido','en_revision') AND r.creado_en < now() - interval '1 hour'
        UNION ALL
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
        SELECT 'C8', 'pago', p.id, 'pago duplicado en revision sin reembolso pago_duplicado'
          FROM pago p
         WHERE p.estado = 'en_revision'
           AND EXISTS (SELECT 1 FROM pago a WHERE a.compra_id = p.compra_id AND a.estado = 'aprobado' AND a.id <> p.id)
           AND NOT EXISTS (SELECT 1 FROM reembolso r
                            WHERE r.pago_id = p.id AND r.motivo = 'pago_duplicado' AND r.estado <> 'anulado');
        """,
        # Permisos para rol de aplicacion si ya existe
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trans_inter_app') THEN
            GRANT USAGE ON SCHEMA public TO trans_inter_app;
            GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO trans_inter_app;
            REVOKE UPDATE ON auditoria FROM trans_inter_app;
            ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO trans_inter_app;
          END IF;
        END $$;
        """
    ]
    for stmt in ddl_objetos:
        op.execute(stmt)
    # ### end Alembic commands ###



def downgrade() -> None:
    """Downgrade schema."""
    # ### commands auto generated by Alembic - please adjust! ###
    for vista in (
        "vw_conciliacion",
        "vw_documentos_por_vencer",
        "vw_cancelaciones_reembolsos",
        "vw_ventas_ruta_dia",
        "vw_ingresos_pago",
        "vw_puntualidad_viaje",
        "vw_ocupacion_viaje",
        "vw_viaje_disponibilidad",
    ):
        op.execute(f"DROP VIEW IF EXISTS {vista};")
    
    op.drop_index('ix_reembolso_pago', table_name='reembolso')
    op.drop_index('ix_reembolso_abiertos', table_name='reembolso', postgresql_where=sa.text("estado IN ('pendiente','fallido','en_revision')"))
    op.drop_table('reembolso')
    op.drop_index('uq_detalle_reserva_silla_activa', table_name='detalle_reserva', postgresql_where=sa.text('activo'))
    op.drop_index('ix_detalle_reserva_silla', table_name='detalle_reserva')
    op.drop_table('detalle_reserva')
    op.drop_table('cancelacion')
    op.drop_index('uq_tiquete_silla_vigente', table_name='tiquete', postgresql_where=sa.text("estado IN ('emitido','abordado','no_presentado')"))
    op.drop_index('uq_tiquete_documento_viaje_vigente', table_name='tiquete', postgresql_where=sa.text("estado IN ('emitido','abordado','no_presentado')"))
    op.drop_index('ix_tiquete_viaje_estado', table_name='tiquete')
    op.drop_index('ix_tiquete_silla_viaje', table_name='tiquete')
    op.drop_index('ix_tiquete_documento', table_name='tiquete')
    op.drop_index('ix_tiquete_compra', table_name='tiquete')
    op.drop_table('tiquete')
    op.drop_index('ix_reserva_activas', table_name='reserva', postgresql_where=sa.text("estado = 'activa'"))
    op.drop_table('reserva')
    op.drop_index('uq_pago_compra_pendiente', table_name='pago', postgresql_where=sa.text("estado = 'pendiente'"))
    op.drop_index('uq_pago_compra_aprobado', table_name='pago', postgresql_where=sa.text("estado = 'aprobado'"))
    op.drop_index('ix_pago_pendientes', table_name='pago', postgresql_where=sa.text("estado = 'pendiente'"))
    op.drop_index('ix_pago_en_revision', table_name='pago', postgresql_where=sa.text("estado = 'en_revision'"))
    op.drop_table('pago')
    op.drop_index('ix_silla_viaje_estado', table_name='silla_viaje')
    op.drop_table('silla_viaje')
    op.drop_index('ix_reprogramacion_viaje_viaje', table_name='reprogramacion_viaje')
    op.drop_table('reprogramacion_viaje')
    op.drop_index('ix_compra_viaje', table_name='compra')
    op.drop_index('ix_compra_usuario', table_name='compra')
    op.drop_index('ix_compra_pendientes', table_name='compra', postgresql_where=sa.text("estado = 'pendiente'"))
    op.drop_table('compra')
    op.drop_index('uq_viaje_conductor_en_curso', table_name='viaje', postgresql_where=sa.text("estado = 'en_curso'"))
    op.drop_index('uq_viaje_bus_en_curso', table_name='viaje', postgresql_where=sa.text("estado = 'en_curso'"))
    op.drop_index('ix_viaje_estado_salida', table_name='viaje')
    op.drop_index('ix_viaje_conductor', table_name='viaje', postgresql_where=sa.text("estado <> 'cancelado'"))
    op.drop_index('ix_viaje_busqueda', table_name='viaje', postgresql_where=sa.text("estado = 'programado'"))
    op.drop_index('ix_viaje_bus', table_name='viaje', postgresql_where=sa.text("estado <> 'cancelado'"))
    op.drop_table('viaje')
    op.drop_table('silla')
    op.drop_index('ix_parada_ruta_terminal', table_name='parada_ruta', postgresql_where=sa.text('terminal_id IS NOT NULL'))
    op.drop_table('parada_ruta')
    op.drop_index('ix_documento_bus_vigencia', table_name='documento_bus')
    op.drop_index('ix_documento_bus_vencimiento', table_name='documento_bus')
    op.drop_table('documento_bus')
    op.drop_index('ix_token_usuario_pendientes', table_name='token_usuario', postgresql_where=sa.text('usado_en IS NULL'))
    op.drop_table('token_usuario')
    op.drop_index('ix_sesion_activas', table_name='sesion', postgresql_where=sa.text('revocada_en IS NULL'))
    op.drop_table('sesion')
    op.drop_index('uq_ruta_origen_destino_activa', table_name='ruta', postgresql_where=sa.text("estado = 'activa'"))
    op.drop_index('ix_ruta_origen_destino', table_name='ruta')
    op.drop_index('ix_ruta_destino', table_name='ruta')
    op.drop_table('ruta')
    op.drop_table('parametro_sistema')
    op.drop_index('ix_notificacion_pendientes', table_name='notificacion', postgresql_where=sa.text("estado = 'pendiente'"))
    op.drop_table('notificacion')
    op.drop_index('ix_bus_ubicacion', table_name='bus')
    op.drop_table('bus')
    op.drop_index('ix_auditoria_usuario', table_name='auditoria', postgresql_where=sa.text('usuario_id IS NOT NULL'))
    op.drop_index('ix_auditoria_fecha', table_name='auditoria')
    op.drop_index('ix_auditoria_entidad', table_name='auditoria')
    op.drop_table('auditoria')
    op.drop_index('uq_usuario_correo_lower', table_name='usuario')
    op.drop_table('usuario')
    op.drop_table('terminal')
    op.drop_index('uq_politica_reembolso_vigente', table_name='politica_reembolso', postgresql_where=sa.text('vigente_hasta IS NULL'))
    op.drop_table('politica_reembolso')
    op.drop_index('ix_conductor_vencimiento', table_name='conductor')
    op.drop_table('conductor')
    
    for func in (
        "fn_porcentaje_reembolso(integer)",
        "fn_auditoria_inmutable()",
        "fn_reembolso_valida()",
        "fn_cancelacion_valida()",
        "fn_verificar_politica_cobertura()",
        "fn_verificar_bus_sillas()",
        "fn_verificar_cancelacion_tiquete()",
        "fn_verificar_compra()",
        "fn_verificar_reserva()",
        "fn_verificar_silla_viaje()",
        "fn_tiquete_estado_viaje()",
        "fn_reserva_cierra_detalles()",
        "fn_detalle_reserva_coherente()",
        "fn_silla_viaje_reservable()",
        "fn_viaje_cierre()",
        "fn_set_actualizado_en()",
        "fn_columnas_inmutables()",
        "fn_validar_transicion()",
        "fn_parametro_entero(text, integer)",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {func};")
    # ### end Alembic commands ###



