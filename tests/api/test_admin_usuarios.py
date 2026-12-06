import threading
import uuid

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.core.security import create_access_token
from app.models import ParametroSistema, Usuario
from app.schemas.admin import UsuarioAdminIn
from app.services import usuario_admin_service
from tests.factories import crear_usuario_directo


def _headers_rol(crear_usuario, rol: str, **extras) -> dict[str, str]:
    u = crear_usuario(rol=rol, **extras)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("GET", "/api/v1/admin/usuarios"),
        ("GET", "/api/v1/admin/usuarios/1"),
        ("POST", "/api/v1/admin/usuarios"),
        ("PATCH", "/api/v1/admin/usuarios/1"),
        ("PATCH", "/api/v1/admin/usuarios/1/estado"),
    ],
)
def test_US01_permisos_endpoints_admin_usuarios(client, crear_usuario, metodo, ruta):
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

    if metodo == "GET" and ruta == "/api/v1/admin/usuarios":
        resp_admin = client.get(ruta, headers=_headers_rol(crear_usuario, "administrador"))
        assert resp_admin.status_code == 200


def test_US02_crear_operador_activo_sin_password_hash(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    payload = {
        "tipo_documento": "CC",
        "numero_documento": " 1098765432 ",
        "nombre": "  Laura   Gómez ",
        "correo": "Laura.Gomez@TransInter.CO",
        "telefono": "3001234567",
        "password": "ClaveSegura123",
        "rol": "operador",
    }
    resp = client.post("/api/v1/admin/usuarios", json=payload, headers=headers)
    assert resp.status_code == 201
    body = resp.json()
    assert body["estado"] == "activo"
    assert body["rol"] == "operador"
    assert body["correo"] == "laura.gomez@transinter.co"
    assert body["numero_documento"] == "1098765432"
    assert body["nombre"] == "Laura Gómez"
    assert "password_hash" not in body

    usuario_db = db.get(Usuario, body["id"])
    assert usuario_db is not None
    assert usuario_db.terminos_aceptados_en is not None


def test_US03_crear_administrador_y_login(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ident = uuid.uuid4().hex[:8]
    correo = f"nuevo.admin.{ident}@transinter.co"
    resp = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "CE",
            "numero_documento": f"CE{ident.upper()}",
            "nombre": "Nuevo Administrador",
            "correo": correo,
            "password": "ClaveSegura123",
            "rol": "administrador",
        },
        headers=headers,
    )
    assert resp.status_code == 201

    login = client.post(
        "/api/v1/auth/login",
        json={"correo": correo, "password": "ClaveSegura123"},
    )
    assert login.status_code == 200
    assert "access_token" in login.json()


@pytest.mark.parametrize("rol_invalido", ["pasajero", "superadmin"])
def test_US04_crear_rol_invalido_rechaza_422(client, crear_usuario, rol_invalido):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "CC",
            "numero_documento": "1122334455",
            "nombre": "Rol Prohibido",
            "correo": "rol.prohibido@transinter.co",
            "password": "ClaveSegura123",
            "rol": rol_invalido,
        },
        headers=headers,
    )
    assert resp.status_code == 422


def test_US05_correo_duplicado_case_insensitive_409(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    crear_usuario(correo="duplicado@transinter.co")
    resp = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "CC",
            "numero_documento": "9988776655",
            "nombre": "Otro Usuario",
            "correo": "Duplicado@TransInter.CO",
            "password": "ClaveSegura123",
            "rol": "operador",
        },
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "USUARIO_DUPLICADO"


def test_US06_documento_duplicado_409_y_mismo_numero_otro_tipo_201(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    crear_usuario(tipo_documento="CC", numero_documento="7766554433")

    dup = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "CC",
            "numero_documento": "7766554433",
            "nombre": "Doc Igual",
            "correo": "doc.igual.1@transinter.co",
            "password": "ClaveSegura123",
            "rol": "operador",
        },
        headers=headers,
    )
    assert dup.status_code == 409
    assert dup.json()["codigo"] == "USUARIO_DUPLICADO"

    distinto_tipo = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "PAS",
            "numero_documento": "7766554433",
            "nombre": "Doc Otro Tipo",
            "correo": "doc.otro.tipo@transinter.co",
            "password": "ClaveSegura123",
            "rol": "operador",
        },
        headers=headers,
    )
    assert distinto_tipo.status_code == 201


