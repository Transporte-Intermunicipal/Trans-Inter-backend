import threading
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import Conductor, ParametroSistema
from app.schemas.flota import ConductorIn
from app.services import conductor_service
from app.services.vigencia import conductor_apto
from tests.factories import crear_conductor, crear_viaje


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/admin/conductores"),
        ("GET", "/api/v1/admin/conductores/1"),
        ("POST", "/api/v1/admin/conductores"),
        ("PATCH", "/api/v1/admin/conductores/1"),
        ("PATCH", "/api/v1/admin/conductores/1/estado"),
    ],
)
def test_CO01_permisos_endpoints_conductores(client, crear_usuario, metodo, ruta):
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
    if metodo == "GET" and ruta == "/api/v1/admin/conductores":
        assert (
            client.request(
                metodo,
                ruta,
                headers=_headers_rol(crear_usuario, "administrador"),
            ).status_code
            == 200
        )


def test_CO02_crear_conductor_y_normalizar_categoria(client, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    res = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "CC",
            "numero_documento": "1098 765 432",
            "nombre": "  Carlos   Pérez ",
            "telefono": "300 123 4567",
            "numero_licencia": " lic-554433 ",
            "categoria_licencia": "c2",
            "vencimiento_licencia": "2027-08-15",
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert body["estado"] == "activo"
    assert body["categoria_licencia"] == "C2"
    assert body["numero_documento"] == "1098765432"
    assert body["nombre"] == "Carlos Pérez"
    assert body["numero_licencia"] == "LIC-554433"


def test_CO03_duplicado_por_tipo_y_numero(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    crear_conductor(db, tipo_documento="CC", numero_documento="555111")

    dup = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "CC",
            "numero_documento": "555 111",
            "nombre": "Otro",
            "numero_licencia": "LIC-1",
            "categoria_licencia": "C2",
            "vencimiento_licencia": "2027-06-01",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["codigo"] == "CONDUCTOR_DUPLICADO"

    otro_tipo = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "CE",
            "numero_documento": "555111",
            "nombre": "Extranjero",
            "numero_licencia": "LIC-2",
            "categoria_licencia": "C2",
            "vencimiento_licencia": "2027-06-01",
        },
    )
    assert otro_tipo.status_code == 201


def test_CO04_tipo_documento_ti_422(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    res = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "TI",
            "numero_documento": "999888",
            "nombre": "Menor",
            "numero_licencia": "LIC-9",
            "categoria_licencia": "C2",
            "vencimiento_licencia": "2027-06-01",
        },
    )
    assert res.status_code == 422


def test_CO05_categoria_b1_no_habilitada_422(client, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    res = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "CC",
            "numero_documento": "777888",
            "nombre": "Juan",
            "numero_licencia": "LIC-7",
            "categoria_licencia": "B1",
            "vencimiento_licencia": "2027-06-01",
        },
    )
    assert res.status_code == 422
    assert res.json()["codigo"] == "CATEGORIA_NO_HABILITADA"
    assert res.json()["detalles"]["habilitadas"] == ["C2", "C3"]


def test_CO06_cambio_par21_no_invalida_retroactivo(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    existente = crear_conductor(db, categoria_licencia="C2")

    db.get(ParametroSistema, "licencias_habilitadas").valor = "C3"
    db.flush()

    rechazado = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "CC",
            "numero_documento": "888111",
            "nombre": "Nuevo C2",
            "numero_licencia": "LIC-8",
            "categoria_licencia": "C2",
            "vencimiento_licencia": "2027-06-01",
        },
    )
    assert rechazado.status_code == 422

    res_exist = client.get(f"/api/v1/admin/conductores/{existente.id}", headers=headers)
    assert res_exist.status_code == 200
    assert res_exist.json()["categoria_licencia"] == "C2"


def test_CO07_vencimiento_anterior_a_hoy_422_e_igual_201(client, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    ayer = (reloj_fijo - timedelta(days=1)).isoformat()
    hoy = reloj_fijo.isoformat()

    bad = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "CC",
            "numero_documento": "111222",
            "nombre": "Vencido",
            "numero_licencia": "LIC-V",
            "categoria_licencia": "C2",
            "vencimiento_licencia": ayer,
        },
    )
    assert bad.status_code == 422
    assert bad.json()["codigo"] == "LICENCIA_VENCIDA"

    ok = client.post(
        "/api/v1/admin/conductores",
        headers=headers,
        json={
            "tipo_documento": "CC",
            "numero_documento": "111333",
            "nombre": "Hoy",
            "numero_licencia": "LIC-H",
            "categoria_licencia": "C2",
            "vencimiento_licencia": hoy,
        },
    )
    assert ok.status_code == 201


