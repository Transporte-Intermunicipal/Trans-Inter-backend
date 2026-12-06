from datetime import UTC, date, datetime, timedelta

from app.models import Pago, ParametroSistema
from app.utils.fechas import fecha_bogota, fijar_reloj
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_parada,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def test_CV01_endpoints_publicos_200_sin_token(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    viaje, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=3))

    fijar_reloj(lambda: ahora)
    try:
        r_busq = client.get(
            "/api/v1/viajes",
            params={
                "origen_id": t1.id,
                "destino_id": t2.id,
                "fecha": "2026-12-05",
            },
        )
        assert r_busq.status_code == 200
        assert r_busq.json()["total"] == 1

        r_det = client.get(f"/api/v1/viajes/{viaje.id}")
        assert r_det.status_code == 200

        r_map = client.get(f"/api/v1/viajes/{viaje.id}/sillas")
        assert r_map.status_code == 200
    finally:
        fijar_reloj(None)


def test_CV02_buscar_viajes_exige_parametros_y_fecha_valida(client):
    assert client.get("/api/v1/viajes").status_code == 422
    assert client.get("/api/v1/viajes", params={"origen_id": 1, "destino_id": 2}).status_code == 422
    assert (
        client.get(
            "/api/v1/viajes",
            params={"origen_id": 1, "destino_id": 2, "fecha": "05-12-2026"},
        ).status_code
        == 422
    )


def test_CV03_origen_igual_destino_422_ruta_terminal_igual(client):
    resp = client.get(
        "/api/v1/viajes",
        params={"origen_id": 5, "destino_id": 5, "fecha": "2026-12-05"},
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "RUTA_TERMINAL_IGUAL"


def test_CV04_filtro_fecha_calendario_colombia_utc(client, db):
    # 2026-12-06T03:00:00Z corresponde a 2026-12-05 22:00 en America/Bogota
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    viaje, _ = crear_viaje(
        db,
        ruta=ruta,
        salida_programada=datetime(2026, 12, 6, 3, 0, tzinfo=UTC),
    )

    fijar_reloj(lambda: ahora)
    try:
        r_5 = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-05"},
        )
        assert r_5.status_code == 200
        assert [item["id"] for item in r_5.json()["items"]] == [viaje.id]

        r_6 = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-06"},
        )
        assert r_6.status_code == 200
        assert r_6.json()["items"] == []
    finally:
        fijar_reloj(None)


def test_CV05_excluye_en_curso_finalizado_y_cancelado(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    admin = crear_usuario_directo(db, rol="administrador")

    v_ok, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=2))
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=ahora + timedelta(hours=3),
        estado="en_curso",
        salida_real=ahora,
    )
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=ahora + timedelta(hours=4),
        estado="finalizado",
        salida_real=ahora,
        llegada_real=ahora + timedelta(hours=1),
    )
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=ahora + timedelta(hours=5),
        estado="cancelado",
        motivo_cancelacion="Cancelado",
        cancelado_por_id=admin.id,
        cancelado_en=ahora,
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-05"},
        )
        assert resp.status_code == 200
        assert [i["id"] for i in resp.json()["items"]] == [v_ok.id]
    finally:
        fijar_reloj(None)


def test_CV06_excluye_fuera_de_ventana_par03_y_par04(client, db):
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)

    crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(minutes=30))
    v_ok, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(minutes=31))
    crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(days=7, minutes=1))

    fijar_reloj(lambda: ahora)
    try:
        r_hoy = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-05"},
        )
        assert [i["id"] for i in r_hoy.json()["items"]] == [v_ok.id]

        r_fut = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-12"},
        )
        assert r_fut.json()["items"] == []
    finally:
        fijar_reloj(None)


def test_CV07_excluye_ruta_o_terminal_inactiva(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db, estado="activa")
    t2 = crear_terminal(db, estado="activa")
    t_inact = crear_terminal(db, estado="inactiva")
    ruta_inact = crear_ruta(db, origen=t1, destino=t2, estado="inactiva")
    ruta_term_inact = crear_ruta(db, origen=t1, destino=t_inact, estado="activa")

    crear_viaje(db, ruta=ruta_inact, salida_programada=ahora + timedelta(hours=3))
    crear_viaje(db, ruta=ruta_term_inact, salida_programada=ahora + timedelta(hours=3))

    fijar_reloj(lambda: ahora)
    try:
        assert (
            client.get(
                "/api/v1/viajes",
                params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-05"},
            ).json()["items"]
            == []
        )
        assert (
            client.get(
                "/api/v1/viajes",
                params={"origen_id": t1.id, "destino_id": t_inact.id, "fecha": "2026-12-05"},
            ).json()["items"]
            == []
        )
    finally:
        fijar_reloj(None)


