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
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Usuario,
    Viaje,
)
from app.schemas.reservas import PasajeroReservaIn, ReservaIn
from app.services import reserva_service
from app.utils.fechas import fijar_reloj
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


def _pasajero(silla_id: int, doc: str = "1098111222", tipo: str = "CC") -> dict:
    return {
        "silla_viaje_id": silla_id,
        "pasajero_nombre": "Ana María Torres",
        "pasajero_tipo_documento": tipo,
        "pasajero_numero_documento": doc,
    }


def test_RE01_sin_token_401(client):
    assert client.post("/api/v1/reservas", json={"viaje_id": 1, "pasajeros": []}).status_code == 401


def test_RE02_crear_reserva_1_pasajero_201(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    ruta = crear_ruta(db, precio=25000)
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=3))

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[0].id)]},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["estado"] == "activa"
        assert body["total"] == 25000
        assert body["segundos_restantes"] == 600
        assert len(body["detalles"]) == 1

        compra = db.get(Compra, body["compra_id"])
        reserva = db.get(Reserva, body["id"])
        detalle = db.get(DetalleReserva, body["detalles"][0]["id"])
        db.refresh(sillas[0])
        assert compra.estado == "pendiente"
        assert reserva.estado == "activa"
        assert detalle.activo is True
        assert sillas[0].estado == "reservada"
    finally:
        fijar_reloj(None)


def test_RE03_crear_reserva_5_pasajeros_incluyendo_ti_y_rc(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, precio=30000)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=6)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=3))

    tipos = ["CC", "TI", "CE", "PAS", "RC"]
    pasajeros = [_pasajero(sillas[i].id, doc=f"DOC10{i}", tipo=tipos[i]) for i in range(5)]

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": pasajeros},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        assert resp.json()["total"] == 150000
        assert len(resp.json()["detalles"]) == 5
    finally:
        fijar_reloj(None)


def test_RE04_maximo_pasajeros_par05_y_cambio_dinamico(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=8)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=3))

    pasajeros = [_pasajero(sillas[i].id, doc=f"PAS20{i}") for i in range(6)]
    fijar_reloj(lambda: ahora)
    try:
        excede = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": pasajeros},
            headers=_headers(u),
        )
        assert excede.status_code == 422
        assert excede.json()["codigo"] == "MAXIMO_PASAJEROS_EXCEDIDO"

        db.get(ParametroSistema, "compra_max_pasajeros").valor = "6"
        db.flush()

        ok = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": pasajeros},
            headers=_headers(u),
        )
        assert ok.status_code == 201
    finally:
        fijar_reloj(None)


def test_RE05_cambio_precio_ruta_despues_no_altera_reserva(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    ruta = crear_ruta(db, precio=40000)
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=3))

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[0].id)]},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        rid = resp.json()["id"]

        ruta.precio = 90000
        db.flush()

        det = client.get(f"/api/v1/reservas/{rid}", headers=_headers(u))
        assert det.status_code == 200
        assert det.json()["total"] == 40000
        assert det.json()["detalles"][0]["precio"] == 40000
    finally:
        fijar_reloj(None)


def test_RE06_viaje_inexistente_404_y_no_programado_422(client, db, crear_usuario):
    u = crear_usuario(rol="pasajero")
    ahora = datetime.now(UTC)
    admin = crear_usuario(rol="administrador")

    assert (
        client.post(
            "/api/v1/reservas",
            json={"viaje_id": 99999999, "pasajeros": [_pasajero(1)]},
            headers=_headers(u),
        ).status_code
        == 404
    )

    v_curso, s_curso = crear_viaje(db, estado="en_curso", salida_real=ahora)
    v_fin, s_fin = crear_viaje(
        db,
        estado="finalizado",
        salida_real=ahora - timedelta(hours=2),
        llegada_real=ahora,
    )
    v_canc, s_canc = crear_viaje(
        db,
        estado="cancelado",
        motivo_cancelacion="Cerrado",
        cancelado_por_id=admin.id,
        cancelado_en=ahora,
    )
    for viaje, sillas in ((v_curso, s_curso), (v_fin, s_fin), (v_canc, s_canc)):
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[0].id)]},
            headers=_headers(u),
        )
        assert resp.status_code == 422
        assert resp.json()["codigo"] == "VIAJE_VENTA_CERRADA"