@pytest.mark.parametrize("tipo_doc", ["TI", "RC"])
def test_US07_tipo_documento_ti_o_rc_422(client, crear_usuario, tipo_doc):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": tipo_doc,
            "numero_documento": "5544332211",
            "nombre": "Tipo No Permitido",
            "correo": f"tipo.{tipo_doc.lower()}@transinter.co",
            "password": "ClaveSegura123",
            "rol": "operador",
        },
        headers=headers,
    )
    assert resp.status_code == 422


def test_US08_password_incumple_par15_422(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    resp = client.post(
        "/api/v1/admin/usuarios",
        json={
            "tipo_documento": "CC",
            "numero_documento": "6655443322",
            "nombre": "Clave Corta",
            "correo": "clave.corta@transinter.co",
            "password": "Ab1",
            "rol": "operador",
        },
        headers=headers,
    )
    assert resp.status_code == 422
    assert resp.json()["codigo"] == "VALIDACION"


def test_US09_listar_filtros_paginacion_y_orden(client, crear_usuario):
    admin = crear_usuario(rol="administrador", nombre="Zeta Admin")
    headers = {"Authorization": f"Bearer {create_access_token(admin, 30)}"}

    u_b = crear_usuario(
        rol="operador",
        estado="activo",
        nombre="Beta Operador",
        correo="beta.busqueda@transinter.co",
        numero_documento="OP1002",
    )
    u_a = crear_usuario(
        rol="operador",
        estado="activo",
        nombre="Alfa Operador",
        correo="alfa.busqueda@transinter.co",
        numero_documento="OP1001",
    )
    crear_usuario(
        rol="operador",
        estado="inactivo",
        nombre="Gamma Inactivo",
        correo="gamma.busqueda@transinter.co",
        numero_documento="OP1003",
    )

    resp = client.get(
        "/api/v1/admin/usuarios",
        params={"rol": "operador", "estado": "activo", "q": "busqueda", "pagina": 1, "tamano": 1},
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["pagina"] == 1
    assert body["tamano"] == 1
    assert [item["id"] for item in body["items"]] == [u_a.id]

    pag2 = client.get(
        "/api/v1/admin/usuarios",
        params={"rol": "operador", "estado": "activo", "q": "OP100", "pagina": 2, "tamano": 1},
        headers=headers,
    )
    assert pag2.status_code == 200
    assert [item["id"] for item in pag2.json()["items"]] == [u_b.id]


def test_US10_obtener_usuario_detalle_y_404(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    objetivo = crear_usuario(rol="operador", nombre="Detalle Usuario")

    resp = client.get(f"/api/v1/admin/usuarios/{objetivo.id}", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == objetivo.id
    assert "password_hash" not in body

    no_existe = client.get("/api/v1/admin/usuarios/99999999", headers=headers)
    assert no_existe.status_code == 404
    assert no_existe.json()["codigo"] == "USUARIO_NO_ENCONTRADO"


def test_US11_patch_parcial_y_cuerpo_vacio_422(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    objetivo = crear_usuario(rol="operador", nombre="Nombre Original", telefono="3001112233")

    vacio = client.patch(f"/api/v1/admin/usuarios/{objetivo.id}", json={}, headers=headers)
    assert vacio.status_code == 422

    parcial = client.patch(
        f"/api/v1/admin/usuarios/{objetivo.id}",
        json={"nombre": "  Nombre   Editado "},
        headers=headers,
    )
    assert parcial.status_code == 200
    assert parcial.json()["nombre"] == "Nombre Editado"
    assert parcial.json()["telefono"] == "3001112233"

    limpiar_tel = client.patch(
        f"/api/v1/admin/usuarios/{objetivo.id}",
        json={"telefono": None},
        headers=headers,
    )
    assert limpiar_tel.status_code == 200
    assert limpiar_tel.json()["telefono"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"rol": "administrador"},
        {"correo": "otro@transinter.co"},
        {"password": "ClaveNueva123"},
        {"estado": "inactivo"},
    ],
)
def test_US12_patch_campos_prohibidos_422(client, crear_usuario, payload):
    headers = _headers_rol(crear_usuario, "administrador")
    objetivo = crear_usuario(rol="operador")
    resp = client.patch(
        f"/api/v1/admin/usuarios/{objetivo.id}",
        json=payload,
        headers=headers,
    )
    assert resp.status_code == 422


def test_US13_cambiar_estado_y_mismo_estado_idempotente(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    objetivo = crear_usuario(rol="operador", estado="activo")

    mismo = client.patch(
        f"/api/v1/admin/usuarios/{objetivo.id}/estado",
        json={"estado": "activo"},
        headers=headers,
    )
    assert mismo.status_code == 200
    assert mismo.json()["estado"] == "activo"

    inactivar = client.patch(
        f"/api/v1/admin/usuarios/{objetivo.id}/estado",
        json={"estado": "inactivo"},
        headers=headers,
    )
    assert inactivar.status_code == 200
    assert inactivar.json()["estado"] == "inactivo"

    reactivar = client.patch(
        f"/api/v1/admin/usuarios/{objetivo.id}/estado",
        json={"estado": "activo"},
        headers=headers,
    )
    assert reactivar.status_code == 200
    assert reactivar.json()["estado"] == "activo"


def test_US14_usuario_inactivado_recibe_401_con_jwt_previo(client, crear_usuario):
    headers_admin = _headers_rol(crear_usuario, "administrador")
    otro_admin = crear_usuario(rol="administrador", estado="activo")
    token_previo = create_access_token(otro_admin, 30)

    assert (
        client.get(
            "/api/v1/admin/usuarios",
            headers={"Authorization": f"Bearer {token_previo}"},
        ).status_code
        == 200
    )

    resp_inact = client.patch(
        f"/api/v1/admin/usuarios/{otro_admin.id}/estado",
        json={"estado": "inactivo"},
        headers=headers_admin,
    )
    assert resp_inact.status_code == 200

    assert (
        client.get(
            "/api/v1/admin/usuarios",
            headers={"Authorization": f"Bearer {token_previo}"},
        ).status_code
        == 401
    )


def test_US15_auto_inactivacion_admin_409(client, crear_usuario):
    admin = crear_usuario(rol="administrador", estado="activo")
    headers = {"Authorization": f"Bearer {create_access_token(admin, 30)}"}

    resp = client.patch(
        f"/api/v1/admin/usuarios/{admin.id}/estado",
        json={"estado": "inactivo"},
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "AUTO_DESACTIVACION_PROHIBIDA"


def test_US16_inactivar_ultimo_administrador_activo_409(db, crear_usuario):
    ultimo_admin = crear_usuario(rol="administrador", estado="activo")
    actor_operador = crear_usuario(rol="operador", estado="activo")

    # Garantizar dentro de la transacción de prueba que ultimo_admin es el único admin activo
    db.execute(
        update(Usuario)
        .where(
            Usuario.rol == "administrador",
            Usuario.estado == "activo",
            Usuario.id != ultimo_admin.id,
        )
        .values(estado="inactivo")
    )
    db.flush()

    with pytest.raises(ErrorNegocio) as exc:
        usuario_admin_service.cambiar_estado_usuario(
            db,
            ultimo_admin.id,
            "inactivo",
            actor_id=actor_operador.id,
        )
    assert exc.value.status == 409
    assert exc.value.codigo == "ULTIMO_ADMINISTRADOR_ACTIVO"


def test_US17_inactivar_pendiente_verificacion_409(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    pendiente = crear_usuario(rol="pasajero", estado="pendiente_verificacion")

    resp = client.patch(
        f"/api/v1/admin/usuarios/{pendiente.id}/estado",
        json={"estado": "inactivo"},
        headers=headers,
    )
    assert resp.status_code == 409
    assert resp.json()["codigo"] == "TRANSICION_ESTADO_INVALIDA"


def test_US18_delete_usuario_con_app_role_permission_denied(db, crear_usuario):
    usuario = crear_usuario(rol="operador")
    with pytest.raises(ProgrammingError) as exc_info:
        db.execute(text("DELETE FROM usuario WHERE id = :id"), {"id": usuario.id})
        db.flush()
    assert "permission denied" in str(exc_info.value).lower()


@pytest.mark.concurrencia
def test_US19_concurrencia_dos_post_mismo_correo(engine, app_engine):
    ident = uuid.uuid4().hex[:8]
    correo = f"conc.{ident}@transinter.co"
    creo_param = False

    with Session(engine) as setup_db:
        if setup_db.get(ParametroSistema, "password_longitud_min") is None:
            setup_db.add(
                ParametroSistema(
                    clave="password_longitud_min",
                    valor="8",
                    tipo_dato="entero",
                    descripcion="Param concurrencia",
                )
            )
            creo_param = True
        setup_db.commit()

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str | int]] = []
    lock = threading.Lock()

    def crear(indice: int):
        payload = UsuarioAdminIn(
            tipo_documento="CC",
            numero_documento=f"CNC{ident.upper()}{indice}",
            nombre=f"Concurrencia {indice}",
            correo=correo if indice == 1 else correo.upper(),
            password="ClaveSegura123",
            rol="operador",
        )
        with Session(app_engine) as s:
            barrera.wait()
            try:
                out = usuario_admin_service.crear_usuario(s, payload)
                with lock:
                    resultados.append(("ok", out.id))
            except ErrorNegocio as exc:
                with lock:
                    resultados.append(("error", exc.codigo))

    try:
        h1 = threading.Thread(target=crear, args=(1,))
        h2 = threading.Thread(target=crear, args=(2,))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        oks = [r for r in resultados if r[0] == "ok"]
        errs = [r for r in resultados if r[0] == "error"]
        assert len(oks) == 1
        assert errs == [("error", "USUARIO_DUPLICADO")]
    finally:
        with Session(engine) as clean_db:
            ids = list(
                clean_db.scalars(
                    select(Usuario.id).where(Usuario.correo == correo)
                ).all()
            )
            if ids:
                clean_db.execute(delete(Usuario).where(Usuario.id.in_(ids)))
            if creo_param:
                clean_db.execute(
                    delete(ParametroSistema).where(
                        ParametroSistema.clave == "password_longitud_min"
                    )
                )
            clean_db.commit()


@pytest.mark.concurrencia
def test_US20_concurrencia_dos_admins_inactivacion_mutua(engine, app_engine):
    admins_desactivados_temp: list[int] = []
    creados_ids: list[int] = []

    with Session(engine) as setup_db:
        admins_previos = list(
            setup_db.scalars(
                select(Usuario.id).where(
                    Usuario.rol == "administrador",
                    Usuario.estado == "activo",
                )
            ).all()
        )
        if admins_previos:
            admins_desactivados_temp = admins_previos
            setup_db.execute(
                update(Usuario)
                .where(Usuario.id.in_(admins_previos))
                .values(estado="inactivo")
            )

        a1 = crear_usuario_directo(setup_db, rol="administrador", estado="activo")
        a2 = crear_usuario_directo(setup_db, rol="administrador", estado="activo")
        setup_db.commit()
        a1_id, a2_id = a1.id, a2.id
        creados_ids = [a1_id, a2_id]

    barrera = threading.Barrier(2)
    resultados: list[tuple[str, str]] = []
    lock = threading.Lock()

    def inactivar(actor_id: int, target_id: int):
        with Session(app_engine) as s:
            barrera.wait()
            try:
                usuario_admin_service.cambiar_estado_usuario(
                    s,
                    target_id,
                    "inactivo",
                    actor_id=actor_id,
                )
                with lock:
                    resultados.append(("ok", str(target_id)))
            except ErrorNegocio as exc:
                with lock:
                    resultados.append(("error", exc.codigo))

    try:
        h1 = threading.Thread(target=inactivar, args=(a1_id, a2_id))
        h2 = threading.Thread(target=inactivar, args=(a2_id, a1_id))
        h1.start()
        h2.start()
        h1.join()
        h2.join()

        assert len(resultados) == 2
        with Session(engine) as check_db:
            estados = {
                u.id: u.estado
                for u in check_db.scalars(
                    select(Usuario).where(Usuario.id.in_(creados_ids))
                ).all()
            }
        activos_finales = sum(1 for st in estados.values() if st == "activo")
        assert activos_finales >= 1
        assert ("ok", str(a1_id)) in resultados or ("ok", str(a2_id)) in resultados
    finally:
        with Session(engine) as clean_db:
            for uid in creados_ids:
                try:
                    with clean_db.begin_nested():
                        clean_db.execute(delete(Usuario).where(Usuario.id == uid))
                except IntegrityError:
                    # auditoria es inmutable (ON DELETE RESTRICT); inactivar si queda referenciado
                    clean_db.execute(
                        update(Usuario).where(Usuario.id == uid).values(estado="inactivo")
                    )
            if admins_desactivados_temp:
                clean_db.execute(
                    update(Usuario)
                    .where(Usuario.id.in_(admins_desactivados_temp))
                    .values(estado="activo")
                )
            clean_db.commit()
