import threading
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import (
    Bus,
    Cancelacion,
    Compra,
    Conductor,
    DetalleReserva,
    DocumentoBus,
    Notificacion,
    Pago,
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
from app.schemas.reservas import PasajeroReservaIn, ReservaIn
from app.services import (
    conciliacion_service,
    pago_service,
    reserva_service,
    viaje_service,
)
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


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


def test_E6_01_cancelar_viaje_con_tiquetes_emitidos_reembolsa_cien_y_notifica(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    pasajero = crear_usuario(rol="pasajero")
    ruta = crear_ruta(db, precio=Decimal(65000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(minutes=10))
    compra, pago, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=pasajero, precio=Decimal(65000))

    res = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        headers=_headers(admin),
        json={"motivo": "Falla mecánica mayor"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body == {
        "viaje_id": viaje.id,
        "estado": "cancelado",
        "motivo_cancelacion": "Falla mecánica mayor",
        "reservas_liberadas": 0,
        "tiquetes_cancelados": 1,
        "reembolsos_creados": 1,
    }
    db.refresh(viaje)
    db.refresh(tiq)
    db.refresh(compra)
    db.refresh(sillas[0])
    assert viaje.estado == "cancelado"
    assert tiq.estado == "cancelado_por_empresa"
    assert compra.estado == "cancelada"
    assert sillas[0].estado == "disponible"
    canc = db.scalar(select(Cancelacion).where(Cancelacion.tiquete_id == tiq.id))
    assert canc is not None and canc.origen == "empresa" and canc.regla_aplicada == "cancelacion_viaje" and int(canc.porcentaje_reembolso) == 100
    reemb = db.scalar(select(Reembolso).where(Reembolso.pago_id == pago.id))
    assert reemb is not None and reemb.estado == "pendiente" and reemb.motivo == "cancelacion_empresa" and int(reemb.valor) == 65000
    assert db.scalar(select(Notificacion.tipo).where(Notificacion.usuario_id == pasajero.id, Notificacion.tipo == "viaje_cancelado")) == "viaje_cancelado"


def test_E6_02_cancelar_viaje_con_reservas_activas_las_libera(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    compra, reserva, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0])

    res = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        headers=_headers(admin),
        json={"motivo": "Cierre vial"},
    )
    assert res.status_code == 200
    assert res.json()["reservas_liberadas"] == 1
    db.refresh(reserva)
    db.refresh(compra)
    db.refresh(sillas[0])
    assert reserva.estado == "liberada" and reserva.motivo_cierre == "viaje_cancelado"
    assert compra.estado == "abandonada"
    assert sillas[0].estado == "disponible"


def test_E6_03_cancelar_viaje_mixto_no_toca_tiquetes_ya_cancelados(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    _, _, t_emit = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    c_prev, _, t_prev = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[2])

    sillas[1].estado = "disponible"
    t_prev.estado = "cancelado"
    c_prev.estado = "cancelada"
    db.add(
        Cancelacion(
            tiquete_id=t_prev.id,
            origen="usuario",
            regla_aplicada="estandar",
            solicitada_por_id=admin.id,
            minutos_antelacion=500,
            porcentaje_reembolso=Decimal(50),
            valor_reembolso=t_prev.precio * Decimal("0.5"),
        )
    )
    db.flush()

    res = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        headers=_headers(admin),
        json={"motivo": "Suspensión operativa"},
    )
    assert res.status_code == 200
    assert res.json()["tiquetes_cancelados"] == 1
    assert res.json()["reservas_liberadas"] == 1
    db.refresh(t_emit)
    db.refresh(t_prev)
    assert t_emit.estado == "cancelado_por_empresa"
    assert t_prev.estado == "cancelado"