def test_CV08_viaje_agotado_aparece_con_sillas_libres_0_y_agotado_true(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=2)
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        salida_programada=ahora + timedelta(hours=3),
    )
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-05"},
        )
        assert resp.status_code == 200
        item = resp.json()["items"][0]
        assert item["sillas_libres"] == 0
        assert item["agotado"] is True
    finally:
        fijar_reloj(None)


def test_CV09_orden_salida_asc_id_asc_y_paginacion(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)

    v2, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=5))
    v1a, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=2))
    v1b, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(hours=2))

    fijar_reloj(lambda: ahora)
    try:
        p1 = client.get(
            "/api/v1/viajes",
            params={
                "origen_id": t1.id,
                "destino_id": t2.id,
                "fecha": "2026-12-05",
                "pagina": 1,
                "tamano": 2,
            },
        ).json()
        assert p1["total"] == 3
        assert [i["id"] for i in p1["items"]] == [v1a.id, v1b.id]

        p2 = client.get(
            "/api/v1/viajes",
            params={
                "origen_id": t1.id,
                "destino_id": t2.id,
                "fecha": "2026-12-05",
                "pagina": 2,
                "tamano": 2,
            },
        ).json()
        assert [i["id"] for i in p2["items"]] == [v2.id]
    finally:
        fijar_reloj(None)


def test_CV10_sin_resultados_responde_200_vacio(client):
    resp = client.get(
        "/api/v1/viajes",
        params={"origen_id": 999991, "destino_id": 999992, "fecha": date(2026, 12, 5).isoformat()},
    )
    assert resp.status_code == 200
    assert resp.json() == {"items": [], "total": 0, "pagina": 1, "tamano": 20}


def test_CV11_reserva_vencida_sin_pago_vigente_cuenta_como_libre(client, db):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=4)
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        salida_programada=ahora + timedelta(hours=3),
    )
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[1],
        fecha_expiracion=ahora + timedelta(minutes=10),
    )
    crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[2],
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )

    fecha_col = fecha_bogota(viaje.salida_programada)
    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": fecha_col.isoformat()},
        )
        assert resp.status_code == 200
        # 1 ocupada + 1 reservada vigente; la vencida sin pago y la disponible suman 2 libres
        assert resp.json()["items"][0]["sillas_libres"] == 2
    finally:
        fijar_reloj(None)


def test_CV12_reserva_vencida_con_pago_pendiente_vigente_sigue_ocupada(client, db):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=3)
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        salida_programada=ahora + timedelta(hours=3),
    )
    compra, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )
    db.add(
        Pago(
            compra_id=compra.id,
            referencia_externa="REF-GRACIA-1",
            metodo="pse",
            valor=compra.total,
            estado="pendiente",
            numero_intento=1,
            fecha_expiracion=ahora + timedelta(minutes=5),
        )
    )
    db.flush()

    fecha_col = fecha_bogota(viaje.salida_programada)
    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": fecha_col.isoformat()},
        )
        assert resp.status_code == 200
        assert resp.json()["items"][0]["sillas_libres"] == 2
    finally:
        fijar_reloj(None)


def test_CV13_detalle_viaje_incluye_paradas_ordenadas_y_par20(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=180)
    crear_parada(db, ruta=ruta, orden=2, nombre="Parada Dos", minutos_desde_origen=100)
    crear_parada(db, ruta=ruta, orden=1, nombre="Parada Uno", minutos_desde_origen=55)

    salida = ahora + timedelta(hours=3)
    viaje, _ = crear_viaje(db, ruta=ruta, salida_programada=salida)

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(f"/api/v1/viajes/{viaje.id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["duracion_parada_min"] == 20
        assert [p["orden"] for p in body["paradas"]] == [1, 2]
        assert body["paradas"][0]["es_estimada"] is True
        assert datetime.fromisoformat(body["paradas"][0]["hora_estimada_paso"]) == salida + timedelta(
            minutes=55
        )
    finally:
        fijar_reloj(None)


def test_CV14_detalle_viaje_venta_cerrada_200_venta_abierta_false(client, db):
    ahora = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    viaje, _ = crear_viaje(db, salida_programada=ahora + timedelta(minutes=10))

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(f"/api/v1/viajes/{viaje.id}")
        assert resp.status_code == 200
        assert resp.json()["venta_abierta"] is False
    finally:
        fijar_reloj(None)


def test_CV15_detalle_viaje_inexistente_o_no_programado_404(client, db):
    ahora = datetime.now(UTC)
    admin = crear_usuario_directo(db, rol="administrador")
    v_curso, _ = crear_viaje(db, estado="en_curso", salida_real=ahora)
    v_fin, _ = crear_viaje(
        db,
        estado="finalizado",
        salida_real=ahora - timedelta(hours=2),
        llegada_real=ahora,
    )
    v_canc, _ = crear_viaje(
        db,
        estado="cancelado",
        motivo_cancelacion="Cerrado",
        cancelado_por_id=admin.id,
        cancelado_en=ahora,
    )

    for vid in (99999999, v_curso.id, v_fin.id, v_canc.id):
        resp = client.get(f"/api/v1/viajes/{vid}")
        assert resp.status_code == 404
        assert resp.json()["codigo"] == "VIAJE_NO_ENCONTRADO"


def test_CV16_mapa_sillas_orden_numerico_y_cache_control_no_store(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=12)
    viaje, _ = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        salida_programada=ahora + timedelta(hours=3),
    )

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(f"/api/v1/viajes/{viaje.id}/sillas")
        assert resp.status_code == 200
        assert resp.headers.get("Cache-Control") == "no-store"
        numeros = [s["numero"] for s in resp.json()["sillas"]]
        assert numeros == [str(i) for i in range(1, 13)]
    finally:
        fijar_reloj(None)


