import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import ProgrammingError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import ParadaRuta, ParametroSistema, Ruta, Terminal
from app.schemas.catalogo import ParadaIn, ParadasIn
from app.services.ruta_service import reemplazar_paradas
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import crear_parada, crear_ruta, crear_terminal, crear_viaje


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_PA01_put_paradas_validas_asigna_orden_por_posicion(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t_orig = crear_terminal(db)
    t_dest = crear_terminal(db)
    t_mid = crear_terminal(db)
    ruta = crear_ruta(db, origen=t_orig, destino=t_dest, duracion_estimada_min=300)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {
                    "tipo": "planilla",
                    "nombre": "Terminal Intermedia",
                    "terminal_id": t_mid.id,
                    "minutos_desde_origen": 100,
                },
                {
                    "tipo": "descanso",
                    "nombre": "Restaurante El Camino",
                    "terminal_id": None,
                    "minutos_desde_origen": 180,
                },
            ]
        },
    )
    assert res.status_code == 200
    paradas = res.json()["paradas"]
    assert [p["orden"] for p in paradas] == [1, 2]
    assert paradas[0]["terminal"]["id"] == t_mid.id


def test_PA02_segundo_put_reemplaza_lista_completa(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)

    client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "Primera A", "minutos_desde_origen": 50},
                {"tipo": "descanso", "nombre": "Segunda A", "minutos_desde_origen": 120},
            ]
        },
    )

    res2 = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "Unica Nueva", "minutos_desde_origen": 90},
            ]
        },
    )
    assert res2.status_code == 200
    paradas = res2.json()["paradas"]
    assert len(paradas) == 1
    assert paradas[0]["nombre"] == "Unica Nueva"
    assert paradas[0]["orden"] == 1


def test_PA03_put_lista_vacia_elimina_paradas(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)
    crear_parada(db, ruta, orden=1, minutos_desde_origen=60)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={"paradas": []},
    )
    assert res.status_code == 200
    assert res.json()["paradas"] == []


def test_PA04_minutos_que_no_crecen_422_con_detalles(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "P1", "minutos_desde_origen": 120},
                {"tipo": "descanso", "nombre": "P2", "minutos_desde_origen": 100},
            ]
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "PARADAS_INVALIDAS"
    assert res.json()["detalles"][0]["posicion"] == 2


def test_PA05_separacion_menor_o_igual_par20_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "P1", "minutos_desde_origen": 60},
                {"tipo": "descanso", "nombre": "P2", "minutos_desde_origen": 80},
            ]
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "PARADAS_INVALIDAS"


def test_PA06_ultima_parada_mas_par20_excede_duracion_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=200)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "P1", "minutos_desde_origen": 180},
            ]
        },
    )
    assert res.status_code == 422
    assert res.json()["detalles"][0]["motivo"] == "EXCEDE_DURACION"


def test_PA07_tipo_invalido_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=200)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "otro", "nombre": "P1", "minutos_desde_origen": 50},
            ]
        },
    )
    assert res.status_code == 422
    assert res.json()["detalles"][0]["motivo"] == "TIPO_INVALIDO"


def test_PA08_terminal_parada_validaciones(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t_orig = crear_terminal(db, estado="activa")
    t_dest = crear_terminal(db, estado="activa")
    t_act = crear_terminal(db, estado="activa")
    t_inac = crear_terminal(db, estado="inactiva")
    ruta = crear_ruta(db, origen=t_orig, destino=t_dest, duracion_estimada_min=200)

    ok = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "planilla", "nombre": "Mid", "terminal_id": t_act.id, "minutos_desde_origen": 60},
            ]
        },
    )
    assert ok.status_code == 200

    for bad_tid in (t_orig.id, t_dest.id, t_inac.id):
        res = client.put(
            f"/api/v1/admin/rutas/{ruta.id}/paradas",
            headers=headers,
            json={
                "paradas": [
                    {"tipo": "planilla", "nombre": "Mala", "terminal_id": bad_tid, "minutos_desde_origen": 60},
                ]
            },
        )
        assert res.status_code == 422


def test_PA09_parada_sin_terminal_200(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=200)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "Restaurante La Loma", "minutos_desde_origen": 80},
            ]
        },
    )
    assert res.status_code == 200
    assert res.json()["paradas"][0]["terminal"] is None


def test_PA10_mas_de_50_paradas_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=5000)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": f"Parada {i}", "minutos_desde_origen": i * 30}
                for i in range(1, 52)
            ]
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "PARADAS_INVALIDAS"


