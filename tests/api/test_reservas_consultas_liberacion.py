import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import (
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
from app.services import reserva_service
from app.utils.fechas import fecha_bogota, fijar_reloj
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


def test_CO01_get_reserva_activa_200_y_404_si_no_tiene(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    fijar_reloj(lambda: ahora)
    try:
        assert client.get("/api/v1/reservas/activa", headers=_headers(u)).status_code == 404

        viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
        _, res, _ = crear_reserva_activa(
            db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora + timedelta(minutes=7),
        )
        resp = client.get("/api/v1/reservas/activa", headers=_headers(u))
        assert resp.status_code == 200
        assert resp.json()["id"] == res.id
        assert resp.json()["segundos_restantes"] == 420
    finally:
        fijar_reloj(None)


def test_CO02_get_reserva_activa_404_si_ya_vencio_sin_pago(client, db, crear_usuario):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u,
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get("/api/v1/reservas/activa", headers=_headers(u))
        assert resp.status_code == 404
        assert resp.json()["codigo"] == "RESERVA_NO_ENCONTRADA"
    finally:
        fijar_reloj(None)


def test_CO03_get_reserva_id_dueno_200_otro_404_admin_200(client, db, crear_usuario):
    dueno = crear_usuario(rol="pasajero")
    otro = crear_usuario(rol="pasajero")
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    _, res, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    assert client.get(f"/api/v1/reservas/{res.id}", headers=_headers(dueno)).status_code == 200
    assert client.get(f"/api/v1/reservas/{res.id}", headers=_headers(otro)).status_code == 404
    assert client.get(f"/api/v1/reservas/{res.id}", headers=_headers(admin)).status_code == 200


def test_CO04_liberar_reserva_activa_200(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, res, det = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    fijar_reloj(lambda: ahora + timedelta(minutes=1))
    try:
        resp = client.post(f"/api/v1/reservas/{res.id}/liberar", headers=_headers(u))
        assert resp.status_code == 200
        assert resp.json()["estado"] == "liberada"
        assert resp.json()["motivo_cierre"] == "voluntaria"

        db.refresh(res)
        db.refresh(det)
        db.refresh(compra)
        db.refresh(sillas[0])
        assert res.estado == "liberada"
        assert res.motivo_cierre == "voluntaria"
        assert res.cerrada_en is not None
        assert det.activo is False
        assert compra.estado == "abandonada"
        assert sillas[0].estado == "disponible"
    finally:
        fijar_reloj(None)


def test_CO05_tras_liberar_silla_disponible_y_puede_reservar_de_nuevo(
    client,
    db,
    crear_usuario,
):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))

    fijar_reloj(lambda: ahora)
    try:
        r1 = client.post(
            "/api/v1/reservas",
            json={
                "viaje_id": viaje.id,
                "pasajeros": [
                    {
                        "silla_viaje_id": sillas[0].id,
                        "pasajero_nombre": "Ana Torres",
                        "pasajero_tipo_documento": "CC",
                        "pasajero_numero_documento": "1098111",
                    }
                ],
            },
            headers=_headers(u),
        )
        assert r1.status_code == 201
        rid = r1.json()["id"]

        lib = client.post(f"/api/v1/reservas/{rid}/liberar", headers=_headers(u))
        assert lib.status_code == 200

        r2 = client.post(
            "/api/v1/reservas",
            json={
                "viaje_id": viaje.id,
                "pasajeros": [
                    {
                        "silla_viaje_id": sillas[0].id,
                        "pasajero_nombre": "Ana Torres",
                        "pasajero_tipo_documento": "CC",
                        "pasajero_numero_documento": "1098111",
                    }
                ],
            },
            headers=_headers(u),
        )
        assert r2.status_code == 201
    finally:
        fijar_reloj(None)


def test_CO06_liberar_reserva_ajena_404(client, db, crear_usuario):
    dueno = crear_usuario(rol="pasajero")
    otro = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)
    _, res, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    resp = client.post(f"/api/v1/reservas/{res.id}/liberar", headers=_headers(otro))
    assert resp.status_code == 404
    assert resp.json()["codigo"] == "RESERVA_NO_ENCONTRADA"


