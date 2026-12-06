import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import (
    Bus,
    Conductor,
    DocumentoBus,
    ParametroSistema,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Usuario,
    Viaje,
)
from app.services import viaje_operacion_service
from app.utils.fechas import fijar_reloj, hoy_bogota
from tests.factories import (
    crear_bus_apto,
    crear_compra_pagada,
    crear_conductor,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_VO01_permisos_operacion_viajes(client, crear_usuario):
    assert client.get("/api/v1/operacion/viajes").status_code == 401
    assert (
        client.get(
            "/api/v1/operacion/viajes",
            headers=_headers_rol(crear_usuario, "pasajero"),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/operacion/viajes",
            headers=_headers_rol(crear_usuario, "operador"),
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/operacion/viajes",
            headers=_headers_rol(crear_usuario, "administrador"),
        ).status_code
        == 200
    )


def test_VO02_get_operacion_viajes_filtros(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus1, _ = crear_bus_apto(db, terminal_actual=t1)
    bus2, _ = crear_bus_apto(db, terminal_actual=t1)

    salida = datetime.now(UTC) + timedelta(days=2)
    v_prog, _ = crear_viaje(db, ruta=ruta, bus=bus1, salida_programada=salida)
    v_curso, _ = crear_viaje(
        db,
        ruta=ruta,
        bus=bus2,
        salida_programada=salida + timedelta(hours=1),
        estado="en_curso",
        salida_real=salida + timedelta(hours=1),
    )
    v_fin, _ = crear_viaje(
        db,
        ruta=ruta,
        salida_programada=salida - timedelta(days=1),
        estado="finalizado",
        salida_real=salida - timedelta(days=1),
        llegada_real=salida - timedelta(days=1) + timedelta(hours=2),
    )

    resp = client.get(
        "/api/v1/operacion/viajes",
        params={"terminal_origen_id": t1.id},
        headers=headers,
    )
    assert resp.status_code == 200
    ids = {item["id"] for item in resp.json()["items"]}
    assert {v_prog.id, v_curso.id} <= ids
    assert v_fin.id not in ids

    fecha_col = hoy_bogota() + timedelta(days=2)
    solo_curso = client.get(
        "/api/v1/operacion/viajes",
        params={
            "estado": "en_curso",
            "fecha": fecha_col.isoformat(),
            "terminal_origen_id": t1.id,
        },
        headers=headers,
    )
    assert solo_curso.status_code == 200
    assert [item["id"] for item in solo_curso.json()["items"]] == [v_curso.id]


def test_VO03_iniciar_exactamente_en_borde_par09(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    salida = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=salida)

    fijar_reloj(lambda: salida - timedelta(minutes=15))
    try:
        resp = client.post(
            f"/api/v1/operacion/viajes/{viaje.id}/iniciar",
            headers=headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["estado"] == "en_curso"
        assert datetime.fromisoformat(body["salida_real"]) == salida - timedelta(minutes=15)
    finally:
        fijar_reloj(None)


def test_VO04_iniciar_antes_de_par09_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    salida = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=salida)

    fijar_reloj(lambda: salida - timedelta(minutes=16))
    try:
        resp = client.post(
            f"/api/v1/operacion/viajes/{viaje.id}/iniciar",
            headers=headers,
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "INICIO_MUY_ANTICIPADO"
    finally:
        fijar_reloj(None)


def test_VO05_iniciar_bus_fuera_de_terminal_origen_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t2)
    ahora = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora)

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/operacion/viajes/{viaje.id}/iniciar",
            headers=headers,
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "BUS_NO_EN_TERMINAL_ORIGEN"
    finally:
        fijar_reloj(None)


def test_VO06_iniciar_bus_en_otro_viaje_en_curso_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    ahora = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)

    crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        salida_programada=ahora - timedelta(hours=3),
        llegada_estimada=ahora - timedelta(hours=1),
        bloqueo_hasta=ahora - timedelta(minutes=30),
        estado="en_curso",
        salida_real=ahora - timedelta(hours=3),
    )
    viaje2, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora)

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/operacion/viajes/{viaje2.id}/iniciar",
            headers=headers,
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "BUS_EN_OTRO_VIAJE"
    finally:
        fijar_reloj(None)


