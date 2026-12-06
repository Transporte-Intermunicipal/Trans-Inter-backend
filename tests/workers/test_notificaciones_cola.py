import json
import logging
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.gateways import PasarelaSimulador
from app.models import Notificacion, Pago
from app.schemas.viajes import ReprogramarViajeIn
from app.services import notificacion_service, viaje_service
from app.workers.jobs.enviar_notificaciones import ejecutar_enviar_notificaciones
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import (
    crear_bus_apto,
    crear_compra_pagada,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _post_webhook(client, payload: dict):
    cuerpo = json.dumps(payload).encode("utf-8")
    sim = PasarelaSimulador(get_settings().pasarela_webhook_secret)
    return client.post(
        "/api/v1/webhooks/pasarela",
        content=cuerpo,
        headers={
            "Content-Type": "application/json",
            "X-Pasarela-Signature": sim.firmar_webhook(cuerpo),
        },
    )


def test_NO01_e2_encola_notificacion_compra_confirmada(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario_directo(db, rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=4))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    pago = Pago(
        compra_id=compra.id,
        referencia_externa=f"NO01-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=compra.total,
        estado="pendiente",
        numero_intento=1,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(pago)
    db.flush()

    resp = _post_webhook(
        client,
        {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": int(compra.total)},
    )
    assert resp.status_code == 200

    notif = db.scalar(
        select(Notificacion).where(
            Notificacion.usuario_id == u.id,
            Notificacion.tipo == "compra_confirmada",
        )
    )
    assert notif is not None
    assert notif.estado == "pendiente"
    assert len(notif.carga["codigos_tiquete"]) == 1


def test_NO02_encola_y_renderiza_notificacion_cancelacion(db):
    u = crear_usuario_directo(db, rol="pasajero")
    notif = notificacion_service.encolar_notificacion(
        db,
        tipo="cancelacion",
        destinatario=u.correo,
        usuario_id=u.id,
        carga={"nombre": u.nombre, "codigo_tiquete": "TIQ-NO02", "valor_reembolso": 45000},
    )
    assert notif.tipo == "cancelacion"
    asunto, texto, html_body = notificacion_service.renderizar_plantilla_correo(
        notif.tipo, notif.carga
    )
    assert "cancelación" in asunto.lower()
    assert "TIQ-NO02" in texto
    assert "45000" in html_body


def test_NO03_encola_y_renderiza_notificacion_reembolso(db):
    u = crear_usuario_directo(db, rol="pasajero")
    notif = notificacion_service.encolar_notificacion(
        db,
        tipo="reembolso",
        destinatario=u.correo,
        usuario_id=u.id,
        carga={"nombre": u.nombre, "valor": 50000, "motivo": "pago_tardio"},
    )
    assert notif.tipo == "reembolso"
    asunto, texto, html_body = notificacion_service.renderizar_plantilla_correo(
        notif.tipo, notif.carga
    )
    assert "reembolso" in asunto.lower()
    assert "50000" in texto
    assert "pago_tardio" in html_body


def test_NO04_notificar_compradores_viaje_cancelado_por_comprador(db):
    u1 = crear_usuario_directo(db, rol="pasajero")
    u2 = crear_usuario_directo(db, rol="pasajero")
    viaje, sillas = crear_viaje(db)
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=u1)
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1], usuario=u2)

    total = notificacion_service.notificar_compradores_viaje(
        db,
        viaje=viaje,
        tipo="viaje_cancelado",
        extra_carga={"motivo": "Cierre vial"},
    )
    assert total == 2
    dests = set(
        db.scalars(
            select(Notificacion.destinatario).where(
                Notificacion.tipo == "viaje_cancelado",
                Notificacion.usuario_id.in_([u1.id, u2.id]),
            )
        ).all()
    )
    assert dests == {u1.correo, u2.correo}
    n_canc = db.scalar(select(Notificacion).where(Notificacion.tipo == "viaje_cancelado", Notificacion.usuario_id == u1.id))
    asunto, texto, html_body = notificacion_service.renderizar_plantilla_correo(n_canc.tipo, n_canc.carga)
    assert "viaje cancelado" in asunto.lower()
    assert "Cierre vial" in texto and "Cierre vial" in html_body


