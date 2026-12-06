from tests.factories import crear_terminal


def test_TP01_sin_token_lista_solo_terminales_activas(client, db):
    t1 = crear_terminal(db, nombre="Terminal Norte", ciudad="Bogotá", estado="activa")
    crear_terminal(db, nombre="Terminal Inactiva", ciudad="Bogotá", estado="inactiva")

    res = client.get("/api/v1/terminales")
    assert res.status_code == 200
    datos = res.json()
    ids = [item["id"] for item in datos["items"]]
    assert t1.id in ids
    assert datos["total"] == 1
    assert all(item["estado"] == "activa" for item in datos["items"])


def test_TP02_filtros_ciudad_y_q(client, db):
    t_bog = crear_terminal(db, nombre="Terminal El Salitre", ciudad="Bogotá")
    crear_terminal(db, nombre="Terminal del Sur", ciudad="Bogotá")
    crear_terminal(db, nombre="Terminal Central", ciudad="Bucaramanga")

    res = client.get("/api/v1/terminales", params={"ciudad": "bogotá", "q": "salitre"})
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == t_bog.id


def test_TP03_paginacion_y_orden_determinista(client, db):
    t_c = crear_terminal(db, nombre="Zeta", ciudad="Cúcuta")
    t_a2 = crear_terminal(db, nombre="Beta", ciudad="Armenia")
    t_a1 = crear_terminal(db, nombre="Alfa", ciudad="Armenia")

    p1 = client.get("/api/v1/terminales", params={"pagina": 1, "tamano": 2})
    p2 = client.get("/api/v1/terminales", params={"pagina": 2, "tamano": 2})
    assert p1.status_code == 200
    assert p2.status_code == 200
    assert [i["id"] for i in p1.json()["items"]] == [t_a1.id, t_a2.id]
    assert [i["id"] for i in p2.json()["items"]] == [t_c.id]
    assert p1.json()["total"] == 3


def test_TP04_detalle_activa_200_e_inactiva_404(client, db):
    activa = crear_terminal(db, estado="activa")
    inactiva = crear_terminal(db, estado="inactiva")

    assert client.get(f"/api/v1/terminales/{activa.id}").status_code == 200
    res_inac = client.get(f"/api/v1/terminales/{inactiva.id}")
    assert res_inac.status_code == 404
    assert res_inac.json()["codigo"] == "TERMINAL_NO_ENCONTRADA"


def test_TP05_filtro_estado_inactiva_no_revela_inactivas(client, db):
    crear_terminal(db, nombre="Inactiva Oculta", estado="inactiva")
    activa = crear_terminal(db, nombre="Activa Visible", estado="activa")

    res = client.get("/api/v1/terminales", params={"estado": "inactiva"})
    assert res.status_code == 200
    items = res.json()["items"]
    assert [item["id"] for item in items] == [activa.id]


def test_TP06_tamano_mayor_que_100_da_422(client):
    res = client.get("/api/v1/terminales", params={"tamano": 101})
    assert res.status_code == 422


def test_TP07_cache_control_publico(client, db):
    t = crear_terminal(db, estado="activa")
    res_lista = client.get("/api/v1/terminales")
    res_det = client.get(f"/api/v1/terminales/{t.id}")
    assert res_lista.headers.get("cache-control") == "public, max-age=60"
    assert res_det.headers.get("cache-control") == "public, max-age=60"