def test_PA11_si_una_parada_es_invalida_lista_anterior_queda_intacta(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)
    crear_parada(db, ruta, orden=1, nombre="Parada Intacta", minutos_desde_origen=70)

    bad = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "Nueva", "minutos_desde_origen": 50},
                {"tipo": "descanso", "nombre": "Invalida", "minutos_desde_origen": 60},
            ]
        },
    )
    assert bad.status_code == 422

    det = client.get(f"/api/v1/admin/rutas/{ruta.id}", headers=headers).json()
    assert [p["nombre"] for p in det["paradas"]] == ["Parada Intacta"]


def test_PA12_put_sobre_ruta_inactiva_permitido(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, estado="inactiva", duracion_estimada_min=200)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={"paradas": [{"tipo": "descanso", "nombre": "Parada", "minutos_desde_origen": 60}]},
    )
    assert res.status_code == 200


def test_PA13_cambio_parametro_par20_se_refleja_inmediato(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=200)

    param = db.get(ParametroSistema, "parada_duracion_min")
    param.valor = "30"
    db.flush()

    bad = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "P1", "minutos_desde_origen": 50},
                {"tipo": "descanso", "nombre": "P2", "minutos_desde_origen": 75},
            ]
        },
    )
    assert bad.status_code == 422


def test_PA14_permisos_put_paradas(client, db, crear_usuario):
    ruta = crear_ruta(db)
    payload = {"paradas": []}
    assert client.put(f"/api/v1/admin/rutas/{ruta.id}/paradas", json=payload).status_code == 401
    assert (
        client.put(
            f"/api/v1/admin/rutas/{ruta.id}/paradas",
            headers=_headers_rol(crear_usuario, "pasajero"),
            json=payload,
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/v1/admin/rutas/{ruta.id}/paradas",
            headers=_headers_rol(crear_usuario, "operador"),
            json=payload,
        ).status_code
        == 403
    )


def test_PA15_detalle_publico_refleja_lista_nueva(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)

    client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "Parada Publica", "minutos_desde_origen": 90},
            ]
        },
    )
    det = client.get(f"/api/v1/rutas/{ruta.id}")
    assert det.status_code == 200
    assert [p["nombre"] for p in det.json()["paradas"]] == ["Parada Publica"]


def test_PA16_repetir_mismo_put_es_idempotente(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)
    payload = {"paradas": [{"tipo": "descanso", "nombre": "Igual", "minutos_desde_origen": 80}]}

    r1 = client.put(f"/api/v1/admin/rutas/{ruta.id}/paradas", headers=headers, json=payload)
    r2 = client.put(f"/api/v1/admin/rutas/{ruta.id}/paradas", headers=headers, json=payload)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["paradas"] == r2.json()["paradas"]


def test_PA17_modificar_paradas_no_altera_viaje_programado(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=300)
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=3))
    llegada_original = viaje.llegada_estimada
    sillas_ids_orig = [s.id for s in sillas]

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={"paradas": [{"tipo": "descanso", "nombre": "Nueva", "minutos_desde_origen": 100}]},
    )
    assert res.status_code == 200
    db.refresh(viaje)
    assert viaje.llegada_estimada == llegada_original
    assert [s.id for s in sillas] == sillas_ids_orig


def test_PA18_rol_app_puede_borrar_parada_ruta(db):
    if TEST_DATABASE_URL_APP is None:
        pytest.skip("TEST_DATABASE_URL_APP no está definida")

    ruta = crear_ruta(db)
    parada = crear_parada(db, ruta)
    res = db.execute(
        text("DELETE FROM parada_ruta WHERE id = :id"),
        {"id": parada.id},
    )
    assert res.rowcount == 1


def test_PA19_rol_app_no_puede_borrar_terminal_ni_ruta(db):
    if TEST_DATABASE_URL_APP is None:
        pytest.skip("TEST_DATABASE_URL_APP no está definida")

    ruta = crear_ruta(db)
    for tabla, reg_id in (("ruta", ruta.id), ("terminal", ruta.terminal_origen_id)):
        with pytest.raises(ProgrammingError) as exc, db.begin_nested():
            db.execute(text(f"DELETE FROM {tabla} WHERE id = :id"), {"id": reg_id})
        assert "permission denied" in str(exc.value).lower()