def test_NO05_e9_reprogramacion_mayor_encola_viaje_reprogramado(db, viajes_parameters):
    ahora = datetime.now(UTC)
    admin = crear_usuario_directo(db, rol="administrador")
    u = crear_usuario_directo(db, rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        creado_por=admin,
        salida_programada=ahora + timedelta(hours=5),
    )
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=u)

    res = viaje_service.reprogramar_viaje(
        db,
        viaje.id,
        ReprogramarViajeIn(
            salida_nueva=viaje.salida_programada + timedelta(minutes=60),
            motivo="Desvío en carretera",
        ),
        actor_id=admin.id,
        ahora=ahora,
    )
    assert res.habilita_reembolso_cien is True

    notif = db.scalar(
        select(Notificacion).where(
            Notificacion.usuario_id == u.id,
            Notificacion.tipo == "viaje_reprogramado",
        )
    )
    assert notif is not None
    assert notif.carga["viaje_id"] == viaje.id
    asunto, texto, html_body = notificacion_service.renderizar_plantilla_correo(notif.tipo, notif.carga)
    assert "cambio de horario" in asunto.lower()
    assert "reprogramado" in texto and "reprogramado" in html_body


def test_NO06_password_forgot_encola_recuperacion(client, db, crear_usuario):
    u = crear_usuario()
    resp = client.post("/api/v1/auth/password/forgot", json={"correo": u.correo})
    assert resp.status_code == 202

    notif = db.scalar(
        select(Notificacion).where(
            Notificacion.usuario_id == u.id,
            Notificacion.tipo == "recuperacion",
        )
    )
    assert notif is not None
    assert notif.estado == "pendiente"


def test_NO07_rollback_negocio_no_persiste_notificacion(engine):
    uid_tag = uuid.uuid4().hex[:8]
    correo = f"rb_{uid_tag}@example.com"
    with Session(engine) as ses:
        notificacion_service.encolar_notificacion(
            ses,
            tipo="cancelacion",
            destinatario=correo,
            carga={"nombre": "Rollback", "codigo_tiquete": "X", "valor_reembolso": 1000},
        )
        ses.rollback()

    with Session(engine) as check_db:
        assert (
            check_db.scalar(select(Notificacion).where(Notificacion.destinatario == correo))
            is None
        )


def test_NO08_worker_envia_en_espanol_y_limpia_enlaces_sensibles(engine, app_engine, monkeypatch):
    correo = f"no08_{uuid.uuid4().hex[:8]}@example.com"
    with Session(engine) as db:
        n1 = notificacion_service.encolar_notificacion(
            db,
            tipo="registro",
            destinatario=correo,
            carga={"nombre": "Lucía", "enlace": "https://app.test/verificar#token=SECRETO_TOK"},
        )
        n2 = notificacion_service.encolar_notificacion(
            db,
            tipo="compra_confirmada",
            destinatario=correo,
            carga={"nombre": "Lucía", "ruta": "Pamplona - Bogotá", "total": 90000, "codigos_tiquete": ["TIQ-1"]},
        )
        db.commit()
        n1_id, n2_id = n1.id, n2.id

    enviados = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=10):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def send_message(self, mensaje):
            enviados.append((mensaje["To"], mensaje["Subject"], mensaje.get_body(("plain",)).get_content()))

    monkeypatch.setattr("app.services.notificacion_service.smtplib.SMTP", _FakeSMTP)
    try:
        resumen = ejecutar_enviar_notificaciones(lambda: Session(app_engine))
        assert resumen["enviadas"] == 2
        assert any("Verifica tu correo" in subj for _, subj, _ in enviados)
        assert any("Confirmación de compra" in subj for _, subj, _ in enviados)

        with Session(engine) as check_db:
            r1 = check_db.get(Notificacion, n1_id)
            r2 = check_db.get(Notificacion, n2_id)
            assert r1.estado == "enviada" and r1.enviada_en is not None
            assert r1.carga == {"enviado": True}
            assert r2.estado == "enviada" and r2.enviada_en is not None
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Notificacion).where(Notificacion.id.in_([n1_id, n2_id])))
            clean_db.commit()


