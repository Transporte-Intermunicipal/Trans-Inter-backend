from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import create_access_token
from app.gateways import PasarelaSimulador
from app.models import (
    Compra,
    DetalleReserva,
    Pago,
    Reembolso,
    Reserva,
    Tiquete,
)
from app.utils.fechas import fijar_reloj
from app.workers.jobs.reintentar_reembolsos import ejecutar_reintentar_reembolsos
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


def test_SIM01_consulta_y_simulacion_aprobar_emite_tiquetes(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    dueno = crear_usuario(rol="pasajero")
    otro = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, precio=45000)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=dueno,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp_init = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "tarjeta"},
            headers=_headers(dueno),
        )
        assert resp_init.status_code == 201
        pago_data = resp_init.json()
        ref = pago_data["referencia_externa"]
        assert f"/simulador-pago/{ref}" in pago_data["url_pago"]

        # Dueño consulta por referencia, otro usuario recibe 404
        assert (
            client.get(f"/api/v1/pagos/por-referencia/{ref}", headers=_headers(otro)).status_code
            == 404
        )
        resp_get = client.get(f"/api/v1/pagos/por-referencia/{ref}", headers=_headers(dueno))
        assert resp_get.status_code == 200
        assert resp_get.json()["estado"] == "pendiente"

        # Aprobar desde la UI simulada ejecuta webhook firmado y emite tiquete
        resp_sim = client.post(
            f"/api/v1/pagos/por-referencia/{ref}/simular",
            json={"accion": "aprobar"},
            headers=_headers(dueno),
        )
        assert resp_sim.status_code == 200
        sim_body = resp_sim.json()
        assert sim_body["procesado"] is True
        assert sim_body["pago_estado"] == "aprobado"
        assert sim_body["tiquetes_emitidos"] == 1

        db.expire_all()
        pago = db.scalar(select(Pago).where(Pago.referencia_externa == ref))
        reserva = db.scalar(select(Reserva).where(Reserva.compra_id == compra.id))
        tiquetes = list(db.scalars(select(Tiquete).where(Tiquete.compra_id == compra.id)).all())
        assert pago.estado == "aprobado"
        assert reserva.estado == "confirmada"
        assert len(tiquetes) == 1
    finally:
        fijar_reloj(None)


def test_SIM02_rechazar_y_monto_inconsistente_y_bloqueo_si_no_es_simulador(
    client, db, crear_usuario, monkeypatch
):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    dueno = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=dueno,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    fijar_reloj(lambda: ahora)
    try:
        p1 = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "pse"},
            headers=_headers(dueno),
        ).json()
        r1 = client.post(
            f"/api/v1/pagos/por-referencia/{p1['referencia_externa']}/simular",
            json={"accion": "rechazar"},
            headers=_headers(dueno),
        )
        assert r1.status_code == 200
        assert r1.json()["pago_estado"] == "rechazado"

        # Segundo intento: monto inconsistente -> en_revision
        p2 = client.post(
            f"/api/v1/compras/{compra.id}/pagos",
            json={"metodo": "tarjeta"},
            headers=_headers(dueno),
        ).json()
        r2 = client.post(
            f"/api/v1/pagos/por-referencia/{p2['referencia_externa']}/simular",
            json={"accion": "monto_inconsistente"},
            headers=_headers(dueno),
        )
        assert r2.status_code == 200
        assert r2.json()["pago_estado"] == "en_revision"

        # Si PASARELA_PROVIDER != 'simulador', bloquea con 409
        monkeypatch.setenv("PASARELA_PROVIDER", "mercadopago")
        get_settings.cache_clear()
        r_block = client.post(
            f"/api/v1/pagos/por-referencia/{p2['referencia_externa']}/simular",
            json={"accion": "aprobar"},
            headers=_headers(dueno),
        )
        assert r_block.status_code == 409
        assert r_block.json()["codigo"] == "PASARELA_NO_SIMULADOR"
    finally:
        fijar_reloj(None)
        get_settings.cache_clear()


def test_SIM03_simulador_reembolso_fallar_escala_a_en_revision(engine, app_engine):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    with Session(engine) as db:
        viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
        compra, pago, tiquete = crear_compra_pagada(
            db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(60000)
        )
        reembolso = Reembolso(
            pago_id=pago.id,
            cancelacion_id=None,
            motivo="pago_tardio",
            valor=Decimal(60000),
            estado="pendiente",
            intentos=0,
        )
        db.add(reembolso)
        db.commit()
        reembolso_id = int(reembolso.id)
        pago_id = int(pago.id)
        compra_id = int(compra.id)
        tiquete_id = int(tiquete.id)

    sim_fallo = PasarelaSimulador(
        webhook_secret=get_settings().pasarela_webhook_secret,
        reembolso_fallar=True,
    )
    directo = sim_fallo.solicitar_reembolso(
        referencia_pago="SIM-TEST",
        valor=60000,
        motivo="pago_tardio",
    )
    assert directo.estado == "fallido"

    try:
        # 3 intentos fallidos -> escala automaticamente a en_revision (PAR-11 = 3)
        res1 = ejecutar_reintentar_reembolsos(
            lambda: Session(app_engine), pasarela=sim_fallo, ahora=ahora
        )
        res2 = ejecutar_reintentar_reembolsos(
            lambda: Session(app_engine), pasarela=sim_fallo, ahora=ahora
        )
        res3 = ejecutar_reintentar_reembolsos(
            lambda: Session(app_engine), pasarela=sim_fallo, ahora=ahora
        )
        assert res1["fallidos"] == 1
        assert res2["fallidos"] == 1
        assert res3["en_revision"] == 1

        with Session(engine) as check_db:
            reem = check_db.get(Reembolso, reembolso_id)
            assert reem.estado == "en_revision"
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Reembolso).where(Reembolso.id == reembolso_id))
            clean_db.execute(delete(Tiquete).where(Tiquete.id == tiquete_id))
            clean_db.execute(delete(Pago).where(Pago.id == pago_id))
            clean_db.execute(
                delete(DetalleReserva).where(
                    DetalleReserva.reserva_id.in_(
                        select(Reserva.id).where(Reserva.compra_id == compra_id)
                    )
                )
            )
            clean_db.execute(delete(Reserva).where(Reserva.compra_id == compra_id))
            clean_db.execute(delete(Compra).where(Compra.id == compra_id))
            clean_db.commit()
