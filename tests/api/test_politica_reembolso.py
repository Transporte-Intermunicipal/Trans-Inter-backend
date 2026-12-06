import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.models import PoliticaReembolso
from app.schemas.admin import PoliticaReembolsoIn, RangoPoliticaIn
from app.services import politica_reembolso_service
from app.services.politica_reembolso_service import calcular_porcentaje_reembolso
from app.utils.fechas import ahora_utc


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_PO01_get_politica_publica_sin_token_y_cache_control(client, politica_semilla):
    resp = client.get("/api/v1/politica-reembolso")
    assert resp.status_code == 200
    assert resp.headers.get("Cache-Control") == "public, max-age=60"
    body = resp.json()
    assert "vigente_desde" in body
    minutos = [r["minutos_minimos"] for r in body["rangos"]]
    assert minutos == [1440, 120, 0]
    assert [r["porcentaje"] for r in body["rangos"]] == [90.0, 50.0, 0.0]


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/admin/politica-reembolso"),
        ("GET", "/api/v1/admin/politica-reembolso/historial"),
        ("PUT", "/api/v1/admin/politica-reembolso"),
    ],
)
def test_PO02_permisos_endpoints_admin_politica(
    client,
    politica_semilla,
    crear_usuario,
    metodo,
    ruta,
):
    assert client.request(metodo, ruta).status_code == 401
    assert (
        client.request(
            metodo,
            ruta,
            headers=_headers_rol(crear_usuario, "pasajero"),
        ).status_code
        == 403
    )
    assert (
        client.request(
            metodo,
            ruta,
            headers=_headers_rol(crear_usuario, "operador"),
        ).status_code
        == 403
    )

    if metodo == "GET":
        resp_admin = client.get(ruta, headers=_headers_rol(crear_usuario, "administrador"))
        assert resp_admin.status_code == 200