@pytest.mark.concurrencia
def test_PA20_dos_put_simultaneos_no_mezclan_paradas(engine, app_engine):
    ident = uuid.uuid4().hex[:8]
    creo_param = False

    with Session(engine) as setup_db:
        if setup_db.get(ParametroSistema, "parada_duracion_min") is None:
            setup_db.add(
                ParametroSistema(
                    clave="parada_duracion_min",
                    valor="20",
                    tipo_dato="entero",
                    descripcion="Param concurrencia",
                )
            )
            creo_param = True

        t1 = Terminal(
            nombre=f"PConc O {ident}",
            ciudad=f"CA {ident}",
            departamento="Depto",
            direccion="Dir 1",
            estado="activa",
        )
        t2 = Terminal(
            nombre=f"PConc D {ident}",
            ciudad=f"CB {ident}",
            departamento="Depto",
            direccion="Dir 2",
            estado="activa",
        )
        setup_db.add_all([t1, t2])
        setup_db.flush()
        ruta = Ruta(
            terminal_origen_id=t1.id,
            terminal_destino_id=t2.id,
            distancia_km=200,
            duracion_estimada_min=300,
            precio=60000,
            estado="activa",
        )
        setup_db.add(ruta)
        setup_db.commit()
        t1_id, t2_id, ruta_id = t1.id, t2.id, ruta.id

    lista_a = ParadasIn(
        paradas=[
            ParadaIn(tipo="descanso", nombre="Lista A 1", minutos_desde_origen=60),
            ParadaIn(tipo="descanso", nombre="Lista A 2", minutos_desde_origen=150),
        ]
    )
    lista_b = ParadasIn(
        paradas=[
            ParadaIn(tipo="descanso", nombre="Lista B 1", minutos_desde_origen=45),
            ParadaIn(tipo="descanso", nombre="Lista B 2", minutos_desde_origen=120),
            ParadaIn(tipo="descanso", nombre="Lista B 3", minutos_desde_origen=200),
        ]
    )

    barrera = threading.Barrier(2)
    errores: list[Exception] = []

    def ejecutar_put(payload: ParadasIn):
        with Session(app_engine) as s:
            barrera.wait()
            try:
                reemplazar_paradas(s, ruta_id, payload)
            except (ErrorNegocio, SQLAlchemyError) as exc:  # pragma: no cover
                errores.append(exc)

    try:
        h1 = threading.Thread(target=ejecutar_put, args=(lista_a,))
        h2 = threading.Thread(target=ejecutar_put, args=(lista_b,))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert errores == []
        with Session(engine) as check_db:
            finales = list(
                check_db.scalars(
                    select(ParadaRuta)
                    .where(ParadaRuta.ruta_id == ruta_id)
                    .order_by(ParadaRuta.orden.asc())
                ).all()
            )
            nombres = [p.nombre for p in finales]
            assert nombres in (
                ["Lista A 1", "Lista A 2"],
                ["Lista B 1", "Lista B 2", "Lista B 3"],
            )
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(ParadaRuta).where(ParadaRuta.ruta_id == ruta_id))
            clean_db.execute(delete(Ruta).where(Ruta.id == ruta_id))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([t1_id, t2_id])))
            if creo_param:
                clean_db.execute(
                    delete(ParametroSistema).where(
                        ParametroSistema.clave == "parada_duracion_min"
                    )
                )
            clean_db.commit()


def test_PA21_misma_terminal_en_dos_paradas_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t_orig = crear_terminal(db)
    t_dest = crear_terminal(db)
    t_mid = crear_terminal(db)
    ruta = crear_ruta(db, origen=t_orig, destino=t_dest, duracion_estimada_min=300)

    res = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "planilla", "nombre": "P1", "terminal_id": t_mid.id, "minutos_desde_origen": 50},
                {"tipo": "planilla", "nombre": "P2", "terminal_id": t_mid.id, "minutos_desde_origen": 100},
            ]
        },
    )
    assert res.status_code == 422
    assert any(d["motivo"] == "TERMINAL_REPETIDA" for d in res.json()["detalles"])


def test_PA22_nombre_parada_normalizado_y_vacio_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=200)

    ok = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "  Restaurante   El  Sol  ", "minutos_desde_origen": 60},
            ]
        },
    )
    assert ok.status_code == 200
    assert ok.json()["paradas"][0]["nombre"] == "Restaurante El Sol"

    bad = client.put(
        f"/api/v1/admin/rutas/{ruta.id}/paradas",
        headers=headers,
        json={
            "paradas": [
                {"tipo": "descanso", "nombre": "    ", "minutos_desde_origen": 60},
            ]
        },
    )
    assert bad.status_code == 422


def test_PA23_minutos_fuera_de_rango_o_no_entero_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=200)

    for malo in (2_147_483_648, "60", 60.5, True):
        res = client.put(
            f"/api/v1/admin/rutas/{ruta.id}/paradas",
            headers=headers,
            json={
                "paradas": [
                    {"tipo": "descanso", "nombre": "Parada", "minutos_desde_origen": malo},
                ]
            },
        )
        assert res.status_code == 422