def test_RE07_viaje_programado_fuera_de_ventana_422(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    v_cerca, s_cerca = crear_viaje(db, salida_programada=ahora + timedelta(minutes=20))
    v_lejos, s_lejos = crear_viaje(db, salida_programada=ahora + timedelta(days=8))

    fijar_reloj(lambda: ahora)
    try:
        for v, s in ((v_cerca, s_cerca), (v_lejos, s_lejos)):
            resp = client.post(
                "/api/v1/reservas",
                json={"viaje_id": v.id, "pasajeros": [_pasajero(s[0].id)]},
                headers=_headers(u),
            )
            assert resp.status_code == 422
            assert resp.json()["codigo"] == "VIAJE_VENTA_CERRADA"
    finally:
        fijar_reloj(None)


def test_RE08_silla_inexistente_o_de_otro_viaje_422(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    v1, _ = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    _, s2 = crear_viaje(db, salida_programada=ahora + timedelta(hours=4))

    fijar_reloj(lambda: ahora)
    try:
        r1 = client.post(
            "/api/v1/reservas",
            json={"viaje_id": v1.id, "pasajeros": [_pasajero(99999999)]},
            headers=_headers(u),
        )
        assert r1.status_code == 422
        assert r1.json()["codigo"] == "SILLA_INVALIDA"

        r2 = client.post(
            "/api/v1/reservas",
            json={"viaje_id": v1.id, "pasajeros": [_pasajero(s2[0].id)]},
            headers=_headers(u),
        )
        assert r2.status_code == 422
        assert r2.json()["codigo"] == "SILLA_INVALIDA"
    finally:
        fijar_reloj(None)


def test_RE09_silla_reservada_u_ocupada_409_con_sugerencias(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u1 = crear_usuario(rol="pasajero")
    u2 = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=3))

    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[1],
        usuario=u1,
        fecha_expiracion=ahora + timedelta(minutes=10),
    )

    fijar_reloj(lambda: ahora)
    try:
        for sv in (sillas[0], sillas[1]):
            resp = client.post(
                "/api/v1/reservas",
                json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sv.id)]},
                headers=_headers(u2),
            )
            assert resp.status_code == 409
            body = resp.json()
            assert body["codigo"] == "SILLA_NO_DISPONIBLE"
            assert body["detalles"]["sillas_no_disponibles"] == [sv.id]
            assert [s["id"] for s in body["detalles"]["sillas_sugeridas"]] == [
                sillas[2].id,
                sillas[3].id,
            ]
    finally:
        fijar_reloj(None)


def test_RE10_sin_sillas_libres_sugerencias_vacias(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=1)
    viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(hours=3))
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[0].id)]},
            headers=_headers(u),
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "SILLA_NO_DISPONIBLE"
        assert resp.json()["detalles"]["sillas_sugeridas"] == []
    finally:
        fijar_reloj(None)


def test_RE11_segunda_reserva_activa_usuario_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    _, res_activa, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u,
        fecha_expiracion=ahora + timedelta(minutes=8),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[1].id)]},
            headers=_headers(u),
        )
        assert resp.status_code == 409
        body = resp.json()
        assert body["codigo"] == "RESERVA_ACTIVA_EXISTENTE"
        assert body["detalles"]["reserva_id"] == res_activa.id
    finally:
        fijar_reloj(None)


def test_RE12_usuario_con_reserva_previa_vencida_logra_crear_201(client, db, crear_usuario):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    _, res_vencida, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u,
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[1].id)]},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        db.refresh(res_vencida)
        db.refresh(sillas[0])
        assert res_vencida.estado == "expirada"
        assert sillas[0].estado == "disponible"
    finally:
        fijar_reloj(None)