def test_CO07_liberar_reserva_confirmada_expirada_o_liberada_409(
    client,
    db,
    crear_usuario,
):
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)

    _, res_lib, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0], usuario=u)
    assert client.post(f"/api/v1/reservas/{res_lib.id}/liberar", headers=_headers(u)).status_code == 200
    rep = client.post(f"/api/v1/reservas/{res_lib.id}/liberar", headers=_headers(u))
    assert rep.status_code == 409
    assert rep.json()["codigo"] == "RESERVA_NO_ACTIVA"

    comp_conf, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1], usuario=u)
    res_conf = db.scalar(select(Reserva).where(Reserva.compra_id == comp_conf.id))
    assert (
        client.post(f"/api/v1/reservas/{res_conf.id}/liberar", headers=_headers(u)).status_code
        == 409
    )

    _, res_exp, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[2], usuario=u)
    res_exp.estado = "expirada"
    res_exp.cerrada_en = datetime.now(UTC)
    sillas[2].estado = "disponible"
    db.flush()
    assert (
        client.post(f"/api/v1/reservas/{res_exp.id}/liberar", headers=_headers(u)).status_code
        == 409
    )


def test_CO08_liberar_con_pago_pendiente_deja_pago_intacto(client, db, crear_usuario):
    ahora = datetime.now(UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)
    compra, res, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    pago = Pago(
        compra_id=compra.id,
        referencia_externa="REF-CO08",
        metodo="pse",
        valor=compra.total,
        estado="pendiente",
        numero_intento=1,
        fecha_expiracion=ahora + timedelta(minutes=15),
    )
    db.add(pago)
    db.flush()

    resp = client.post(f"/api/v1/reservas/{res.id}/liberar", headers=_headers(u))
    assert resp.status_code == 200
    db.refresh(pago)
    assert pago.estado == "pendiente"


def test_CO09_mis_compras_filtra_ordena_y_pagina(client, db, crear_usuario):
    u1 = crear_usuario(rol="pasajero")
    u2 = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)

    c1, _, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=u1)
    c2, _, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[1], usuario=u1)
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[2], usuario=u2)

    resp = client.get(
        "/api/v1/mis-compras",
        params={"pagina": 1, "tamano": 10},
        headers=_headers(u1),
    )
    assert resp.status_code == 200
    assert [item["id"] for item in resp.json()["items"]] == [c2.id, c1.id]

    solo_pend = client.get(
        "/api/v1/mis-compras",
        params={"estado": "pendiente"},
        headers=_headers(u1),
    )
    assert [item["id"] for item in solo_pend.json()["items"]] == [c2.id]


def test_CO10_mis_compras_detalle_dueno_200_otro_404_admin_200(client, db, crear_usuario):
    dueno = crear_usuario(rol="pasajero")
    otro = crear_usuario(rol="pasajero")
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    compra, _, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    r_dueno = client.get(f"/api/v1/mis-compras/{compra.id}", headers=_headers(dueno))
    assert r_dueno.status_code == 200
    body = r_dueno.json()
    assert body["viaje"]["id"] == viaje.id
    assert body["reserva"] is not None
    assert len(body["detalles"]) == 1

    assert client.get(f"/api/v1/mis-compras/{compra.id}", headers=_headers(otro)).status_code == 404
    assert client.get(f"/api/v1/mis-compras/{compra.id}", headers=_headers(admin)).status_code == 200


def test_CO11_admin_compras_permisos(client, crear_usuario):
    assert client.get("/api/v1/admin/compras").status_code == 401
    assert (
        client.get(
            "/api/v1/admin/compras",
            headers=_headers(crear_usuario(rol="pasajero")),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/compras",
            headers=_headers(crear_usuario(rol="operador")),
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/compras",
            headers=_headers(crear_usuario(rol="administrador")),
        ).status_code
        == 200
    )