def test_VO07_iniciar_conductor_en_otro_viaje_en_curso_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus1, _ = crear_bus_apto(db, terminal_actual=t1)
    bus2, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)
    ahora = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)

    crear_viaje(
        db,
        ruta=ruta,
        bus=bus1,
        conductor=cond,
        salida_programada=ahora - timedelta(hours=3),
        llegada_estimada=ahora - timedelta(hours=1),
        bloqueo_hasta=ahora - timedelta(minutes=30),
        estado="en_curso",
        salida_real=ahora - timedelta(hours=3),
    )
    viaje2, _ = crear_viaje(
        db,
        ruta=ruta,
        bus=bus2,
        conductor=cond,
        salida_programada=ahora,
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/operacion/viajes/{viaje2.id}/iniciar",
            headers=headers,
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "CONDUCTOR_EN_OTRO_VIAJE"
    finally:
        fijar_reloj(None)


@pytest.mark.parametrize("estado_inicial", ["en_curso", "finalizado", "cancelado"])
def test_VO08_iniciar_estado_invalido_409(client, db, crear_usuario, estado_inicial):
    headers = _headers_rol(crear_usuario, "operador")
    ahora = datetime.now(UTC)
    extras = {}
    if estado_inicial == "en_curso":
        extras["salida_real"] = ahora
    elif estado_inicial == "finalizado":
        extras["salida_real"] = ahora - timedelta(hours=2)
        extras["llegada_real"] = ahora
    elif estado_inicial == "cancelado":
        extras["motivo_cancelacion"] = "Motivo previo"
        extras["cancelado_por_id"] = crear_usuario(rol="administrador").id
        extras["cancelado_en"] = ahora

    viaje, _ = crear_viaje(db, estado=estado_inicial, **extras)
    resp = client.post(
        f"/api/v1/operacion/viajes/{viaje.id}/iniciar",
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "VIAJE_ESTADO_INVALIDO"


def test_VO09_finalizar_en_curso_actualiza_llegada_y_ubicacion(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    salida_real = datetime.now(UTC) - timedelta(hours=2)
    viaje, _ = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        estado="en_curso",
        salida_real=salida_real,
    )

    resp = client.post(
        f"/api/v1/operacion/viajes/{viaje.id}/finalizar",
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["estado"] == "finalizado"
    assert datetime.fromisoformat(body["llegada_real"]) >= salida_real

    db.refresh(bus)
    assert bus.terminal_actual_id == t2.id


def test_VO10_finalizar_marca_no_presentado_solo_emitidos(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    operador = crear_usuario(rol="operador")
    ahora = datetime.now(UTC)
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=1))
    _, _, tiq_emitido = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    _, _, tiq_abordado = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])
    tiq_abordado.estado = "abordado"
    tiq_abordado.abordado_en = ahora
    tiq_abordado.abordado_por_id = operador.id
    db.flush()

    viaje.estado = "en_curso"
    viaje.salida_real = ahora
    db.flush()

    resp = client.post(
        f"/api/v1/operacion/viajes/{viaje.id}/finalizar",
        headers=headers,
    )
    assert resp.status_code == 200

    db.refresh(tiq_emitido)
    db.refresh(tiq_abordado)
    assert tiq_emitido.estado == "no_presentado"
    assert tiq_abordado.estado == "abordado"


@pytest.mark.parametrize("estado_inicial", ["programado", "finalizado", "cancelado"])
def test_VO11_finalizar_estado_invalido_409(client, db, crear_usuario, estado_inicial):
    headers = _headers_rol(crear_usuario, "operador")
    ahora = datetime.now(UTC)
    extras = {}
    if estado_inicial == "finalizado":
        extras["salida_real"] = ahora - timedelta(hours=2)
        extras["llegada_real"] = ahora
    elif estado_inicial == "cancelado":
        extras["motivo_cancelacion"] = "Motivo previo"
        extras["cancelado_por_id"] = crear_usuario(rol="administrador").id
        extras["cancelado_en"] = ahora

    viaje, _ = crear_viaje(db, estado=estado_inicial, **extras)
    resp = client.post(
        f"/api/v1/operacion/viajes/{viaje.id}/finalizar",
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "VIAJE_ESTADO_INVALIDO"


def test_VO12_finalizar_con_silla_reservada_falla_ti005(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    ahora = datetime.now(UTC)
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=1))
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0])
    viaje.estado = "en_curso"
    viaje.salida_real = ahora
    db.flush()

    resp = client.post(
        f"/api/v1/operacion/viajes/{viaje.id}/finalizar",
        headers=headers,
    )
    assert resp.status_code == 500
    assert resp.json()["detalles"]["sqlstate"] == "TI005"