def test_RE13_silla_en_reserva_vencida_sin_pago_puede_reservarse_201(client, db, crear_usuario):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    u1 = crear_usuario(rol="pasajero")
    u2 = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    _, res_vencida, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u1,
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[0].id)]},
            headers=_headers(u2),
        )
        assert resp.status_code == 201
        db.refresh(res_vencida)
        assert res_vencida.estado == "expirada"
    finally:
        fijar_reloj(None)


def test_RE14_silla_en_reserva_vencida_con_pago_gracia_par02_409(client, db, crear_usuario):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    u1 = crear_usuario(rol="pasajero")
    u2 = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        usuario=u1,
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )
    db.add(
        Pago(
            compra_id=compra.id,
            referencia_externa="REF-RE14",
            metodo="pse",
            valor=compra.total,
            estado="pendiente",
            numero_intento=1,
            fecha_expiracion=ahora + timedelta(minutes=5),
        )
    )
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[0].id)]},
            headers=_headers(u2),
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "SILLA_NO_DISPONIBLE"
    finally:
        fijar_reloj(None)


def test_RE15_pasajero_con_tiquete_emitido_en_viaje_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={
                "viaje_id": viaje.id,
                "pasajeros": [
                    _pasajero(
                        sillas[1].id,
                        doc=tiq.pasajero_numero_documento,
                        tipo=tiq.pasajero_tipo_documento,
                    )
                ],
            },
            headers=_headers(u),
        )
        assert resp.status_code == 409
        assert resp.json()["codigo"] == "PASAJERO_YA_TIENE_TIQUETE"
    finally:
        fijar_reloj(None)


def test_RE16_pasajero_con_tiquete_cancelado_puede_reservar_201(client, db, crear_usuario):
    from app.models import Cancelacion

    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    compra, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

    tiq.estado = "cancelado"
    sillas[0].estado = "disponible"
    compra.estado = "cancelada"
    db.add(
        Cancelacion(
            tiquete_id=tiq.id,
            origen="usuario",
            regla_aplicada="estandar",
            solicitada_por_id=u.id,
            minutos_antelacion=180,
            porcentaje_reembolso=0,
            valor_reembolso=0,
        )
    )
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={
                "viaje_id": viaje.id,
                "pasajeros": [
                    _pasajero(
                        sillas[1].id,
                        doc=tiq.pasajero_numero_documento,
                        tipo=tiq.pasajero_tipo_documento,
                    )
                ],
            },
            headers=_headers(u),
        )
        assert resp.status_code == 201
    finally:
        fijar_reloj(None)


def test_RE17_documento_repetido_en_misma_solicitud_422(client, db, crear_usuario):
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)
    resp = client.post(
        "/api/v1/reservas",
        json={
            "viaje_id": viaje.id,
            "pasajeros": [
                _pasajero(sillas[0].id, doc="100999"),
                _pasajero(sillas[1].id, doc="100999"),
            ],
        },
        headers=_headers(u),
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "DOCUMENTO_DUPLICADO_EN_RESERVA"


def test_RE18_silla_repetida_en_misma_solicitud_422(client, db, crear_usuario):
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db)
    resp = client.post(
        "/api/v1/reservas",
        json={
            "viaje_id": viaje.id,
            "pasajeros": [
                _pasajero(sillas[0].id, doc="1001"),
                _pasajero(sillas[0].id, doc="1002"),
            ],
        },
        headers=_headers(u),
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "SILLA_INVALIDA"


def test_RE19_set_constraints_all_immediate_pasa_espejo_y_cupo(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    u = crear_usuario(rol="pasajero")
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))

    fijar_reloj(lambda: ahora)
    try:
        resp = client.post(
            "/api/v1/reservas",
            json={"viaje_id": viaje.id, "pasajeros": [_pasajero(sillas[0].id)]},
            headers=_headers(u),
        )
        assert resp.status_code == 201
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    finally:
        fijar_reloj(None)