def test_CV17_mapa_sillas_sin_datos_pasajero_en_reservada_y_ocupada(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(hours=3))
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[1])

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(f"/api/v1/viajes/{viaje.id}/sillas")
        assert resp.status_code == 200
        body = resp.json()
        for s in body["sillas"]:
            assert set(s.keys()) == {"id", "numero", "tipo", "estado"}
        texto_raw = resp.text
        assert "Pasajero Pagado" not in texto_raw
        assert "Pasajero Reserva" not in texto_raw
    finally:
        fijar_reloj(None)


def test_CV18_mapa_sillas_reserva_expirada_disponible_y_gracia_par02_reservada(
    client,
    db,
):
    ahora_creacion = datetime.now(UTC)
    ahora = ahora_creacion + timedelta(minutes=5)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=3)
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        salida_programada=ahora + timedelta(hours=3),
    )

    crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[0],
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )
    compra_gracia, _, _ = crear_reserva_activa(
        db,
        viaje=viaje,
        silla_viaje=sillas[1],
        fecha_expiracion=ahora_creacion + timedelta(minutes=2),
    )
    db.add(
        Pago(
            compra_id=compra_gracia.id,
            referencia_externa="REF-GRACIA-2",
            metodo="tarjeta",
            valor=compra_gracia.total,
            estado="pendiente",
            numero_intento=1,
            fecha_expiracion=ahora + timedelta(minutes=4),
        )
    )
    db.flush()

    fijar_reloj(lambda: ahora)
    try:
        resp = client.get(f"/api/v1/viajes/{viaje.id}/sillas")
        assert resp.status_code == 200
        por_id = {s["id"]: s["estado"] for s in resp.json()["sillas"]}
        assert por_id[sillas[0].id] == "disponible"
        assert por_id[sillas[1].id] == "reservada"
        assert por_id[sillas[2].id] == "disponible"
        assert resp.json()["sillas_libres"] == 2
    finally:
        fijar_reloj(None)


def test_CV19_mapa_sillas_inexistente_o_no_programado_404(client, db):
    ahora = datetime.now(UTC)
    v_curso, _ = crear_viaje(db, estado="en_curso", salida_real=ahora)
    for vid in (99999999, v_curso.id):
        resp = client.get(f"/api/v1/viajes/{vid}/sillas")
        assert resp.status_code == 404
        assert resp.json()["codigo"] == "VIAJE_NO_ENCONTRADO"


def test_CV20_cambio_par03_o_par04_afecta_inmediatamente(client, db):
    ahora = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    ruta = crear_ruta(db, origen=t1, destino=t2)
    viaje, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(minutes=40))

    fijar_reloj(lambda: ahora)
    try:
        r1 = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-05"},
        )
        assert [i["id"] for i in r1.json()["items"]] == [viaje.id]

        db.get(ParametroSistema, "venta_cierre_antes_min").valor = "45"
        db.flush()

        r2 = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-05"},
        )
        assert r2.json()["items"] == []

        # Prueba PAR-04 también dinámicamente
        db.get(ParametroSistema, "venta_cierre_antes_min").valor = "30"
        db.get(ParametroSistema, "venta_anticipacion_max_dias").valor = "1"
        db.flush()

        v_lejano, _ = crear_viaje(db, ruta=ruta, salida_programada=ahora + timedelta(days=3))
        r3 = client.get(
            "/api/v1/viajes",
            params={"origen_id": t1.id, "destino_id": t2.id, "fecha": "2026-12-08"},
        )
        assert all(i["id"] != v_lejano.id for i in r3.json()["items"])
    finally:
        fijar_reloj(None)
