from tests.factories import crear_parada, crear_ruta, crear_terminal


def test_RP01_lista_solo_rutas_activas_con_terminales_activas(client, db):
    t1 = crear_terminal(db, estado="activa")
    t2 = crear_terminal(db, estado="activa")
    t_inac = crear_terminal(db, estado="inactiva")

    r_ok = crear_ruta(db, origen=t1, destino=t2, estado="activa")
    crear_ruta(db, origen=t2, destino=t1, estado="inactiva")
    crear_ruta(db, origen=t1, destino=t_inac, estado="activa")

    res = client.get("/api/v1/rutas")
    assert res.status_code == 200
    assert [i["id"] for i in res.json()["items"]] == [r_ok.id]


def test_RP02_filtros_origen_id_y_destino_id(client, db):
    t1 = crear_terminal(db, ciudad="Bogotá")
    t2 = crear_terminal(db, ciudad="Bucaramanga")
    t3 = crear_terminal(db, ciudad="Cúcuta")

    r12 = crear_ruta(db, origen=t1, destino=t2)
    crear_ruta(db, origen=t1, destino=t3)

    res = client.get(
        "/api/v1/rutas",
        params={"origen_id": t1.id, "destino_id": t2.id},
    )
    assert res.status_code == 200
    assert [i["id"] for i in res.json()["items"]] == [r12.id]


def test_RP03_origenes_devuelve_activos_sin_repetidos(client, db):
    t1 = crear_terminal(db, nombre="Terminal A", ciudad="Armenia")
    t2 = crear_terminal(db, nombre="Terminal B", ciudad="Bogotá")
    t3 = crear_terminal(db, nombre="Terminal C", ciudad="Cali")
    t_inac = crear_terminal(db, estado="inactiva")

    crear_ruta(db, origen=t1, destino=t2, estado="activa")
    crear_ruta(db, origen=t1, destino=t3, estado="activa")
    crear_ruta(db, origen=t2, destino=t_inac, estado="activa")
    crear_ruta(db, origen=t3, destino=t1, estado="inactiva")

    res = client.get("/api/v1/rutas/origenes")
    assert res.status_code == 200
    assert [i["id"] for i in res.json()] == [t1.id]


def test_RP04_destinos_validaciones_y_casos_vacios(client, db):
    t1 = crear_terminal(db, ciudad="Pamplona")
    t2 = crear_terminal(db, ciudad="Cúcuta")
    t_inac = crear_terminal(db, estado="inactiva")
    crear_ruta(db, origen=t1, destino=t2, estado="activa")
    crear_ruta(db, origen=t_inac, destino=t2, estado="activa")

    assert client.get("/api/v1/rutas/destinos").status_code == 422
    assert client.get("/api/v1/rutas/destinos", params={"origen_id": 0}).status_code == 422

    res_ok = client.get("/api/v1/rutas/destinos", params={"origen_id": t1.id})
    assert res_ok.status_code == 200
    assert [i["id"] for i in res_ok.json()] == [t2.id]

    assert client.get("/api/v1/rutas/destinos", params={"origen_id": t2.id}).json() == []
    assert client.get("/api/v1/rutas/destinos", params={"origen_id": t_inac.id}).json() == []
    assert client.get("/api/v1/rutas/destinos", params={"origen_id": 999999}).json() == []


def test_RP05_detalle_trae_paradas_en_orden_con_par20(client, db):
    t1 = crear_terminal(db, ciudad="Pamplona")
    t2 = crear_terminal(db, ciudad="Bucaramanga")
    t3 = crear_terminal(db, ciudad="Bogotá")
    ruta = crear_ruta(db, origen=t1, destino=t3, duracion_estimada_min=500)
    crear_parada(db, ruta, orden=2, tipo="descanso", nombre="Restaurante", terminal_id=None, minutos_desde_origen=300)
    crear_parada(db, ruta, orden=1, tipo="planilla", nombre="Terminal Bucaramanga", terminal_id=t2.id, minutos_desde_origen=150)

    res = client.get(f"/api/v1/rutas/{ruta.id}")
    assert res.status_code == 200
    paradas = res.json()["paradas"]
    assert [p["orden"] for p in paradas] == [1, 2]
    assert paradas[0]["minutos_desde_origen"] == 150
    assert paradas[0]["duracion_min"] == 20
    assert paradas[0]["terminal"]["id"] == t2.id
    assert paradas[1]["terminal"] is None
    assert paradas[1]["duracion_min"] == 20


def test_RP06_ruta_inactiva_da_404_en_consulta_publica(client, db):
    ruta = crear_ruta(db, estado="inactiva")
    res = client.get(f"/api/v1/rutas/{ruta.id}")
    assert res.status_code == 404
    assert res.json()["codigo"] == "RUTA_NO_ENCONTRADA"


def test_RP07_precio_como_entero_y_total_paradas_en_lista(client, db):
    ruta = crear_ruta(db, precio=90000)
    crear_parada(db, ruta, orden=1, minutos_desde_origen=60)
    crear_parada(db, ruta, orden=2, minutos_desde_origen=120)

    res_lista = client.get("/api/v1/rutas")
    assert res_lista.status_code == 200
    item = res_lista.json()["items"][0]
    assert isinstance(item["precio"], int)
    assert item["precio"] == 90000
    assert item["total_paradas"] == 2

    res_det = client.get(f"/api/v1/rutas/{ruta.id}")
    assert isinstance(res_det.json()["precio"], int)
    assert res_det.json()["precio"] == 90000


def test_RP08_rutas_son_direccionales(client, db):
    a = crear_terminal(db, ciudad="Pamplona")
    b = crear_terminal(db, ciudad="Cúcuta")
    crear_ruta(db, origen=a, destino=b, estado="activa")

    dest_a = client.get("/api/v1/rutas/destinos", params={"origen_id": a.id}).json()
    dest_b = client.get("/api/v1/rutas/destinos", params={"origen_id": b.id}).json()
    assert [d["id"] for d in dest_a] == [b.id]
    assert dest_b == []


def test_RP09_ruta_activa_con_terminal_inactiva_oculta_en_publico(client, db):
    from sqlalchemy import text

    t1 = crear_terminal(db, estado="activa")
    t2 = crear_terminal(db, estado="activa")
    ruta = crear_ruta(db, origen=t1, destino=t2, estado="activa")
    db.execute(
        text("UPDATE terminal SET estado = 'inactiva' WHERE id = :id"),
        {"id": t2.id},
    )
    db.flush()

    assert client.get("/api/v1/rutas").json()["items"] == []
    assert client.get(f"/api/v1/rutas/{ruta.id}").status_code == 404


def test_RP10_terminal_de_parada_desactivada_sigue_mostrandose_en_detalle(client, db):
    t1 = crear_terminal(db, estado="activa")
    t2 = crear_terminal(db, estado="activa")
    t_parada = crear_terminal(db, estado="activa")
    ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=200)
    crear_parada(db, ruta, orden=1, tipo="planilla", terminal_id=t_parada.id, minutos_desde_origen=80)

    t_parada.estado = "inactiva"
    db.flush()

    res = client.get(f"/api/v1/rutas/{ruta.id}")
    assert res.status_code == 200
    assert len(res.json()["paradas"]) == 1
    assert res.json()["paradas"][0]["terminal"]["id"] == t_parada.id


def test_RP11_orden_registro_origenes_responde_200_no_422(client):
    res = client.get("/api/v1/rutas/origenes")
    assert res.status_code == 200