def test_VO13_retraso_min_y_en_riesgo_cuando_invade_siguiente_viaje(
    client,
    db,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta_1 = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=60)
    ruta_2 = crear_ruta(db, origen=t2, destino=t1, duracion_estimada_min=60)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    cond = crear_conductor(db)

    salida1 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    llegada1 = salida1 + timedelta(minutes=60)
    bloqueo1 = llegada1 + timedelta(minutes=30)
    salida_real1 = salida1 + timedelta(minutes=25)
    viaje1, _ = crear_viaje(
        db,
        ruta=ruta_1,
        bus=bus,
        conductor=cond,
        salida_programada=salida1,
        llegada_estimada=llegada1,
        bloqueo_hasta=bloqueo1,
        estado="en_curso",
        salida_real=salida_real1,
    )
    crear_viaje(
        db,
        ruta=ruta_2,
        bus=bus,
        conductor=cond,
        salida_programada=bloqueo1 + timedelta(minutes=10),
    )

    fijar_reloj(lambda: salida_real1 + timedelta(minutes=5))
    try:
        resp = client.get("/api/v1/operacion/viajes", headers=headers)
        assert resp.status_code == 200
        item = next(i for i in resp.json()["items"] if i["id"] == viaje1.id)
        assert item["retraso_min"] == 25
        assert item["en_riesgo"] is True
    finally:
        fijar_reloj(None)


def test_VO14_iniciar_y_finalizar_consecutivos_no_violan_ck_llegada_real(
    client,
    db,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "operador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_apto(db, terminal_actual=t1)
    instante = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    viaje, _ = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=instante)

    fijar_reloj(lambda: instante)
    try:
        ini = client.post(
            f"/api/v1/operacion/viajes/{viaje.id}/iniciar",
            headers=headers,
        )
        assert ini.status_code == 200

        fin = client.post(
            f"/api/v1/operacion/viajes/{viaje.id}/finalizar",
            headers=headers,
        )
        assert fin.status_code == 200
        assert fin.json()["estado"] == "finalizado"
        assert fin.json()["llegada_real"] == fin.json()["salida_real"]
    finally:
        fijar_reloj(None)


def test_VO15_tras_finalizar_a_b_bus_puede_iniciar_b_c(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "operador")
    t_a = crear_terminal(db)
    t_b = crear_terminal(db)
    t_c = crear_terminal(db)
    ruta_ab = crear_ruta(db, origen=t_a, destino=t_b, duracion_estimada_min=60)
    ruta_bc = crear_ruta(db, origen=t_b, destino=t_c, duracion_estimada_min=60)
    bus, _ = crear_bus_apto(db, terminal_actual=t_a)
    cond = crear_conductor(db)

    t0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    v_ab, _ = crear_viaje(
        db,
        ruta=ruta_ab,
        bus=bus,
        conductor=cond,
        salida_programada=t0,
        llegada_estimada=t0 + timedelta(minutes=60),
        bloqueo_hasta=t0 + timedelta(minutes=90),
    )
    v_bc, _ = crear_viaje(
        db,
        ruta=ruta_bc,
        bus=bus,
        conductor=cond,
        salida_programada=t0 + timedelta(minutes=90),
    )

    fijar_reloj(lambda: t0)
    try:
        assert (
            client.post(
                f"/api/v1/operacion/viajes/{v_ab.id}/iniciar",
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/operacion/viajes/{v_ab.id}/finalizar",
                headers=headers,
            ).status_code
            == 200
        )
    finally:
        fijar_reloj(None)

    fijar_reloj(lambda: t0 + timedelta(minutes=90))
    try:
        ini_bc = client.post(
            f"/api/v1/operacion/viajes/{v_bc.id}/iniciar",
            headers=headers,
        )
        assert ini_bc.status_code == 200
        assert ini_bc.json()["estado"] == "en_curso"
    finally:
        fijar_reloj(None)