def test_CO08_patch_telefono_con_licencia_vencida_y_vacio_422(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    cond = crear_conductor(db, vencimiento_licencia=reloj_fijo - timedelta(days=10))

    ok = client.patch(
        f"/api/v1/admin/conductores/{cond.id}",
        headers=headers,
        json={"telefono": "3150001122"},
    )
    assert ok.status_code == 200
    assert ok.json()["telefono"] == "3150001122"

    ok_campos = client.patch(
        f"/api/v1/admin/conductores/{cond.id}",
        headers=headers,
        json={
            "nombre": "Nombre Actualizado",
            "numero_licencia": "LIC-NUEVA",
            "categoria_licencia": "C3",
            "vencimiento_licencia": (reloj_fijo + timedelta(days=90)).isoformat(),
        },
    )
    assert ok_campos.status_code == 200
    assert ok_campos.json()["categoria_licencia"] == "C3"

    assert (
        client.patch(
            f"/api/v1/admin/conductores/{cond.id}",
            headers=headers,
            json={},
        ).status_code
        == 422
    )


def test_CO09_patch_documento_a_existente_409(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    c1 = crear_conductor(db, tipo_documento="CC", numero_documento="DOC1")
    c2 = crear_conductor(db, tipo_documento="CC", numero_documento="DOC2")

    res = client.patch(
        f"/api/v1/admin/conductores/{c1.id}",
        headers=headers,
        json={"numero_documento": c2.numero_documento},
    )
    assert res.status_code == 409
    assert res.json()["codigo"] == "CONDUCTOR_DUPLICADO"


def test_CO10_lista_filtra_por_estado_q_y_licencia_por_vencer(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    c1 = crear_conductor(
        db,
        nombre="Ana Gómez",
        numero_documento="1010",
        estado="activo",
        vencimiento_licencia=reloj_fijo + timedelta(days=10),
    )
    c2 = crear_conductor(
        db,
        nombre="Beto Pérez",
        numero_documento="2020",
        estado="activo",
        vencimiento_licencia=reloj_fijo + timedelta(days=120),
    )
    crear_conductor(db, nombre="Carlos Inac", estado="inactivo", vencimiento_licencia=reloj_fijo + timedelta(days=5))

    res_act = client.get(
        "/api/v1/admin/conductores",
        headers=headers,
        params={"estado": "activo"},
    )
    assert [i["id"] for i in res_act.json()["items"]] == [c1.id, c2.id]

    res_q = client.get("/api/v1/admin/conductores", headers=headers, params={"q": "1010"})
    assert [i["id"] for i in res_q.json()["items"]] == [c1.id]

    res_v = client.get(
        "/api/v1/admin/conductores",
        headers=headers,
        params={"estado": "activo", "licencia_por_vencer": True},
    )
    assert [i["id"] for i in res_v.json()["items"]] == [c1.id]


def test_CO11_detalle_trae_licencia_y_dias_restantes(client, db, crear_usuario, reloj_fijo):
    headers = _headers_rol(crear_usuario, "administrador")
    cond = crear_conductor(db, vencimiento_licencia=reloj_fijo + timedelta(days=15))

    res = client.get(f"/api/v1/admin/conductores/{cond.id}", headers=headers)
    assert res.status_code == 200
    assert res.json()["licencia"] == {"estado": "por_vencer", "dias_restantes": 15}


def test_CO12_cambios_estado_conductor_y_proteccion_viajes(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    c_libre = crear_conductor(db)

    for est in ("suspendido", "inactivo", "activo", "activo"):
        res = client.patch(
            f"/api/v1/admin/conductores/{c_libre.id}/estado",
            headers=headers,
            json={"estado": est},
        )
        assert res.status_code == 200 and res.json()["estado"] == est

    c_fut = crear_conductor(db)
    crear_viaje(db, conductor=c_fut, salida_programada=datetime.now(UTC) + timedelta(hours=3))
    r_fut = client.patch(
        f"/api/v1/admin/conductores/{c_fut.id}/estado",
        headers=headers,
        json={"estado": "suspendido"},
    )
    assert r_fut.status_code == 409
    assert r_fut.json()["codigo"] == "CONDUCTOR_CON_VIAJES_PENDIENTES"
    assert r_fut.json()["detalles"]["viajes_futuros"] == 1

    c_curso = crear_conductor(db)
    ahora = datetime.now(UTC)
    crear_viaje(
        db,
        conductor=c_curso,
        salida_programada=ahora - timedelta(minutes=15),
        llegada_estimada=ahora + timedelta(hours=2),
        bloqueo_hasta=ahora + timedelta(hours=2, minutes=30),
        salida_real=ahora - timedelta(minutes=15),
        estado="en_curso",
    )
    r_curso = client.patch(
        f"/api/v1/admin/conductores/{c_curso.id}/estado",
        headers=headers,
        json={"estado": "inactivo"},
    )
    assert r_curso.status_code == 409
    assert r_curso.json()["detalles"]["viajes_en_curso"] == 1


def test_CO13_conductor_apto_devuelve_motivos(db, flota_parameters):
    hasta = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)
    c1 = crear_conductor(
        db,
        estado="inactivo",
        categoria_licencia="B1",
        vencimiento_licencia=date(2026, 12, 5),
    )
    r1 = conductor_apto(db, c1.id, hasta)
    assert r1.apto is False
    assert set(r1.motivos) == {"INACTIVO", "LICENCIA_VENCIDA", "CATEGORIA_NO_HABILITADA"}

    c2 = crear_conductor(db, estado="suspendido", categoria_licencia="C2", vencimiento_licencia=date(2026, 12, 20))
    r2 = conductor_apto(db, c2.id, hasta)
    assert r2.apto is False and r2.motivos == ["SUSPENDIDO"]


def test_CO14_conductor_apto_licencia_borde_mismo_dia(db, flota_parameters):
    hasta = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)
    c_ok = crear_conductor(db, vencimiento_licencia=date(2026, 12, 10))
    c_no = crear_conductor(db, vencimiento_licencia=date(2026, 12, 9))

    assert conductor_apto(db, c_ok.id, hasta).apto is True
    r_no = conductor_apto(db, c_no.id, hasta)
    assert r_no.apto is False and r_no.motivos == ["LICENCIA_VENCIDA"]


def test_CO15_telefono_con_letras_o_muy_largo_422(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    for tel in ("300ABC1234", "1" * 21):
        res = client.post(
            "/api/v1/admin/conductores",
            headers=headers,
            json={
                "tipo_documento": "CC",
                "numero_documento": f"T{len(tel)}",
                "nombre": "Test Tel",
                "telefono": tel,
                "numero_licencia": "LIC-T",
                "categoria_licencia": "C2",
                "vencimiento_licencia": "2027-06-01",
            },
        )
        assert res.status_code == 422


def test_CO16_conductor_inexistente_404(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    for fn in (
        lambda: client.get("/api/v1/admin/conductores/999999", headers=headers),
        lambda: client.patch("/api/v1/admin/conductores/999999", headers=headers, json={"nombre": "X"}),
        lambda: client.patch("/api/v1/admin/conductores/999999/estado", headers=headers, json={"estado": "inactivo"}),
    ):
        res = fn()
        assert res.status_code == 404
        assert res.json()["codigo"] == "CONDUCTOR_NO_ENCONTRADO"


@pytest.mark.concurrencia
def test_CO17_concurrencia_dos_post_mismo_documento(engine, app_engine):
    num_doc = f"CNC{uuid.uuid4().hex[:8].upper()}"
    params_creados: list[str] = []

    with Session(engine) as setup_db:
        for clave, valor, tipo in (
            ("licencias_habilitadas", "C2,C3", "texto"),
            ("documentos_alerta_dias", "30", "entero"),
        ):
            if setup_db.get(ParametroSistema, clave) is None:
                setup_db.add(
                    ParametroSistema(
                        clave=clave,
                        valor=valor,
                        tipo_dato=tipo,
                        descripcion="Param concurrencia",
                    )
                )
                params_creados.append(clave)
        setup_db.commit()

    payload = ConductorIn(
        tipo_documento="CC",
        numero_documento=num_doc,
        nombre="Conductor Concurrencia",
        telefono="3001112233",
        numero_licencia=f"LIC{num_doc}",
        categoria_licencia="C2",
        vencimiento_licencia=date(2027, 12, 31),
    )

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str | int]] = []
    lock = threading.Lock()

    def crear():
        with Session(app_engine) as s:
            barrera.wait()
            try:
                out = conductor_service.crear_conductor(s, payload, hoy=date(2026, 12, 3))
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
        assert errs == [("error", "CONDUCTOR_DUPLICADO")]
    finally:
        with Session(engine) as clean_db:
            ids = list(
                clean_db.scalars(
                    select(Conductor.id).where(
                        Conductor.tipo_documento == "CC",
                        Conductor.numero_documento == num_doc,
                    )
                ).all()
            )
            if ids:
                clean_db.execute(delete(Conductor).where(Conductor.id.in_(ids)))
            if params_creados:
                clean_db.execute(
                    delete(ParametroSistema).where(ParametroSistema.clave.in_(params_creados))
                )
            clean_db.commit()
