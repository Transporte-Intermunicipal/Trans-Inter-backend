import json
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DatabaseError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import create_access_token
from app.gateways import PasarelaSimulador
from app.models import (
    Auditoria,
    Bus,
    Compra,
    Conductor,
    DetalleReserva,
    Pago,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Usuario,
    Viaje,
)
from app.services.auditoria_service import (
    registrar_auditoria,
    sanitizar_datos_auditoria,
)
from app.workers.jobs.conciliacion import ejecutar_job_conciliacion
from app.workers.registry import JOBS_REGISTRADOS, listar_jobs
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_conductor,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


def test_AU01_permisos_auditoria_y_conciliacion(client, crear_usuario):
    pasajero = crear_usuario(rol="pasajero")
    operador = crear_usuario(rol="operador")
    admin = crear_usuario(rol="administrador")

    for ruta in ("/api/v1/admin/auditoria", "/api/v1/admin/conciliacion"):
        assert client.get(ruta).status_code == 401
        assert client.get(ruta, headers=_headers(pasajero)).status_code == 403
        assert client.get(ruta, headers=_headers(operador)).status_code == 403
        assert client.get(ruta, headers=_headers(admin)).status_code == 200


def test_AU02_mutaciones_ruta_parametro_politica_registran_auditoria(
    client, db, crear_usuario, admin_parametros_semilla, politica_semilla
):
    admin = crear_usuario(rol="administrador")
    ruta = crear_ruta(db, precio=30000)

    r_ruta = client.patch(
        f"/api/v1/admin/rutas/{ruta.id}",
        json={"precio": 35000},
        headers=_headers(admin),
    )
    assert r_ruta.status_code == 200

    r_par = client.patch(
        "/api/v1/admin/parametros/parada_duracion_min",
        json={"valor": "25"},
        headers=_headers(admin),
    )
    assert r_par.status_code == 200

    r_pol = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": [{"minutos_minimos": 120, "porcentaje": 70}, {"minutos_minimos": 0, "porcentaje": 10}]},
        headers=_headers(admin),
    )
    assert r_pol.status_code == 200

    au_ruta = db.scalar(
        select(Auditoria).where(Auditoria.entidad == "ruta", Auditoria.entidad_id == ruta.id)
    )
    au_par = db.scalar(
        select(Auditoria).where(Auditoria.entidad == "parametro_sistema")
    )
    au_pol = db.scalar(
        select(Auditoria).where(Auditoria.entidad == "politica_reembolso")
    )
    assert au_ruta is not None and au_ruta.valores_anteriores["precio"] == 30000
    assert au_ruta.valores_nuevos["precio"] == 35000
    assert au_par is not None and au_par.valores_nuevos["valor"] == "25"
    assert au_pol is not None


