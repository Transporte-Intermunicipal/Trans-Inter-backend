import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import (
    Bus,
    Compra,
    Conductor,
    DetalleReserva,
    Pago,
    ParametroSistema,
    Reembolso,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Usuario,
    Viaje,
)
from app.services import pago_service
from app.utils.fechas import fijar_reloj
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


def test_PI01_sin_token_401(client):
    assert client.post("/api/v1/compras/1/pagos", json={"metodo": "pse"}).status_code == 401
    assert client.get("/api/v1/compras/1/pagos").status_code == 401
    assert client.get("/api/v1/pagos/1").status_code == 401


@pytest.mark.parametrize("metodo", ["tarjeta", "pse"])
def test_PI02_iniciar_pago_tarjeta_y_pse_201(client, db, crear_usuario, metodo):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, precio=50000)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=8),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": metodo},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["compra_id"] == compra.id
        assert body["metodo"] == metodo
        assert body["estado"] == "pendiente"
        assert body["numero_intento"] == 1
        assert body["valor"] == 50000
        assert body["monto_pasarela"] is None
        assert body["referencia_externa"].startswith("SIM-")
        assert body["url_pago"].endswith(body["referencia_externa"])
        # min(10:08 + 10 = 10:18, 10:00 + 10 = 10:10) -> 10:10
        assert datetime.fromisoformat(body["fecha_expiracion"]) == ahora + timedelta(minutes=10)
    finally:
        fijar_reloj(None)


def test_PI03_compra_inexistente_o_ajena_404(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    dueno = crear_usuario(rol="pasajero")
    otro = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    r1 = client.post(
        "/api/v1/compras/99999999/pagos",
        json={"metodo": "pse"},
        headers=_headers(dueno),
    )
    assert r1.status_code == 404
    assert r1.json()["codigo"] == "COMPRA_NO_ENCONTRADA"

    r2 = client.post(
        f"/api/v1/compras/{compra.id}/pagos",
        json={"metodo": "pse"},
        headers=_headers(otro),
    )
    assert r2.status_code == 404
    assert r2.json()["codigo"] == "COMPRA_NO_ENCONTRADA"


def test_PI04_metodo_invalido_422(client, crear_usuario):
    u = crear_usuario(rol="pasajero")
    resp = client.post(
        "/api/v1/compras/1/pagos",
        json={"metodo": "efectivo"},
        headers=_headers(u),
    )
    assert resp.status_code == 422


def test_PI05_reserva_expirada_liberada_o_fuera_vigencia_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=6)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=4))

    c_exp, r_exp, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora - timedelta(minutes=1),
    )
    r_exp.estado = "expirada"
    r_exp.cerrada_en = ahora - timedelta(minutes=1)
    c_exp.estado = "expirada"
    sillas[0].estado = "disponible"

    c_lib, r_lib, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[1], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=5),
    )
    r_lib.estado = "liberada"
    r_lib.motivo_cierre = "voluntaria"
    r_lib.cerrada_en = ahora
    c_lib.estado = "abandonada"
    sillas[1].estado = "disponible"

    c_venc_reloj, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[2], usuario=u,
        fecha_expiracion=ahora - timedelta(seconds=1),
    )
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        for compra in (c_exp, c_lib, c_venc_reloj):
            resp = client.post(
                f"/api/v1/compras/{compra.id}/pagos",
                json={"metodo": "pse"},
                headers=_headers(u),
            )
            assert resp.status_code == 409
            assert resp.json()["codigo"] == "RESERVA_NO_VIGENTE"
    finally:
        fijar_reloj(None)


def test_PI06_segundo_pago_mientras_pendiente_409_pago_en_verificacion(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    fijar_reloj(lambda: ahora)
    try:
        r1 = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "pse"},
            headers=_headers(u),
        )
        assert r1.status_code == 201

        r2 = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "tarjeta"},
            headers=_headers(u),
        )
        assert r2.status_code == 409
        assert r2.json()["codigo"] == "PAGO_EN_VERIFICACION"
    finally:
        fijar_reloj(None)