def test_CO12_admin_compras_filtros_y_paginacion(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    u1 = crear_usuario(rol="pasajero")
    u2 = crear_usuario(rol="pasajero")
    v1, s1 = crear_viaje(db)
    v2, s2 = crear_viaje(db)

    c1, _, _ = crear_compra_pagada(db, viaje=v1, silla_viaje=s1[0], usuario=u1)
    crear_reserva_activa(db, viaje=v2, silla_viaje=s2[0], usuario=u2)

    fecha_hoy = fecha_bogota(datetime.now(UTC))
    resp = client.get(
        "/api/v1/admin/compras",
        params={
            "usuario_id": u1.id,
            "viaje_id": v1.id,
            "estado": "pagada",
            "fecha_desde": fecha_hoy.isoformat(),
            "fecha_hasta": fecha_hoy.isoformat(),
            "pagina": 1,
            "tamano": 5,
        },
        headers=_headers(admin),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == c1.id


def test_CO13_set_constraints_all_immediate_tras_liberar(client, db, crear_usuario):
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)
    _, res, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0], usuario=u)

    resp = client.post(f"/api/v1/reservas/{res.id}/liberar", headers=_headers(u))
    assert resp.status_code == 200
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


@pytest.mark.concurrencia
def test_CO14_concurrencia_dos_liberar_simultaneos_misma_reserva(engine, app_engine):
    ahora = datetime.now(UTC)

    with Session(engine) as setup_db:
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2)
        bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1, cantidad_sillas=2)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        u = crear_usuario_directo(setup_db, rol="pasajero")
        viaje, sillas = crear_viaje(
            setup_db,
            ruta=ruta,
            bus=bus,
            creado_por=admin,
            salida_programada=ahora + timedelta(hours=3),
        )
        compra, res, _ = crear_reserva_activa(
            setup_db,
            viaje=viaje,
            silla_viaje=sillas[0],
            usuario=u,
            fecha_expiracion=ahora + timedelta(minutes=10),
        )
        setup_db.commit()

        ids = {
            "t_ids": [t1.id, t2.id],
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "cond_id": viaje.conductor_id,
            "viaje_id": viaje.id,
            "compra_id": compra.id,
            "res_id": res.id,
            "u_ids": [admin.id, u.id],
            "usuario": u,
        }

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str | int]] = []
    lock = threading.Lock()

    def liberar():
        barrera.wait()
        try:
            out = reserva_service.liberar_reserva(
                None,
                ids["res_id"],
                ids["usuario"],
                session_factory=lambda: Session(app_engine),
                ahora=ahora + timedelta(seconds=10),
            )
            with lock:
                resultados.append(("ok", out.estado))
        except ErrorNegocio as exc:
            with lock:
                resultados.append(("error", exc.codigo))

    try:
        h1 = threading.Thread(target=liberar)
        h2 = threading.Thread(target=liberar)
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert sorted(resultados, key=lambda x: x[0]) == [
            ("error", "RESERVA_NO_ACTIVA"),
            ("ok", "liberada"),
        ]
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(
                delete(DetalleReserva).where(DetalleReserva.reserva_id == ids["res_id"])
            )
            clean_db.execute(delete(Reserva).where(Reserva.id == ids["res_id"]))
            clean_db.execute(delete(Compra).where(Compra.id == ids["compra_id"]))
            clean_db.execute(
                delete(SillaViaje).where(SillaViaje.viaje_id == ids["viaje_id"])
            )
            clean_db.execute(delete(Viaje).where(Viaje.id == ids["viaje_id"]))
            clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus_id"]))
            clean_db.execute(delete(Bus).where(Bus.id == ids["bus_id"]))
            clean_db.execute(delete(Conductor).where(Conductor.id == ids["cond_id"]))
            clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta_id"]))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_(ids["t_ids"])))
            clean_db.execute(delete(Usuario).where(Usuario.id.in_(ids["u_ids"])))
            clean_db.commit()