def test_AU03_cambios_estado_viaje_compra_pago_tiquete_reembolso_registran_auditoria(
    client, db, crear_usuario
):
    admin = crear_usuario(rol="administrador")
    ahora = datetime.now(UTC)

    # Viaje: programado -> en_curso
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=2)
    viaje, _sillas = crear_viaje(
        db, ruta=ruta, bus=bus, creado_por=admin, salida_programada=ahora + timedelta(minutes=5)
    )
    r_ini = client.post(f"/api/v1/operacion/viajes/{viaje.id}/iniciar", headers=_headers(admin))
    assert r_ini.status_code == 200

    # Compra + pago + tiquete via E2
    v2, s2 = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=v2, silla_viaje=s2[0], fecha_expiracion=ahora + timedelta(minutes=10)
    )
    pago = Pago(
        compra_id=compra.id,
        referencia_externa=f"AU03-{uuid.uuid4().hex[:8]}",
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
    payload = json.dumps(
        {"referencia_externa": pago.referencia_externa, "estado": "aprobado", "monto_pasarela": int(compra.total)}
    ).encode()
    firma = PasarelaSimulador(get_settings().pasarela_webhook_secret).firmar_webhook(payload)
    assert (
        client.post(
            "/api/v1/webhooks/pasarela",
            content=payload,
            headers={"Content-Type": "application/json", "X-Pasarela-Signature": firma},
        ).status_code
        == 200
    )

    # Reembolso via E8
    c3, r3, _, s_e8, p_tardio = (
        *crear_reserva_activa(db, viaje=v2, silla_viaje=s2[1], fecha_expiracion=ahora + timedelta(minutes=10)),
        s2[1],
        None,
    )
    r3.estado = "expirada"
    r3.cerrada_en = ahora
    c3.estado = "expirada"
    s_e8.estado = "disponible"
    p_tardio = Pago(
        compra_id=c3.id,
        referencia_externa=f"AU03E8-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=c3.total,
        estado="pendiente",
        numero_intento=1,
        fecha_expiracion=ahora + timedelta(minutes=10),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    db.add(p_tardio)
    db.flush()
    p_e8_bytes = json.dumps(
        {"referencia_externa": p_tardio.referencia_externa, "estado": "aprobado", "monto_pasarela": int(c3.total)}
    ).encode()
    firma_e8 = PasarelaSimulador(get_settings().pasarela_webhook_secret).firmar_webhook(p_e8_bytes)
    assert (
        client.post(
            "/api/v1/webhooks/pasarela",
            content=p_e8_bytes,
            headers={"Content-Type": "application/json", "X-Pasarela-Signature": firma_e8},
        ).status_code
        == 200
    )

    entidades = set(db.scalars(select(Auditoria.entidad)).all())
    assert {"viaje", "compra", "pago", "tiquete", "reembolso"}.issubset(entidades)


def test_AU04_bloqueo_cuenta_y_cambios_admin_usuario_registran_auditoria(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    u = crear_usuario(rol="pasajero")

    for _ in range(5):
        client.post("/api/v1/auth/login", json={"correo": u.correo, "password": "MalPassword1"})

    client.patch(
        f"/api/v1/admin/usuarios/{u.id}/estado",
        json={"estado": "inactivo"},
        headers=_headers(admin),
    )

    acciones = list(
        db.scalars(
            select(Auditoria.accion).where(
                Auditoria.entidad == "usuario",
                Auditoria.entidad_id == u.id,
            )
        ).all()
    )
    assert "bloquear_cuenta_intentos" in acciones
    assert "cambiar_estado_usuario" in acciones


def test_AU05_registrar_auditoria_sanitiza_campos_sensibles(db):
    admin = crear_usuario_directo(db, rol="administrador")
    limpio = sanitizar_datos_auditoria(
        {
            "nombre": "Test",
            "password": "123",
            "password_hash": "hash",
            "token": "tok",
            "nested": {"pan": "4111111111111111", "cvv": "321", "estado": "ok"},
        }
    )
    assert limpio == {"nombre": "Test", "nested": {"estado": "ok"}}

    reg = registrar_auditoria(
        db,
        actor_tipo="usuario",
        usuario_id=admin.id,
        entidad="usuario",
        entidad_id=admin.id,
        accion="prueba_sanitizacion",
        valores_nuevos={"nombre": "Ana", "password": "secreto", "token": "xyz", "cvv": "111"},
    )
    assert reg.valores_nuevos == {"nombre": "Ana"}


def test_AU06_consulta_auditoria_filtra_y_pagina(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    ahora = datetime.now(UTC)
    registrar_auditoria(
        db,
        actor_tipo="usuario",
        usuario_id=admin.id,
        entidad="ruta",
        entidad_id=101,
        accion="actualizar_precio",
        creado_en=ahora - timedelta(minutes=5),
    )
    registrar_auditoria(
        db,
        actor_tipo="sistema",
        entidad="conciliacion",
        entidad_id=0,
        accion="hallazgo_conciliacion",
        creado_en=ahora,
    )
    db.flush()

    resp = client.get(
        "/api/v1/admin/auditoria",
        params={"entidad": "ruta", "entidad_id": 101, "actor_tipo": "usuario", "tamano": 1, "pagina": 1},
        headers=_headers(admin),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["accion"] == "actualizar_precio"


def test_AU07_auditoria_inmutable_por_permisos_y_ti003(engine, app_engine):
    with Session(engine) as setup_db:
        reg = registrar_auditoria(
            setup_db,
            actor_tipo="sistema",
            entidad="test",
            entidad_id=1,
            accion="solo_insercion",
        )
        setup_db.flush()

        with pytest.raises(DatabaseError) as exc_upd:
            setup_db.execute(
                text("UPDATE auditoria SET accion = 'x' WHERE id = :id"), {"id": reg.id}
            )
        assert exc_upd.value.orig.sqlstate == "TI003"
        setup_db.rollback()

    with Session(engine) as setup_db2:
        reg2 = registrar_auditoria(
            setup_db2,
            actor_tipo="sistema",
            entidad="test",
            entidad_id=2,
            accion="solo_insercion",
        )
        setup_db2.flush()
        with pytest.raises(DatabaseError) as exc_del:
            setup_db2.execute(text("DELETE FROM auditoria WHERE id = :id"), {"id": reg2.id})
        assert exc_del.value.orig.sqlstate == "TI003"
        setup_db2.rollback()

    if TEST_DATABASE_URL_APP is not None:
        with Session(app_engine) as app_db:
            for stmt in ("UPDATE auditoria SET accion = 'x' WHERE id = -1", "DELETE FROM auditoria WHERE id = -1"):
                with pytest.raises(ProgrammingError) as exc_perm:
                    app_db.execute(text(stmt))
                assert exc_perm.value.orig.sqlstate == "42501"
                app_db.rollback()


def test_AU08_get_conciliacion_limpia_ok_cero_en_c1_a_c8(client, crear_usuario):
    admin = crear_usuario(rol="administrador")
    resp = client.get("/api/v1/admin/conciliacion", headers=_headers(admin))
    assert resp.status_code == 200
    body = resp.json()
    assert body["estado_general"] == "ok"
    assert [c["codigo"] for c in body["consultas"]] == ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8"]
    assert all(c["cantidad"] == 0 and c["ids"] == [] for c in body["consultas"])


def test_AU09_conciliacion_detecta_c1_y_c3(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    hace_una_hora = datetime.now(UTC) - timedelta(hours=1)
    v, sillas = crear_viaje(db, salida_programada=datetime.now(UTC) + timedelta(hours=5))

    # C1: reserva activa vencida hace > 15 min
    _, r_vencida, _ = crear_reserva_activa(
        db, viaje=v, silla_viaje=sillas[0], fecha_expiracion=hace_una_hora
    )

    # C3: compra pendiente con pago aprobado sin reembolso
    c3_compra, _, _ = crear_reserva_activa(
        db, viaje=v, silla_viaje=sillas[1], fecha_expiracion=datetime.now(UTC) + timedelta(minutes=10)
    )
    p_c3 = Pago(
        compra_id=c3_compra.id,
        referencia_externa=f"C3-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=c3_compra.total,
        monto_pasarela=c3_compra.total,
        estado="aprobado",
        numero_intento=1,
        fecha_expiracion=datetime.now(UTC) + timedelta(minutes=10),
        fecha_pago=datetime.now(UTC),
    )
    db.add(p_c3)
    db.flush()

    resp = client.get("/api/v1/admin/conciliacion", headers=_headers(admin))
    assert resp.status_code == 200
    body = resp.json()
    assert body["estado_general"] == "con_hallazgos"
    por_cod = {c["codigo"]: c for c in body["consultas"]}
    assert r_vencida.id in por_cod["C1"]["ids"]
    assert p_c3.id in por_cod["C3"]["ids"]


def test_AU10_conciliacion_detecta_c8(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    v, sillas = crear_viaje(db, salida_programada=datetime.now(UTC) + timedelta(hours=5))
    c, _, _ = crear_compra_pagada(db, viaje=v, silla_viaje=sillas[0])
    p_dup_sin_rem = Pago(
        compra_id=c.id,
        referencia_externa=f"C8-{uuid.uuid4().hex[:8]}",
        metodo="pse",
        valor=c.total,
        monto_pasarela=c.total,
        estado="en_revision",
        numero_intento=2,
        fecha_expiracion=datetime.now(UTC) + timedelta(minutes=10),
        fecha_pago=datetime.now(UTC),
    )
    db.add(p_dup_sin_rem)
    db.flush()

    resp = client.get("/api/v1/admin/conciliacion", headers=_headers(admin))
    assert resp.status_code == 200
    por_cod = {c["codigo"]: c for c in resp.json()["consultas"]}
    assert p_dup_sin_rem.id in por_cod["C8"]["ids"]


def test_AU11_worker_conciliacion_sin_hallazgos_no_inserta_auditoria(engine, app_engine):
    with Session(engine) as check_db:
        antes = check_db.query(Auditoria).filter(Auditoria.accion == "hallazgo_conciliacion").count()

    resumen = ejecutar_job_conciliacion(lambda: Session(app_engine))
    assert resumen == {"estado_general": "ok", "total_hallazgos": 0}

    with Session(engine) as check_db:
        despues = check_db.query(Auditoria).filter(Auditoria.accion == "hallazgo_conciliacion").count()
    assert despues == antes


def test_AU12_worker_conciliacion_con_hallazgos_inserta_auditoria_sistema(engine, app_engine):
    ahora_pasado = datetime.now(UTC) - timedelta(hours=1)
    with Session(engine) as setup_db:
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2)
        bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1, cantidad_sillas=2)
        cond = crear_conductor(setup_db)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        u = crear_usuario_directo(setup_db, rol="pasajero")
        viaje, sillas = crear_viaje(
            setup_db, ruta=ruta, bus=bus, conductor=cond, creado_por=admin,
            salida_programada=datetime.now(UTC) + timedelta(hours=4),
        )
        compra, res, _ = crear_reserva_activa(
            setup_db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
            fecha_expiracion=ahora_pasado,
        )
        setup_db.commit()
        ids = {
            "res": res.id, "compra": compra.id, "viaje": viaje.id, "bus": bus.id,
            "cond": cond.id, "ruta": ruta.id, "t1": t1.id, "t2": t2.id,
            "u": u.id, "admin": admin.id,
        }

    try:
        resumen = ejecutar_job_conciliacion(lambda: Session(app_engine))
        assert resumen["estado_general"] == "con_hallazgos"
        assert int(resumen["total_hallazgos"]) >= 1

        with Session(engine) as check_db:
            fila = check_db.scalar(
                select(Auditoria)
                .where(
                    Auditoria.actor_tipo == "sistema",
                    Auditoria.usuario_id.is_(None),
                    Auditoria.entidad == "conciliacion",
                    Auditoria.accion == "hallazgo_conciliacion",
                )
                .order_by(Auditoria.id.desc())
            )
            assert fila is not None
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(DetalleReserva).where(DetalleReserva.reserva_id == ids["res"]))
            clean_db.execute(delete(Reserva).where(Reserva.id == ids["res"]))
            clean_db.execute(delete(Compra).where(Compra.id == ids["compra"]))
            clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == ids["viaje"]))
            clean_db.execute(delete(Viaje).where(Viaje.id == ids["viaje"]))
            clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus"]))
            clean_db.execute(delete(Bus).where(Bus.id == ids["bus"]))
            clean_db.execute(delete(Conductor).where(Conductor.id == ids["cond"]))
            clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
            clean_db.execute(delete(Usuario).where(Usuario.id.in_([ids["u"], ids["admin"]])))
            clean_db.commit()


def test_AU13_cli_runner_once_conciliacion_codigo_cero(engine):
    backend_root = Path(__file__).resolve().parents[2]
    env = dict(os.environ)
    env["DATABASE_URL"] = (
        TEST_DATABASE_URL_APP.render_as_string(hide_password=False)
        if TEST_DATABASE_URL_APP is not None
        else engine.url.render_as_string(hide_password=False)
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app.workers.runner", "--once", "conciliacion"],
        cwd=backend_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_AU14_jobs_registrados_reales_sin_stubs_en_n2():
    nombres = {j.nombre for j in listar_jobs()}
    assert nombres == {
        "expirar_reservas",
        "expirar_pagos",
        "reintentar_reembolsos",
        "enviar_notificaciones",
        "conciliacion",
    }
    for nombre in ("expirar_reservas", "expirar_pagos", "enviar_notificaciones", "conciliacion"):
        handler = JOBS_REGISTRADOS[nombre].handler
        assert handler.__name__ != "_stub", f"{nombre} sigue apuntando a un stub"