@pytest.mark.concurrencia
def test_VO16_concurrencia_dos_iniciar_mismo_bus(engine, app_engine):
    ident = uuid.uuid4().hex[:8].upper()
    params_creados: list[str] = []

    with Session(engine) as setup_db:
        if setup_db.get(ParametroSistema, "viaje_inicio_anticipado_max_min") is None:
            setup_db.add(
                ParametroSistema(
                    clave="viaje_inicio_anticipado_max_min",
                    valor="15",
                    tipo_dato="entero",
                    descripcion="Param conc VO16",
                )
            )
            params_creados.append("viaje_inicio_anticipado_max_min")

        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        t3 = crear_terminal(setup_db)
        r1 = crear_ruta(setup_db, origen=t1, destino=t2, duracion_estimada_min=5)
        r2 = crear_ruta(setup_db, origen=t1, destino=t3, duracion_estimada_min=5)
        bus, _ = crear_bus_apto(setup_db, terminal_actual=t1, placa=f"VO16{ident[:4]}")
        cond1 = crear_conductor(setup_db)
        cond2 = crear_conductor(setup_db)
        admin = crear_usuario_directo(setup_db, rol="administrador")

        ahora = datetime.now(UTC)
        v1, _ = crear_viaje(
            setup_db,
            ruta=r1,
            bus=bus,
            conductor=cond1,
            creado_por=admin,
            salida_programada=ahora + timedelta(minutes=1),
            llegada_estimada=ahora + timedelta(minutes=6),
            bloqueo_hasta=ahora + timedelta(minutes=7),
        )
        v2, _ = crear_viaje(
            setup_db,
            ruta=r2,
            bus=bus,
            conductor=cond2,
            creado_por=admin,
            salida_programada=ahora + timedelta(minutes=10),
            llegada_estimada=ahora + timedelta(minutes=15),
            bloqueo_hasta=ahora + timedelta(minutes=20),
        )
        setup_db.commit()

        t_ids = [t1.id, t2.id, t3.id]
        r_ids = [r1.id, r2.id]
        bus_id = bus.id
        cond_ids = [cond1.id, cond2.id]
        admin_id = admin.id
        v_ids = [v1.id, v2.id]

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str | int]] = []
    lock = threading.Lock()

    def despachar(viaje_id: int):
        with Session(app_engine) as s:
            barrera.wait()
            try:
                out = viaje_operacion_service.iniciar_viaje(s, viaje_id)
                with lock:
                    resultados.append(("ok", out.id))
            except ErrorNegocio as exc:
                with lock:
                    resultados.append(("error", exc.codigo))

    try:
        h1 = threading.Thread(target=despachar, args=(v_ids[0],))
        h2 = threading.Thread(target=despachar, args=(v_ids[1],))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        oks = [r for r in resultados if r[0] == "ok"]
        errs = [r for r in resultados if r[0] == "error"]
        assert len(oks) == 1
        assert errs == [("error", "BUS_EN_OTRO_VIAJE")]
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id.in_(v_ids)))
            clean_db.execute(delete(Viaje).where(Viaje.id.in_(v_ids)))
            clean_db.execute(delete(DocumentoBus).where(DocumentoBus.bus_id == bus_id))
            clean_db.execute(delete(Silla).where(Silla.bus_id == bus_id))
            clean_db.execute(delete(Bus).where(Bus.id == bus_id))
            clean_db.execute(delete(Conductor).where(Conductor.id.in_(cond_ids)))
            clean_db.execute(delete(Ruta).where(Ruta.id.in_(r_ids)))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_(t_ids)))
            clean_db.execute(delete(Usuario).where(Usuario.id == admin_id))
            if params_creados:
                clean_db.execute(
                    delete(ParametroSistema).where(ParametroSistema.clave.in_(params_creados))
                )
            clean_db.commit()