def test_RE20_delete_compra_reserva_detalle_con_app_role_permission_denied(db):
    viaje, sillas = crear_viaje(db)
    compra, reserva, detalle = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0])
    for tabla, rid in (
        ("detalle_reserva", detalle.id),
        ("reserva", reserva.id),
        ("compra", compra.id),
    ):
        with pytest.raises(ProgrammingError) as exc_info:
            db.execute(text(f"DELETE FROM {tabla} WHERE id = :id"), {"id": rid})
            db.flush()
        assert "permission denied" in str(exc_info.value).lower()
        db.rollback()


@pytest.mark.concurrencia
def test_RE21_concurrencia_c01_dos_usuarios_misma_silla(engine, app_engine):
    ident = uuid.uuid4().hex[:8]
    params_creados: list[str] = []
    ahora = datetime.now(UTC)

    with Session(engine) as setup_db:
        for clave, valor in (
            ("reserva_duracion_min", "10"),
            ("compra_max_pasajeros", "5"),
            ("reservas_activas_max_usuario", "1"),
            ("venta_cierre_antes_min", "30"),
            ("venta_anticipacion_max_dias", "7"),
        ):
            if setup_db.get(ParametroSistema, clave) is None:
                setup_db.add(
                    ParametroSistema(
                        clave=clave,
                        valor=valor,
                        tipo_dato="entero",
                        descripcion="Param conc RE21",
                    )
                )
                params_creados.append(clave)

        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2)
        bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1, cantidad_sillas=3)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        u1 = crear_usuario_directo(setup_db, rol="pasajero")
        u2 = crear_usuario_directo(setup_db, rol="pasajero")
        viaje, sillas = crear_viaje(
            setup_db,
            ruta=ruta,
            bus=bus,
            creado_por=admin,
            salida_programada=ahora + timedelta(hours=3),
        )
        setup_db.commit()

        ids = {
            "t_ids": [t1.id, t2.id],
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "cond_id": viaje.conductor_id,
            "viaje_id": viaje.id,
            "silla_target": sillas[0].id,
            "u_ids": [admin.id, u1.id, u2.id],
        }

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, object]] = []
    lock = threading.Lock()

    def reservar(uid: int, doc: str):
        payload = ReservaIn(
            viaje_id=ids["viaje_id"],
            pasajeros=[
                PasajeroReservaIn(
                    silla_viaje_id=ids["silla_target"],
                    pasajero_nombre=f"Conc {ident}",
                    pasajero_tipo_documento="CC",
                    pasajero_numero_documento=doc,
                )
            ],
        )
        barrera.wait()
        try:
            out = reserva_service.crear_reserva(
                None,
                usuario_id=uid,
                datos=payload,
                session_factory=lambda: Session(app_engine),
                ahora=ahora,
            )
            with lock:
                resultados.append(("ok", out.id))
        except ErrorNegocio as exc:
            with lock:
                resultados.append(("error", (exc.codigo, exc.detalles)))

    try:
        h1 = threading.Thread(target=reservar, args=(ids["u_ids"][1], f"DOC1{ident}"))
        h2 = threading.Thread(target=reservar, args=(ids["u_ids"][2], f"DOC2{ident}"))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        oks = [r for r in resultados if r[0] == "ok"]
        errs = [r for r in resultados if r[0] == "error"]
        assert len(oks) == 1
        assert len(errs) == 1
        assert errs[0][1][0] == "SILLA_NO_DISPONIBLE"  # type: ignore[index]
        assert len(errs[0][1][1]["sillas_sugeridas"]) == 2  # type: ignore[index]
    finally:
        with Session(engine) as clean_db:
            comp_ids = list(
                clean_db.scalars(
                    select(Compra.id).where(Compra.viaje_id == ids["viaje_id"])
                ).all()
            )
            if comp_ids:
                res_ids = list(
                    clean_db.scalars(
                        select(Reserva.id).where(Reserva.compra_id.in_(comp_ids))
                    ).all()
                )
                if res_ids:
                    clean_db.execute(
                        delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(res_ids))
                    )
                    clean_db.execute(delete(Reserva).where(Reserva.id.in_(res_ids)))
                clean_db.execute(delete(Compra).where(Compra.id.in_(comp_ids)))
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
            if params_creados:
                clean_db.execute(
                    delete(ParametroSistema).where(ParametroSistema.clave.in_(params_creados))
                )
            clean_db.commit()