def test_NO09_fallo_smtp_reintenta_y_marca_fallida_al_tercer_intento(engine, app_engine):
    correo = f"no09_{uuid.uuid4().hex[:8]}@example.com"
    with Session(engine) as db:
        n = notificacion_service.encolar_notificacion(
            db,
            tipo="reembolso",
            destinatario=correo,
            carga={"nombre": "Mario", "valor": 20000, "motivo": "pago_tardio"},
        )
        db.commit()
        nid = n.id

    def smtp_falla(*_args):
        raise ConnectionError("SMTP caído")

    try:
        for esperado_intentos, esperado_estado in (
            (1, "pendiente"),
            (2, "pendiente"),
            (3, "fallida"),
        ):
            ejecutar_enviar_notificaciones(lambda: Session(app_engine), enviador=smtp_falla)
            with Session(engine) as check_db:
                fila = check_db.get(Notificacion, nid)
                assert fila.intentos == esperado_intentos
                assert fila.estado == esperado_estado
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Notificacion).where(Notificacion.id == nid))
            clean_db.commit()


def test_NO10_no_persiste_ni_loguea_secretos(engine, app_engine, caplog):
    correo = f"no10_{uuid.uuid4().hex[:8]}@example.com"
    caplog.set_level(logging.INFO)
    with Session(engine) as db:
        n = notificacion_service.encolar_notificacion(
            db,
            tipo="recuperacion",
            destinatario=correo,
            carga={
                "nombre": "Ana",
                "enlace": "https://app.test/reset#token=TOK_SUPER_SECRETO_123",
                "password": "MiPassword123",
                "pan": "4111111111111111",
                "cvv": "999",
            },
        )
        db.commit()
        nid = n.id

    try:
        with Session(engine) as pre_db:
            pre = pre_db.get(Notificacion, nid)
            texto_pre = json.dumps(pre.carga)
            assert "MiPassword123" not in texto_pre
            assert "4111111111111111" not in texto_pre
            assert "999" not in texto_pre

        ejecutar_enviar_notificaciones(
            lambda: Session(app_engine),
            enviador=lambda *_: None,
        )
        with Session(engine) as post_db:
            post = post_db.get(Notificacion, nid)
            assert "TOK_SUPER_SECRETO_123" not in json.dumps(post.carga)

        logs_texto = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "TOK_SUPER_SECRETO_123" not in logs_texto
        assert "MiPassword123" not in logs_texto
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Notificacion).where(Notificacion.id == nid))
            clean_db.commit()


def test_NO11_cli_runner_once_enviar_notificaciones_codigo_cero(engine):
    backend_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["DATABASE_URL"] = (
        TEST_DATABASE_URL_APP.render_as_string(hide_password=False)
        if TEST_DATABASE_URL_APP is not None
        else engine.url.render_as_string(hide_password=False)
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app.workers.runner", "--once", "enviar_notificaciones"],
        cwd=backend_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_NO12_delete_notificacion_y_sesion_con_app_role_permission_denied(app_engine):
    if TEST_DATABASE_URL_APP is None:
        pytest.skip("TEST_DATABASE_URL_APP no configurado")

    with Session(app_engine) as app_db:
        for tabla in ("notificacion", "sesion"):
            with pytest.raises(ProgrammingError) as exc_info:
                app_db.execute(text(f"DELETE FROM {tabla} WHERE id = -1"))
            assert exc_info.value.orig.sqlstate == "42501"
            app_db.rollback()