def test_E6_04_cancelar_viaje_con_tiquete_abordado_409(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    tiq.estado = "abordado"
    tiq.abordado_en = datetime.now(UTC)
    tiq.abordado_por_id = admin.id
    db.flush()

    res = client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        headers=_headers(admin),
        json={"motivo": "Intento tardío"},
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "VIAJE_CON_TIQUETES_ABORDADOS"
    db.refresh(viaje)
    assert viaje.estado == "programado"


def test_E6_05_reservar_en_viaje_cancelado_422(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    pasajero = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)

    assert client.post(f"/api/v1/admin/viajes/{viaje.id}/cancelar", headers=_headers(admin), json={"motivo": "Cancelado"}).status_code == 200
    res = client.post(
        "/api/v1/reservas",
        headers=_headers(pasajero),
        json={
            "viaje_id": viaje.id,
            "pasajeros": [
                {
                    "silla_viaje_id": sillas[0].id,
                    "pasajero_nombre": "Pasajero",
                    "pasajero_tipo_documento": "CC",
                    "pasajero_numero_documento": "123456",
                }
            ],
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "VIAJE_VENTA_CERRADA"


def test_E6_06_pago_tardio_tras_e6_cae_en_e8(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    pasajero = crear_usuario(rol="pasajero")
    ruta = crear_ruta(db, precio=Decimal(50000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=2))
    compra, _, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0], usuario=pasajero, precio=Decimal(50000))

    pago_out = pago_service.iniciar_pago(
        db,
        compra_id=compra.id,
        usuario_id=pasajero.id,
        metodo="pse",
    )
    assert client.post(
        f"/api/v1/admin/viajes/{viaje.id}/cancelar",
        headers=_headers(admin),
        json={"motivo": "Viaje cancelado antes del webhook"},
    ).status_code == 200

    res = pago_service.procesar_confirmacion_pasarela(
        db,
        referencia_externa=pago_out.referencia_externa,
        estado_reportado="aprobado",
        monto_pasarela=Decimal(50000),
        payload_crudo={"status": "APPROVED"},
    )
    assert res.accion == "E8_PAGO_TARDIO"
    assert res.reembolso_id is not None
    reemb = db.get(Reembolso, res.reembolso_id)
    assert reemb is not None and reemb.motivo == "pago_tardio" and int(reemb.valor) == 50000


def test_E6_07_set_constraints_immediate_tras_e6(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[1])

    res = client.post(f"/api/v1/admin/viajes/{viaje.id}/cancelar", headers=_headers(admin), json={"motivo": "Cierre con ventas"})
    assert res.status_code == 200
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_E6_08_a_E6_10_cambiar_conductor_con_ventas_y_validaciones(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db, salida_programada=datetime.now(UTC) + timedelta(days=2))
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

    cond_apto = crear_conductor(db)
    ok = client.patch(
        f"/api/v1/admin/viajes/{viaje.id}/conductor",
        headers=_headers(admin),
        json={"conductor_id": cond_apto.id},
    )
    assert ok.status_code == 200
    assert ok.json()["conductor"]["id"] == cond_apto.id

    cond_vencido = crear_conductor(db, vencimiento_licencia=datetime.now(UTC).date() - timedelta(days=1))
    r_422 = client.patch(
        f"/api/v1/admin/viajes/{viaje.id}/conductor",
        headers=_headers(admin),
        json={"conductor_id": cond_vencido.id},
    )
    assert r_422.status_code == 422
    assert r_422.json()["codigo"] == "CONDUCTOR_NO_APTO"

    cond_cruce = crear_conductor(db)
    crear_viaje(db, conductor=cond_cruce, salida_programada=viaje.salida_programada)
    r_409 = client.patch(
        f"/api/v1/admin/viajes/{viaje.id}/conductor",
        headers=_headers(admin),
        json={"conductor_id": cond_cruce.id},
    )
    assert r_409.status_code == 409
    assert r_409.json()["codigo"] == "CRUCE_HORARIO_CONDUCTOR"

    assert client.post(f"/api/v1/admin/viajes/{viaje.id}/cancelar", headers=_headers(admin), json={"motivo": "Cancelado"}).status_code == 200
    r_est = client.patch(
        f"/api/v1/admin/viajes/{viaje.id}/conductor",
        headers=_headers(admin),
        json={"conductor_id": cond_apto.id},
    )
    assert r_est.status_code == 409
    assert r_est.json()["codigo"] == "VIAJE_ESTADO_INVALIDO"


def test_E6_11_conciliacion_c3_y_c7_limpias_tras_e6(client, db, crear_usuario):
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[1])

    assert client.post(f"/api/v1/admin/viajes/{viaje.id}/cancelar", headers=_headers(admin), json={"motivo": "Conciliación E6"}).status_code == 200
    conc = conciliacion_service.ejecutar_conciliacion(db)
    por_codigo = {c.codigo: c.cantidad for c in conc.consultas}
    assert por_codigo["C3"] == 0
    assert por_codigo["C7"] == 0


@pytest.mark.concurrencia
def test_E6_12_concurrencia_e6_contra_reserva_e1(engine, app_engine):
    ahora = datetime.now(UTC)
    with Session(engine) as ses:
        admin = crear_usuario_directo(ses, rol="administrador")
        pasajero = crear_usuario_directo(ses, rol="pasajero")
        t1 = crear_terminal(ses)
        t2 = crear_terminal(ses)
        ruta = crear_ruta(ses, origen=t1, destino=t2, precio=Decimal(50000))
        bus, _ = crear_bus_apto(ses, terminal_actual=t1, capacidad=2)
        cond = crear_conductor(ses)
        viaje, sillas = crear_viaje(
            ses,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            creado_por=admin,
            salida_programada=ahora + timedelta(days=2),
        )
        compra, pago, tiq = crear_compra_pagada(ses, viaje=viaje, silla_viaje=sillas[0], usuario=pasajero)
        ses.commit()
        ids = {
            "admin": admin.id,
            "pasajero": pasajero.id,
            "viaje": viaje.id,
            "silla_libre": sillas[1].id,
            "compra": compra.id,
            "pago": pago.id,
            "tiq": tiq.id,
            "bus": bus.id,
            "cond": cond.id,
            "ruta": ruta.id,
            "t1": t1.id,
            "t2": t2.id,
        }

    barrera = threading.Barrier(2)
    resultados: dict[str, str] = {}
    lock = threading.Lock()

    def correr_e6():
        barrera.wait()
        out = viaje_service.cancelar_viaje(
            None,
            ids["viaje"],
            "Cancelación concurrente",
            actor_id=ids["admin"],
            session_factory=lambda: Session(app_engine),
        )
        with lock:
            resultados["e6"] = out.estado

    def correr_e1():
        barrera.wait()
        try:
            reserva_service.crear_reserva(
                None,
                usuario_id=ids["pasajero"],
                datos=ReservaIn(
                    viaje_id=ids["viaje"],
                    pasajeros=[
                        PasajeroReservaIn(
                            silla_viaje_id=ids["silla_libre"],
                            pasajero_nombre="Pasajero E1",
                            pasajero_tipo_documento="CC",
                            pasajero_numero_documento=uuid.uuid4().hex[:8],
                        )
                    ],
                ),
                session_factory=lambda: Session(app_engine),
            )
            with lock:
                resultados["e1"] = "ok"
        except ErrorNegocio as exc:
            with lock:
                resultados["e1"] = f"err:{exc.codigo}"

    try:
        h1 = threading.Thread(target=correr_e6)
        h2 = threading.Thread(target=correr_e1)
        h1.start()
        h2.start()
        h1.join()
        h2.join()
        assert resultados["e6"] == "cancelado"
        assert "e1" in resultados
        with Session(engine) as check_db:
            conc = conciliacion_service.ejecutar_conciliacion(check_db)
            assert {c.codigo: c.cantidad for c in conc.consultas}["C7"] == 0
            assert check_db.scalar(
                select(SillaViaje.id).where(SillaViaje.viaje_id == ids["viaje"], SillaViaje.estado != "disponible")
            ) is None
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Notificacion).where(Notificacion.usuario_id == ids["pasajero"]))
            compras_viaje = list(clean_db.scalars(select(Compra.id).where(Compra.viaje_id == ids["viaje"])).all())
            if compras_viaje:
                pagos_viaje = list(clean_db.scalars(select(Pago.id).where(Pago.compra_id.in_(compras_viaje))).all())
                if pagos_viaje:
                    clean_db.execute(delete(Reembolso).where(Reembolso.pago_id.in_(pagos_viaje)))
                clean_db.execute(delete(Cancelacion).where(Cancelacion.tiquete_id == ids["tiq"]))
                clean_db.execute(delete(Tiquete).where(Tiquete.viaje_id == ids["viaje"]))
                clean_db.execute(delete(Pago).where(Pago.compra_id.in_(compras_viaje)))
                res_viaje = list(clean_db.scalars(select(Reserva.id).where(Reserva.compra_id.in_(compras_viaje))).all())
                if res_viaje:
                    clean_db.execute(delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(res_viaje)))
                    clean_db.execute(delete(Reserva).where(Reserva.id.in_(res_viaje)))
                clean_db.execute(delete(Compra).where(Compra.id.in_(compras_viaje)))
            clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == ids["viaje"]))
            clean_db.execute(delete(Viaje).where(Viaje.id == ids["viaje"]))
            clean_db.execute(delete(DocumentoBus).where(DocumentoBus.bus_id == ids["bus"]))
            clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus"]))
            clean_db.execute(delete(Bus).where(Bus.id == ids["bus"]))
            clean_db.execute(delete(Conductor).where(Conductor.id == ids["cond"]))
            clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
            try:
                with clean_db.begin_nested():
                    clean_db.execute(delete(Usuario).where(Usuario.id == ids["admin"]))
            except IntegrityError:
                clean_db.execute(update(Usuario).where(Usuario.id == ids["admin"]).values(estado="inactivo"))
            clean_db.commit()