def test_PI07_tras_rechazo_con_reserva_vigente_permite_reintentar(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    db.add(
        Pago(
            compra_id=compra.id,
            referencia_externa=f"REF-{uuid.uuid4().hex[:8]}",
            metodo="pse",
            valor=compra.total,
            estado="rechazado",
            numero_intento=1,
            fecha_expiracion=ahora + timedelta(minutes=5),
            creado_en=ahora,
            actualizado_en=ahora,
        )
    )
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "tarjeta"},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        assert resp.json()["numero_intento"] == 2
        assert resp.json()["estado"] == "pendiente"
    finally:
        fijar_reloj(None)


def test_PI08_con_par10_intentos_registrados_409_intentos_agotados(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    for n in range(1, 4):
        db.add(
            Pago(
                compra_id=compra.id,
                referencia_externa=f"REF-{n}-{uuid.uuid4().hex[:6]}",
                metodo="pse",
                valor=compra.total,
                estado="rechazado",
                numero_intento=n,
                fecha_expiracion=ahora + timedelta(minutes=5),
                creado_en=ahora,
                actualizado_en=ahora,
            )
        )
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "pse"},
            headers=_headers(u),
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "INTENTOS_PAGO_AGOTADOS"
    finally:
        fijar_reloj(None)


def test_PI09_compra_ya_pagada_409(client, db, crear_usuario):
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)
    compra, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=u)

    resp = client.post(
        f"/api/v1/compras/{compra.id}/pagos",
        json={"metodo": "pse"},
        headers=_headers(u),
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "COMPRA_YA_PAGADA"


def test_PI10_get_pagos_compra_con_pendiente_en_verificacion_true(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    fijar_reloj(lambda: ahora)
    try:
        client.post(f"/api/v1/compras/{compra.id}/pagos", json={"metodo": "pse"}, headers=_headers(u))
        resp = client.get(f"/api/v1/compras/{compra.id}/pagos", headers=_headers(u))
        assert resp.status_code == 200
        body = resp.json()
        assert body["pago_en_verificacion"] is True
        assert body["puede_reintentar"] is False
        assert body["intentos_usados"] == 1
        assert body["intentos_restantes"] == 2
        assert len(body["pagos"]) == 1
    finally:
        fijar_reloj(None)


def test_PI11_get_pagos_compra_tras_rechazo_puede_reintentar_true(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    db.add(
        Pago(
            compra_id=compra.id,
            referencia_externa=f"REF-{uuid.uuid4().hex[:8]}",
            metodo="pse",
            valor=compra.total,
            estado="rechazado",
            numero_intento=1,
            fecha_expiracion=ahora + timedelta(minutes=5),
            creado_en=ahora,
            actualizado_en=ahora,
        )
    )
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(f"/api/v1/compras/{compra.id}/pagos", headers=_headers(u))
        assert resp.status_code == 200
        body = resp.json()
        assert body["pago_en_verificacion"] is False
        assert body["puede_reintentar"] is True
        assert body["intentos_usados"] == 1
        assert body["intentos_restantes"] == 2
    finally:
        fijar_reloj(None)


def test_PI12_get_pago_id_dueno_200_otro_404_admin_200(client, db, crear_usuario):
    dueno = crear_usuario(rol="pasajero")
    otro = crear_usuario(rol="pasajero")
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    _, pago, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    assert client.get(f"/api/v1/pagos/{pago.id}", headers=_headers(dueno)).status_code == 200
    assert client.get(f"/api/v1/pagos/{pago.id}", headers=_headers(otro)).status_code == 404
    assert client.get(f"/api/v1/pagos/{pago.id}", headers=_headers(admin)).status_code == 200
    assert client.get("/api/v1/pagos/99999999", headers=_headers(admin)).status_code == 404


def test_PI13_respuesta_pasarela_nunca_guarda_tarjeta_ni_cvv(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "tarjeta"},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        pago_db = db.get(Pago, resp.json()["id"])
        claves = {k.lower() for k in (pago_db.respuesta_pasarela or {})}
        assert claves.isdisjoint({"card_number", "numero_tarjeta", "cvv", "cvc", "pan", "token_tarjeta"})
        assert "respuesta_pasarela" not in resp.json()
    finally:
        fijar_reloj(None)


def test_PI14_cambios_dinamicos_par10_y_par19(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=30),
    )

    db.get(ParametroSistema, "pasarela_espera_max_min").valor = "4"
    db.get(ParametroSistema, "pago_intentos_max").valor = "1"
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        r1 = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "pse"},
            headers=_headers(u),
        )
        assert r1.status_code == 201
        assert datetime.fromisoformat(r1.json()["fecha_expiracion"]) == ahora + timedelta(minutes=4)

        pago_db = db.get(Pago, r1.json()["id"])
        pago_db.estado = "rechazado"
        db.flush()

        r2 = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "pse"},
            headers=_headers(u),
        )
        assert r2.status_code == 409
        assert r2.json()["codigo"] == "INTENTOS_PAGO_AGOTADOS"
    finally:
        fijar_reloj(None)


