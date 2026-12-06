import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DatabaseError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import Bus, ParametroSistema, Silla, Terminal
from app.schemas.flota import BusIn
from app.services import bus_service
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import (
    crear_bus_con_sillas,
    crear_terminal,
    crear_viaje,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/admin/buses"),
        ("GET", "/api/v1/admin/buses/1"),
        ("POST", "/api/v1/admin/buses"),
        ("PATCH", "/api/v1/admin/buses/1"),
        ("PATCH", "/api/v1/admin/buses/1/estado"),
        ("PATCH", "/api/v1/admin/buses/1/ubicacion"),
        ("GET", "/api/v1/admin/buses/1/sillas"),
    ],
)
def test_BU01_permisos_endpoints_buses(client, crear_usuario, metodo, ruta):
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

    if metodo == "GET" and ruta == "/api/v1/admin/buses":
        assert (
            client.request(
                metodo,
                ruta,
                headers=_headers_rol(crear_usuario, "administrador"),
            ).status_code
            == 200
        )


def test_BU02_crear_bus_crea_sillas_estandar(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    terminal = crear_terminal(db)

    res = client.post(
        "/api/v1/admin/buses",
        headers=headers,
        json={
            "placa": "abc-123",
            "modelo": "Mercedes OF-1721 2022",
            "terminal_actual_id": terminal.id,
            "capacidad": 12,
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert body["placa"] == "ABC123"
    assert body["estado"] == "activo"
    assert body["capacidad"] == 12
    assert len(body["documentos"]) == 3

    sillas = client.get(f"/api/v1/admin/buses/{body['id']}/sillas", headers=headers).json()
    assert [s["numero"] for s in sillas] == [str(i) for i in range(1, 13)]
    assert all(s["tipo"] == "estandar" for s in sillas)


def test_BU03_placa_duplicada_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    terminal = crear_terminal(db)
    crear_bus_con_sillas(db, terminal_actual=terminal, placa="XYZ789")

    res = client.post(
        "/api/v1/admin/buses",
        headers=headers,
        json={
            "placa": " xyz - 789 ",
            "modelo": "Otro",
            "terminal_actual_id": terminal.id,
            "capacidad": 10,
        },
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "BUS_DUPLICADO"


def test_BU04_placa_invalida_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    terminal = crear_terminal(db)

    for mala in ("AB12", "ABCDEFGHIJK", "ABC*12"):
        res = client.post(
            "/api/v1/admin/buses",
            headers=headers,
            json={
                "placa": mala,
                "modelo": "Modelo",
                "terminal_actual_id": terminal.id,
                "capacidad": 10,
            },
        )
        assert res.status_code == 422


def test_BU05_capacidad_invalida_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    terminal = crear_terminal(db)

    for mala in (0, 101, 12.5, "12", True):
        res = client.post(
            "/api/v1/admin/buses",
            headers=headers,
            json={
                "placa": "CAP123",
                "modelo": "Modelo",
                "terminal_actual_id": terminal.id,
                "capacidad": mala,
            },
        )
        assert res.status_code == 422


def test_BU06_terminal_inexistente_o_inactiva_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    inactiva = crear_terminal(db, estado="inactiva")

    r_no = client.post(
        "/api/v1/admin/buses",
        headers=headers,
        json={
            "placa": "TER111",
            "modelo": "Modelo",
            "terminal_actual_id": 999999,
            "capacidad": 10,
        },
    )
    assert r_no.status_code == 422
    assert r_no.json()["codigo"] == "TERMINAL_NO_ENCONTRADA"

    r_inac = client.post(
        "/api/v1/admin/buses",
        headers=headers,
        json={
            "placa": "TER222",
            "modelo": "Modelo",
            "terminal_actual_id": inactiva.id,
            "capacidad": 10,
        },
    )
    assert r_inac.status_code == 422
    assert r_inac.json()["codigo"] == "TERMINAL_INACTIVA"


def test_BU07_creacion_atomica_si_falla_sillas_no_queda_bus(db, monkeypatch):
    terminal = crear_terminal(db)

    def fallar_sillas(*_args, **_kwargs):
        raise RuntimeError("Fallo simulado al insertar sillas")

    monkeypatch.setattr(bus_service, "_insertar_sillas", fallar_sillas)

    with pytest.raises(RuntimeError, match="Fallo simulado"):
        bus_service.crear_bus(
            db,
            BusIn(
                placa="ATO999",
                modelo="Modelo",
                terminal_actual_id=terminal.id,
                capacidad=10,
            ),
        )

    assert db.scalar(select(Bus).where(Bus.placa == "ATO999")) is None


def test_BU08_bus_sin_sillas_falla_ti019(db):
    terminal = crear_terminal(db)
    bus = Bus(
        placa="NOSEAT1",
        modelo="Sin Sillas",
        terminal_actual_id=terminal.id,
        estado="activo",
    )
    with pytest.raises(DatabaseError) as exc, db.begin_nested():
        db.add(bus)
        db.flush()
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert "TI019" in str(exc.value) or getattr(exc.value.orig, "sqlstate", None) == "TI019"


def test_BU09_patch_parcial_bus_y_validaciones(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    terminal = crear_terminal(db)
    bus1, _ = crear_bus_con_sillas(db, terminal_actual=terminal, placa="AAA111", modelo="V1")
    crear_bus_con_sillas(db, terminal_actual=terminal, placa="BBB222")

    ok = client.patch(
        f"/api/v1/admin/buses/{bus1.id}",
        headers=headers,
        json={"modelo": "Mercedes V2"},
    )
    assert ok.status_code == 200
    assert ok.json()["modelo"] == "Mercedes V2"
    assert ok.json()["placa"] == "AAA111"

    assert client.patch(f"/api/v1/admin/buses/{bus1.id}", headers=headers, json={}).status_code == 422

    choca = client.patch(
        f"/api/v1/admin/buses/{bus1.id}",
        headers=headers,
        json={"placa": "bbb-222"},
    )
    assert choca.status_code == 409
    assert choca.json()["codigo"] == "BUS_DUPLICADO"


def test_BU10_patch_campos_no_editables_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    terminal = crear_terminal(db)
    bus, _ = crear_bus_con_sillas(db, terminal_actual=terminal)

    for campo, valor in (
        ("capacidad", 30),
        ("terminal_actual_id", terminal.id),
        ("estado", "mantenimiento"),
    ):
        res = client.patch(
            f"/api/v1/admin/buses/{bus.id}",
            headers=headers,
            json={campo: valor},
        )
        assert res.status_code == 422


def test_BU11_lista_buses_filtra_ordena_e_incluye_capacidad(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db)
    t2 = crear_terminal(db)
    b_b, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=8, placa="ZZZ999", modelo="Volvo")
    b_a, _ = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=6, placa="AAA111", modelo="Scania")
    crear_bus_con_sillas(db, terminal_actual=t2, cantidad_sillas=4, placa="MMM555", estado="mantenimiento")

    res = client.get(
        "/api/v1/admin/buses",
        headers=headers,
        params={"estado": "activo", "terminal_actual_id": t1.id},
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert [i["id"] for i in items] == [b_a.id, b_b.id]
    assert [i["capacidad"] for i in items] == [6, 8]

    res_q = client.get("/api/v1/admin/buses", headers=headers, params={"q": "volvo"})
    assert [i["id"] for i in res_q.json()["items"]] == [b_b.id]


def test_BU12_detalle_bus_incluye_tres_documentos_sin_registro(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db, cantidad_sillas=10)

    res = client.get(f"/api/v1/admin/buses/{bus.id}", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["capacidad"] == 10
    assert [d["tipo"] for d in body["documentos"]] == [
        "soat",
        "revision_tecnomecanica",
        "tarjeta_operacion",
    ]
    assert all(d["estado"] == "sin_registro" for d in body["documentos"])


def test_BU13_sillas_ordenadas_numericamente(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db, cantidad_sillas=11)

    res = client.get(f"/api/v1/admin/buses/{bus.id}/sillas", headers=headers)
    assert res.status_code == 200
    assert [s["numero"] for s in res.json()] == [str(i) for i in range(1, 12)]


def test_BU14_bus_inexistente_404(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    for fn in (
        lambda: client.get("/api/v1/admin/buses/999999", headers=headers),
        lambda: client.patch("/api/v1/admin/buses/999999", headers=headers, json={"modelo": "X"}),
        lambda: client.patch("/api/v1/admin/buses/999999/estado", headers=headers, json={"estado": "inactivo"}),
        lambda: client.patch("/api/v1/admin/buses/999999/ubicacion", headers=headers, json={"terminal_id": 1}),
        lambda: client.get("/api/v1/admin/buses/999999/sillas", headers=headers),
    ):
        res = fn()
        assert res.status_code == 404
        assert res.json()["codigo"] == "BUS_NO_ENCONTRADO"


def test_BU15_cambios_estado_sin_viajes(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)

    for est in ("mantenimiento", "inactivo", "activo"):
        res = client.patch(
            f"/api/v1/admin/buses/{bus.id}/estado",
            headers=headers,
            json={"estado": est},
        )
        assert res.status_code == 200
        assert res.json()["estado"] == est


def test_BU16_cambio_estado_con_viaje_futuro_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)
    crear_viaje(db, bus=bus, salida_programada=datetime.now(UTC) + timedelta(hours=5))

    res = client.patch(
        f"/api/v1/admin/buses/{bus.id}/estado",
        headers=headers,
        json={"estado": "mantenimiento"},
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "BUS_CON_VIAJES_PENDIENTES"
    assert res.json()["detalles"] == {"viajes_futuros": 1, "viajes_en_curso": 0}


def test_BU17_cambio_estado_con_viaje_en_curso_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)
    ahora = datetime.now(UTC)
    crear_viaje(
        db,
        bus=bus,
        salida_programada=ahora - timedelta(minutes=20),
        llegada_estimada=ahora + timedelta(hours=3),
        bloqueo_hasta=ahora + timedelta(hours=3, minutes=30),
        salida_real=ahora - timedelta(minutes=20),
        estado="en_curso",
    )

    res = client.patch(
        f"/api/v1/admin/buses/{bus.id}/estado",
        headers=headers,
        json={"estado": "inactivo"},
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "BUS_CON_VIAJES_PENDIENTES"
    assert res.json()["detalles"]["viajes_en_curso"] == 1


def test_BU18_viajes_finalizados_cancelados_o_vencidos_no_bloquean(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    admin = crear_usuario(rol="administrador")
    bus, _ = crear_bus_con_sillas(db)
    ahora = datetime.now(UTC)

    # Programado con salida vencida
    crear_viaje(db, bus=bus, creado_por=admin, salida_programada=ahora - timedelta(hours=2))
    # Finalizado
    crear_viaje(
        db,
        bus=bus,
        creado_por=admin,
        salida_programada=ahora - timedelta(days=1),
        llegada_estimada=ahora - timedelta(hours=21),
        bloqueo_hasta=ahora - timedelta(hours=20, minutes=30),
        salida_real=ahora - timedelta(days=1),
        llegada_real=ahora - timedelta(hours=21),
        estado="finalizado",
    )
    # Cancelado futuro
    crear_viaje(
        db,
        bus=bus,
        creado_por=admin,
        salida_programada=ahora + timedelta(days=2),
        estado="cancelado",
        motivo_cancelacion="Cancelado",
        cancelado_por_id=admin.id,
        cancelado_en=ahora,
    )

    res = client.patch(
        f"/api/v1/admin/buses/{bus.id}/estado",
        headers=headers,
        json={"estado": "mantenimiento"},
    )
    assert res.status_code == 200


def test_BU19_estado_repetido_200(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db, estado="activo")
    res = client.patch(
        f"/api/v1/admin/buses/{bus.id}/estado",
        headers=headers,
        json={"estado": "activo"},
    )
    assert res.status_code == 200
    assert res.json()["estado"] == "activo"


def test_BU20_estado_invalido_422(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    bus, _ = crear_bus_con_sillas(db)
    res = client.patch(
        f"/api/v1/admin/buses/{bus.id}/estado",
        headers=headers,
        json={"estado": "varado"},
    )
    assert res.status_code == 422


def test_BU21_ubicacion_manual_validaciones(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db, estado="activa")
    t2 = crear_terminal(db, estado="activa")
    t_inac = crear_terminal(db, estado="inactiva")
    bus, _ = crear_bus_con_sillas(db, terminal_actual=t1)

    ok = client.patch(
        f"/api/v1/admin/buses/{bus.id}/ubicacion",
        headers=headers,
        json={"terminal_id": t2.id},
    )
    assert ok.status_code == 200
    assert ok.json()["terminal_actual"]["id"] == t2.id

    bad_term = client.patch(
        f"/api/v1/admin/buses/{bus.id}/ubicacion",
        headers=headers,
        json={"terminal_id": t_inac.id},
    )
    assert bad_term.status_code == 422
    assert bad_term.json()["codigo"] == "TERMINAL_INACTIVA"

    crear_viaje(db, bus=bus, salida_programada=datetime.now(UTC) + timedelta(hours=4))
    bad_viaje = client.patch(
        f"/api/v1/admin/buses/{bus.id}/ubicacion",
        headers=headers,
        json={"terminal_id": t1.id},
    )
    assert bad_viaje.status_code == 409
    assert bad_viaje.json()["codigo"] == "BUS_CON_VIAJES_PENDIENTES"


def test_BU22_rol_app_no_puede_borrar_flota(db):
    if TEST_DATABASE_URL_APP is None:
        pytest.skip("TEST_DATABASE_URL_APP no está definida")

    bus, _ = crear_bus_con_sillas(db)
    for tabla in ("bus", "silla", "documento_bus", "conductor"):
        with pytest.raises(ProgrammingError) as exc, db.begin_nested():
            db.execute(text(f"DELETE FROM {tabla} WHERE id = :id"), {"id": bus.id})
        assert "permission denied" in str(exc.value).lower()


@pytest.mark.concurrencia
def test_BU23_concurrencia_dos_post_misma_placa(engine, app_engine):
    ident = uuid.uuid4().hex[:6].upper()
    placa = f"CNC{ident}"[:9]
    creo_param = False

    with Session(engine) as setup_db:
        if setup_db.get(ParametroSistema, "documentos_alerta_dias") is None:
            setup_db.add(
                ParametroSistema(
                    clave="documentos_alerta_dias",
                    valor="30",
                    tipo_dato="entero",
                    descripcion="Param concurrencia",
                )
            )
            creo_param = True

        t = Terminal(
            nombre=f"T Bus Conc {ident}",
            ciudad=f"C {ident}",
            departamento="Depto",
            direccion="Dir",
            estado="activa",
        )
        setup_db.add(t)
        setup_db.commit()
        tid = t.id

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str | int]] = []
    lock = threading.Lock()

    def crear():
        with Session(app_engine) as s:
            barrera.wait()
            try:
                out = bus_service.crear_bus(
                    s,
                    BusIn(placa=placa, modelo="Conc", terminal_actual_id=tid, capacidad=4),
                )
                with lock:
                    resultados.append(("ok", out.id))
            except ErrorNegocio as exc:
                with lock:
                    resultados.append(("error", exc.codigo))

    try:
        h1 = threading.Thread(target=crear)
        h2 = threading.Thread(target=crear)
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        oks = [r for r in resultados if r[0] == "ok"]
        errs = [r for r in resultados if r[0] == "error"]
        assert len(oks) == 1
        assert errs == [("error", "BUS_DUPLICADO")]
    finally:
        with Session(engine) as clean_db:
            bus_ids = list(
                clean_db.scalars(select(Bus.id).where(Bus.placa == placa)).all()
            )
            if bus_ids:
                clean_db.execute(delete(Silla).where(Silla.bus_id.in_(bus_ids)))
                clean_db.execute(delete(Bus).where(Bus.id.in_(bus_ids)))
            clean_db.execute(delete(Terminal).where(Terminal.id == tid))
            if creo_param:
                clean_db.execute(
                    delete(ParametroSistema).where(
                        ParametroSistema.clave == "documentos_alerta_dias"
                    )
                )
            clean_db.commit()


@pytest.mark.concurrencia
def test_BU24_concurrencia_dos_cambios_estado_mismo_bus(engine, app_engine):
    ident = uuid.uuid4().hex[:6].upper()
    creo_param = False

    with Session(engine) as setup_db:
        if setup_db.get(ParametroSistema, "documentos_alerta_dias") is None:
            setup_db.add(
                ParametroSistema(
                    clave="documentos_alerta_dias",
                    valor="30",
                    tipo_dato="entero",
                    descripcion="Param concurrencia",
                )
            )
            creo_param = True

        t = Terminal(
            nombre=f"T Est Conc {ident}",
            ciudad=f"CE {ident}",
            departamento="Depto",
            direccion="Dir",
            estado="activa",
        )
        setup_db.add(t)
        setup_db.flush()
        b = Bus(
            placa=f"EST{ident}"[:9],
            modelo="Modelo",
            terminal_actual_id=t.id,
            estado="activo",
        )
        setup_db.add(b)
        setup_db.flush()
        setup_db.add(Silla(bus_id=b.id, numero="1", tipo="estandar"))
        setup_db.commit()
        tid, bid = t.id, b.id

    barrera = threading.Barrier(2)
    estados: list[str] = []
    lock = threading.Lock()

    def cambiar(nuevo: str):
        with Session(app_engine) as s:
            barrera.wait()
            out = bus_service.cambiar_estado_bus(s, bid, nuevo)
            with lock:
                estados.append(out.estado)

    try:
        h1 = threading.Thread(target=cambiar, args=("mantenimiento",))
        h2 = threading.Thread(target=cambiar, args=("inactivo",))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert set(estados) <= {"mantenimiento", "inactivo"}
        with Session(engine) as check_db:
            assert check_db.get(Bus, bid).estado in {"mantenimiento", "inactivo"}
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Silla).where(Silla.bus_id == bid))
            clean_db.execute(delete(Bus).where(Bus.id == bid))
            clean_db.execute(delete(Terminal).where(Terminal.id == tid))
            if creo_param:
                clean_db.execute(
                    delete(ParametroSistema).where(
                        ParametroSistema.clave == "documentos_alerta_dias"
                    )
                )
            clean_db.commit()