def test_PO03_put_cierra_vigente_y_abre_nueva_atomico(
    client,
    db,
    politica_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    ids_antes = [fila.id for fila in politica_semilla]

    resp = client.put(
        "/api/v1/admin/politica-reembolso",
        json={
            "rangos": [
                {"minutos_minimos": 720, "porcentaje": 80},
                {"minutos_minimos": 60, "porcentaje": 40},
                {"minutos_minimos": 0, "porcentaje": 10},
            ]
        },
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [(r["minutos_minimos"], r["porcentaje"]) for r in body["rangos"]] == [
        (720, 80.0),
        (60, 40.0),
        (0, 10.0),
    ]

    anteriores = list(
        db.scalars(
            select(PoliticaReembolso).where(PoliticaReembolso.id.in_(ids_antes))
        ).all()
    )
    assert all(fila.vigente_hasta is not None for fila in anteriores)
    marcas_cierre = {fila.vigente_hasta for fila in anteriores}
    assert len(marcas_cierre) == 1

    nuevas = list(
        db.scalars(
            select(PoliticaReembolso).where(PoliticaReembolso.vigente_hasta.is_(None))
        ).all()
    )
    assert len(nuevas) == 3
    assert all(fila.vigente_desde == next(iter(marcas_cierre)) for fila in nuevas)


def test_PO04_dos_put_consecutivos_rapidos_sin_colision(
    client,
    politica_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")

    r1 = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": [{"minutos_minimos": 60, "porcentaje": 50}, {"minutos_minimos": 0, "porcentaje": 0}]},
        headers=headers,
    )
    assert r1.status_code == 200

    r2 = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": [{"minutos_minimos": 30, "porcentaje": 25}, {"minutos_minimos": 0, "porcentaje": 0}]},
        headers=headers,
    )
    assert r2.status_code == 200

    hist = client.get("/api/v1/admin/politica-reembolso/historial", headers=headers)
    assert hist.status_code == 200
    assert hist.json()["total"] >= 5


def test_PO05_put_sin_rango_cero_422(client, politica_semilla, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": [{"minutos_minimos": 120, "porcentaje": 50}]},
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "POLITICA_SIN_RANGO_CERO"


def test_PO06_put_rangos_duplicados_422(client, politica_semilla, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.put(
        "/api/v1/admin/politica-reembolso",
        json={
            "rangos": [
                {"minutos_minimos": 120, "porcentaje": 50},
                {"minutos_minimos": 120, "porcentaje": 60},
                {"minutos_minimos": 0, "porcentaje": 0},
            ]
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "POLITICA_RANGOS_DUPLICADOS"


@pytest.mark.parametrize(
    "rangos",
    [
        [{"minutos_minimos": -10, "porcentaje": 0}, {"minutos_minimos": 0, "porcentaje": 0}],
        [{"minutos_minimos": 0, "porcentaje": -1}],
        [{"minutos_minimos": 0, "porcentaje": 101}],
    ],
)
def test_PO07_put_minutos_negativos_o_porcentaje_fuera_rango_422(
    client,
    politica_semilla,
    crear_usuario,
    rangos,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": rangos},
        headers=headers,
    )
    assert resp.status_code == 422


def test_PO08_put_no_monotona_422(client, politica_semilla, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.put(
        "/api/v1/admin/politica-reembolso",
        json={
            "rangos": [
                {"minutos_minimos": 1440, "porcentaje": 30},
                {"minutos_minimos": 120, "porcentaje": 60},
                {"minutos_minimos": 0, "porcentaje": 0},
            ]
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "POLITICA_NO_MONOTONA"


def test_PO09_put_lista_vacia_o_mas_de_20_422(
    client,
    politica_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")

    vacia = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": []},
        headers=headers,
    )
    assert vacia.status_code == 422

    con_21 = [{"minutos_minimos": i * 10, "porcentaje": min(i * 4, 100)} for i in range(21)]
    mas_de_20 = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": con_21},
        headers=headers,
    )
    assert mas_de_20.status_code == 422


def test_PO10_historial_paginado_y_ordenado(client, politica_semilla, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")

    assert (
        client.put(
            "/api/v1/admin/politica-reembolso",
            json={"rangos": [{"minutos_minimos": 60, "porcentaje": 40}, {"minutos_minimos": 0, "porcentaje": 0}]},
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/admin/politica-reembolso",
            json={"rangos": [{"minutos_minimos": 30, "porcentaje": 20}, {"minutos_minimos": 0, "porcentaje": 0}]},
            headers=headers,
        ).status_code
        == 200
    )

    resp = client.get(
        "/api/v1/admin/politica-reembolso/historial",
        params={"pagina": 1, "tamano": 3},
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 5
    assert body["pagina"] == 1
    assert body["tamano"] == 3
    claves_orden = [(item["vigente_desde"], item["minutos_minimos"]) for item in body["items"]]
    assert claves_orden == sorted(claves_orden, reverse=True)


def test_PO11_calcular_porcentaje_reembolso_semilla(db, politica_semilla):
    assert calcular_porcentaje_reembolso(db, 1440) == Decimal(90)
    assert calcular_porcentaje_reembolso(db, 1439) == Decimal(50)
    assert calcular_porcentaje_reembolso(db, 120) == Decimal(50)
    assert calcular_porcentaje_reembolso(db, 119) == Decimal(0)
    assert calcular_porcentaje_reembolso(db, 0) == Decimal(0)
    assert calcular_porcentaje_reembolso(db, -10) == Decimal(0)


def test_PO12_calcular_porcentaje_refleja_put_inmediatamente(
    client,
    db,
    politica_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.put(
        "/api/v1/admin/politica-reembolso",
        json={
            "rangos": [
                {"minutos_minimos": 300, "porcentaje": 75},
                {"minutos_minimos": 0, "porcentaje": 15},
            ]
        },
        headers=headers,
    )
    assert resp.status_code == 200
    assert calcular_porcentaje_reembolso(db, 300) == Decimal(75)
    assert calcular_porcentaje_reembolso(db, 120) == Decimal(15)


def test_PO13_cerrar_sin_rango_cero_falla_ti020(db, politica_semilla):
    ahora = ahora_utc() + timedelta(microseconds=1)
    db.execute(
        update(PoliticaReembolso)
        .where(PoliticaReembolso.vigente_hasta.is_(None))
        .values(vigente_hasta=ahora)
    )
    db.add(
        PoliticaReembolso(
            minutos_minimos=120,
            porcentaje=Decimal(50),
            vigente_desde=ahora,
            vigente_hasta=None,
        )
    )
    db.flush()

    with pytest.raises(DBAPIError) as exc_info:
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

    assert getattr(exc_info.value.orig, "sqlstate", None) == "TI020"
    db.rollback()


def test_PO14_delete_politica_con_app_role_permission_denied(db, politica_semilla):
    fila = politica_semilla[0]
    with pytest.raises(ProgrammingError) as exc_info:
        db.execute(
            text("DELETE FROM politica_reembolso WHERE id = :id"),
            {"id": fila.id},
        )
        db.flush()
    assert "permission denied" in str(exc_info.value).lower()


def test_PO15_put_rechazado_deja_politica_vigente_intacta(
    client,
    politica_semilla,
    crear_usuario,
):
    headers = _headers_rol(crear_usuario, "administrador")
    antes = client.get("/api/v1/politica-reembolso").json()

    fallido = client.put(
        "/api/v1/admin/politica-reembolso",
        json={"rangos": [{"minutos_minimos": 60, "porcentaje": 40}]},
        headers=headers,
    )
    assert fallido.status_code == 422

    despues = client.get("/api/v1/politica-reembolso").json()
    assert despues == antes


@pytest.mark.concurrencia
def test_PO16_concurrencia_dos_put_simultaneos(engine, app_engine):
    with Session(engine) as setup_db:
        ids_previos = list(
            setup_db.scalars(
                select(PoliticaReembolso.id).where(
                    PoliticaReembolso.vigente_hasta.is_(None)
                )
            ).all()
        )
        if not ids_previos:
            marca = ahora_utc()
            semillas = [
                PoliticaReembolso(
                    minutos_minimos=m,
                    porcentaje=Decimal(p),
                    vigente_desde=marca,
                    vigente_hasta=None,
                )
                for m, p in ((1440, 90), (120, 50), (0, 0))
            ]
            setup_db.add_all(semillas)
            setup_db.flush()
            ids_previos = [s.id for s in semillas]
        max_id_antes = max(ids_previos)
        setup_db.commit()

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str]] = []
    lock = threading.Lock()

    def actualizar(version_porcentaje: int):
        payload = PoliticaReembolsoIn(
            rangos=[
                RangoPoliticaIn(
                    minutos_minimos=600,
                    porcentaje=Decimal(version_porcentaje),
                ),
                RangoPoliticaIn(minutos_minimos=0, porcentaje=Decimal(0)),
            ]
        )
        with Session(app_engine) as s:
            barrera.wait()
            try:
                out = politica_reembolso_service.reemplazar_vigente(s, payload)
                with lock:
                    resultados.append(("ok", str(out.vigente_desde)))
            except Exception as exc:  # noqa: BLE001
                with lock:
                    resultados.append(("error", repr(exc)))

    try:
        h1 = threading.Thread(target=actualizar, args=(70,))
        h2 = threading.Thread(target=actualizar, args=(85,))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert len(resultados) == 2
        assert all(tipo == "ok" for tipo, _ in resultados), resultados

        with Session(engine) as check_db:
            vigentes = list(
                check_db.scalars(
                    select(PoliticaReembolso)
                    .where(PoliticaReembolso.vigente_hasta.is_(None))
                    .order_by(PoliticaReembolso.minutos_minimos.desc())
                ).all()
            )
            assert [f.minutos_minimos for f in vigentes] == [600, 0]
            assert len({f.vigente_desde for f in vigentes}) == 1
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(
                delete(PoliticaReembolso).where(PoliticaReembolso.id > max_id_antes)
            )
            clean_db.execute(
                update(PoliticaReembolso)
                .where(PoliticaReembolso.id.in_(ids_previos))
                .values(vigente_hasta=None)
            )
            clean_db.commit()