def test_PI15_delete_pago_tiquete_reembolso_con_app_role_permission_denied(app_engine):
    if TEST_DATABASE_URL_APP is None:
        pytest.skip("TEST_DATABASE_URL_APP no configurado")

    with Session(app_engine) as app_db:
        for tabla in ("reembolso", "tiquete", "pago"):
            with pytest.raises(ProgrammingError) as exc_info:
                app_db.execute(text(f"DELETE FROM {tabla} WHERE id = -1"))
            assert exc_info.value.orig.sqlstate == "42501"
            app_db.rollback()


@pytest.mark.concurrencia
def test_PI16_concurrencia_c10_dos_iniciar_pago_simultaneos(engine, app_engine):
    ahora = datetime.now(UTC)

    with Session(engine) as setup_db:
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2, precio=40000)
        bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1, cantidad_sillas=2)
        cond = crear_conductor(setup_db)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        u = crear_usuario_directo(setup_db, rol="pasajero")
        viaje, sillas = crear_viaje(
            setup_db, ruta=ruta, bus=bus, conductor=cond, creado_por=admin,
            salida_programada=ahora + timedelta(hours=3),
        )
        compra, _res, _ = crear_reserva_activa(
            setup_db, viaje=viaje, silla_viaje=sillas[0], usuario=u,
            fecha_expiracion=ahora + timedelta(minutes=10),
        )
        setup_db.commit()
        ids = {
            "compra": compra.id,
            "usuario": u.id,
            "viaje": viaje.id,
            "bus": bus.id,
            "cond": cond.id,
            "admin": admin.id,
            "ruta": ruta.id,
            "t1": t1.id,
            "t2": t2.id,
        }

    barrera = threading.Barrier(2)
    resultados: list[str] = []
    lock = threading.Lock()

    def intentar(metodo: str):
        barrera.wait()
        try:
            res_p = pago_service.iniciar_pago(
                None,
                compra_id=ids["compra"],
                usuario_id=ids["usuario"],
                metodo=metodo,
                session_factory=lambda: Session(app_engine),
                ahora=ahora,
            )
            with lock:
                resultados.append(f"ok:{res_p.id}")
        except ErrorNegocio as exc:
            with lock:
                resultados.append(f"err:{exc.codigo}:{exc.status}")

    try:
        h1 = threading.Thread(target=intentar, args=("pse",))
        h2 = threading.Thread(target=intentar, args=("tarjeta",))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        oks = [r for r in resultados if r.startswith("ok:")]
        errs = [r for r in resultados if r.startswith("err:")]
        assert len(oks) == 1
        assert errs == ["err:PAGO_EN_VERIFICACION:409"]
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Reembolso).where(Reembolso.pago_id.in_(select(Pago.id).where(Pago.compra_id == ids["compra"]))))
            clean_db.execute(delete(Tiquete).where(Tiquete.compra_id == ids["compra"]))
            clean_db.execute(delete(Pago).where(Pago.compra_id == ids["compra"]))
            clean_db.execute(delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(select(Reserva.id).where(Reserva.compra_id == ids["compra"]))))
            clean_db.execute(delete(Reserva).where(Reserva.compra_id == ids["compra"]))
            clean_db.execute(delete(Compra).where(Compra.id == ids["compra"]))
            clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == ids["viaje"]))
            clean_db.execute(delete(Viaje).where(Viaje.id == ids["viaje"]))
            clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus"]))
            clean_db.execute(delete(Bus).where(Bus.id == ids["bus"]))
            clean_db.execute(delete(Conductor).where(Conductor.id == ids["cond"]))
            clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
            clean_db.execute(delete(Usuario).where(Usuario.id.in_([ids["usuario"], ids["admin"]])))
            clean_db.commit()