@pytest.mark.concurrencia
def test_RE22_concurrencia_c02_mismo_usuario_dos_reservas_simultaneas(engine, app_engine):
    ident = uuid.uuid4().hex[:8]
    params_creados: list[str] = []
    ahora = datetime.now(UTC)

    with Session(engine) as setup_db:
        for clave, valor in (
            ("reserva_duracion_min", "10"),
            ("compra_max_pasajeros", "5"),
            ("reservas_activas_max_usuario", "1"),
            ("venta_cierre_antes_min", "30"),
            ("venta_anticipacion_max_dias", "7"),
        ):
            if setup_db.get(ParametroSistema, clave) is None:
                setup_db.add(
                    ParametroSistema(
                        clave=clave,
                        valor=valor,
                        tipo_dato="entero",
                        descripcion="Param conc RE22",
                    )
                )
                params_creados.append(clave)

        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2)
        bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1, cantidad_sillas=3)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        u = crear_usuario_directo(setup_db, rol="pasajero")
        viaje, sillas = crear_viaje(
            setup_db,
            ruta=ruta,
            bus=bus,
            creado_por=admin,
            salida_programada=ahora + timedelta(hours=3),
        )
        setup_db.commit()

        ids = {
            "t_ids": [t1.id, t2.id],
            "ruta_id": ruta.id,
            "bus_id": bus.id,
            "cond_id": viaje.conductor_id,
            "viaje_id": viaje.id,
            "sillas_ids": [sillas[0].id, sillas[1].id],
            "u_ids": [admin.id, u.id],
        }

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str | int]] = []
    lock = threading.Lock()

    def reservar(idx: int):
        payload = ReservaIn(
            viaje_id=ids["viaje_id"],
            pasajeros=[
                PasajeroReservaIn(
                    silla_viaje_id=ids["sillas_ids"][idx],
                    pasajero_nombre=f"Conc U {idx}",
                    pasajero_tipo_documento="CC",
                    pasajero_numero_documento=f"DOCC{ident}{idx}",
                )
            ],
        )
        barrera.wait()
        try:
            out = reserva_service.crear_reserva(
                None,
                usuario_id=ids["u_ids"][1],
                datos=payload,
                session_factory=lambda: Session(app_engine),
                ahora=ahora,
            )
            with lock:
                resultados.append(("ok", out.id))
        except ErrorNegocio as exc:
            with lock:
                resultados.append(("error", exc.codigo))

    try:
        h1 = threading.Thread(target=reservar, args=(0,))
        h2 = threading.Thread(target=reservar, args=(1,))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        oks = [r for r in resultados if r[0] == "ok"]
        errs = [r for r in resultados if r[0] == "error"]
        assert len(oks) == 1
        assert errs == [("error", "RESERVA_ACTIVA_EXISTENTE")]
    finally:
        with Session(engine) as clean_db:
            comp_ids = list(
                clean_db.scalars(
                    select(Compra.id).where(Compra.viaje_id == ids["viaje_id"])
                ).all()
            )
            if comp_ids:
                res_ids = list(
                    clean_db.scalars(
                        select(Reserva.id).where(Reserva.compra_id.in_(comp_ids))
                    ).all()
                )
                if res_ids:
                    clean_db.execute(
                        delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(res_ids))
                    )
                    clean_db.execute(delete(Reserva).where(Reserva.id.in_(res_ids)))
                clean_db.execute(delete(Compra).where(Compra.id.in_(comp_ids)))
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
            if params_creados:
                clean_db.execute(
                    delete(ParametroSistema).where(ParametroSistema.clave.in_(params_creados))
                )
            clean_db.commit()
