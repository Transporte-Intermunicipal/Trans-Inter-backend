import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import ProgrammingError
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
    Pago,
    ParametroSistema,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Viaje,
)
from app.services import tiquete_service
from app.utils.fechas import fijar_reloj
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import (
    crear_bus_apto,
    crear_compra_pagada,
    crear_conductor,
    crear_parada,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
    crear_viaje,
)


def _headers(usuario) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(usuario, 30)}"}


def test_TQ01_mis_tiquetes_auth_filtra_propios_y_pagina(client, db, crear_usuario):
    assert client.get("/api/v1/mis-tiquetes").status_code == 401
    u1 = crear_usuario()
    u2 = crear_usuario()
    ruta = crear_ruta(db)
    v1, s1 = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=2))
    v2, s2 = crear_viaje(db, ruta=ruta, salida_programada=datetime.now(UTC) + timedelta(days=3))

    _, _, t1 = crear_compra_pagada(db, viaje=v1, silla_viaje=s1[0], usuario=u1)
    _, _, t2 = crear_compra_pagada(db, viaje=v2, silla_viaje=s2[0], usuario=u1)
    crear_compra_pagada(db, viaje=v1, silla_viaje=s1[1], usuario=u2)

    res = client.get("/api/v1/mis-tiquetes", headers=_headers(u1), params={"viaje_id": v1.id})
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["id"] == t1.id

    res_all = client.get("/api/v1/mis-tiquetes", headers=_headers(u1), params={"pagina": 1, "tamano": 1})
    assert res_all.status_code == 200
    assert res_all.json()["total"] == 2
    assert len(res_all.json()["items"]) == 1
    assert res_all.json()["items"][0]["id"] in (t1.id, t2.id)


def test_TQ02_detalle_tiquete_dueno_tercero_404_y_admin(client, db, crear_usuario):
    dueno = crear_usuario()
    otro = crear_usuario()
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db)
    _, _, tiquete = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    assert client.get(f"/api/v1/tiquetes/{tiquete.id}", headers=_headers(dueno)).status_code == 200
    assert client.get(f"/api/v1/tiquetes/{tiquete.id}", headers=_headers(admin)).status_code == 200
    r_otro = client.get(f"/api/v1/tiquetes/{tiquete.id}", headers=_headers(otro))
    assert r_otro.status_code == 404
    assert r_otro.json()["codigo"] == "TIQUETE_NO_ENCONTRADO"


def test_TQ03_detalle_tiquete_incluye_itinerario_paradas_estimadas(client, db, crear_usuario):
    dueno = crear_usuario()
    ruta = crear_ruta(db, duracion_estimada_min=180)
    crear_parada(db, ruta, orden=1, nombre="Parada Km 60", minutos_desde_origen=60)
    salida = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=salida)
    _, _, tiquete = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    res = client.get(f"/api/v1/tiquetes/{tiquete.id}", headers=_headers(dueno))
    assert res.status_code == 200
    paradas = res.json()["paradas"]
    assert len(paradas) == 1
    assert paradas[0]["nombre"] == "Parada Km 60"
    assert paradas[0]["hora_estimada_paso"] == "2026-12-10T16:00:00Z"


def test_TQ04_qr_devuelve_png_y_404_tercero(client, db, crear_usuario):
    dueno = crear_usuario()
    otro = crear_usuario()
    viaje, sillas = crear_viaje(db)
    _, _, tiquete = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], usuario=dueno)

    res = client.get(f"/api/v1/tiquetes/{tiquete.id}/qr", headers=_headers(dueno))
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert client.get(f"/api/v1/tiquetes/{tiquete.id}/qr", headers=_headers(otro)).status_code == 404


def test_TQ05_y_TQ06_y_TQ07_abordaje_permisos_ventana_e_idempotencia(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 14, 15, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        pasajero = crear_usuario(rol="pasajero")
        operador = crear_usuario(rol="operador")
        admin = crear_usuario(rol="administrador")

        assert client.post("/api/v1/operacion/abordaje/validar", json={"codigo": "X"}).status_code == 401
        assert client.post("/api/v1/operacion/abordaje/validar", headers=_headers(pasajero), json={"codigo": "X"}).status_code == 403

        viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(minutes=45))
        _, _, t1 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
        _, _, t2 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])

        res_op = client.post("/api/v1/operacion/abordaje/validar", headers=_headers(operador), json={"codigo": t1.codigo})
        assert res_op.status_code == 200
        assert res_op.json()["estado"] == "abordado"
        db.refresh(t1)
        assert t1.abordado_por_id == operador.id

        # TQ-07 segunda validación
        res_dup = client.post("/api/v1/operacion/abordaje/validar", headers=_headers(admin), json={"codigo": t1.codigo})
        assert res_dup.status_code == 409
        assert res_dup.json()["codigo"] == "TIQUETE_YA_ABORDADO"

        # Administrador también puede validar abordaje
        res_admin = client.post("/api/v1/operacion/abordaje/validar", headers=_headers(admin), json={"codigo": t2.codigo})
        assert res_admin.status_code == 200
    finally:
        fijar_reloj(None)


def test_TQ08_abordaje_fuera_de_ventana_409(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        operador = crear_usuario(rol="operador")
        viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(minutes=61))
        _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

        res = client.post("/api/v1/operacion/abordaje/validar", headers=_headers(operador), json={"codigo": tiq.codigo})
        assert res.status_code == 409
        assert res.json()["codigo"] == "VENTANA_ABORDAJE_NO_ABIERTA"
    finally:
        fijar_reloj(None)


def test_TQ09_abordaje_viaje_no_programado_409(client, db, crear_usuario):
    operador = crear_usuario(rol="operador")
    ahora = datetime.now(UTC)
    viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(minutes=10))
    _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    viaje.estado = "en_curso"
    viaje.salida_real = ahora
    db.flush()

    res = client.post("/api/v1/operacion/abordaje/validar", headers=_headers(operador), json={"codigo": tiq.codigo})
    assert res.status_code == 409
    assert res.json()["codigo"] == "ABORDAJE_FUERA_DE_ESTADO"


def test_TQ10_abordaje_tiquete_cancelado_409(client, db, crear_usuario):
    operador = crear_usuario(rol="operador")
    admin = crear_usuario(rol="administrador")
    viaje, sillas = crear_viaje(db, salida_programada=datetime.now(UTC) + timedelta(minutes=10))
    compra, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    sillas[0].estado = "disponible"
    tiq.estado = "cancelado"
    compra.estado = "cancelada"
    db.add(
        Cancelacion(
            tiquete_id=tiq.id,
            origen="usuario",
            regla_aplicada="estandar",
            solicitada_por_id=admin.id,
            minutos_antelacion=10,
            porcentaje_reembolso=Decimal(0),
            valor_reembolso=Decimal(0),
        )
    )
    db.flush()

    res = client.post("/api/v1/operacion/abordaje/validar", headers=_headers(operador), json={"codigo": tiq.codigo})
    assert res.status_code == 409
    assert res.json()["codigo"] == "TIQUETE_NO_VALIDO_ABORDAJE"


def test_TQ11_codigo_qr_inexistente_404(client, crear_usuario):
    operador = crear_usuario(rol="operador")
    res = client.post(
        "/api/v1/operacion/abordaje/validar",
        headers=_headers(operador),
        json={"codigo": "TIQ-NO-EXISTE"},
    )
    assert res.status_code == 404
    assert res.json()["codigo"] == "TIQUETE_NO_ENCONTRADO"


def test_TQ12_lista_abordaje_viaje_con_filtros(client, db, crear_usuario):
    operador = crear_usuario(rol="operador")
    viaje, sillas = crear_viaje(db)
    _, _, t1 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    _, _, _t2 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])
    t1.estado = "abordado"
    t1.abordado_en = datetime.now(UTC)
    t1.abordado_por_id = operador.id
    db.flush()

    res = client.get(
        f"/api/v1/operacion/viajes/{viaje.id}/tiquetes",
        headers=_headers(operador),
        params={"estado": "abordado", "q": t1.pasajero_numero_documento[:6]},
    )
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["id"] == t1.id
    assert client.get("/api/v1/operacion/viajes/999999/tiquetes", headers=_headers(operador)).status_code == 404


def test_TQ13_tiquete_abordado_permanece_al_finalizar_viaje_e7(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        operador = crear_usuario(rol="operador")
        t1 = crear_terminal(db)
        t2 = crear_terminal(db)
        ruta = crear_ruta(db, origen=t1, destino=t2)
        bus, _ = crear_bus_apto(db, terminal_actual=t1)
        viaje, sillas = crear_viaje(db, ruta=ruta, bus=bus, salida_programada=ahora + timedelta(minutes=10))
        _, _, t_ab = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
        _, _, t_no = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])

        assert client.post("/api/v1/operacion/abordaje/validar", headers=_headers(operador), json={"codigo": t_ab.codigo}).status_code == 200
        assert client.post(f"/api/v1/operacion/viajes/{viaje.id}/iniciar", headers=_headers(operador)).status_code == 200
        assert client.post(f"/api/v1/operacion/viajes/{viaje.id}/finalizar", headers=_headers(operador)).status_code == 200

        db.refresh(t_ab)
        db.refresh(t_no)
        assert t_ab.estado == "abordado"
        assert t_no.estado == "no_presentado"
    finally:
        fijar_reloj(None)


def test_TQ14_cambio_parametro_abordaje_ventana_aplica_inmediato(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        operador = crear_usuario(rol="operador")
        viaje, sillas = crear_viaje(db, salida_programada=ahora + timedelta(minutes=90))
        _, _, tiq = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])

        assert client.post("/api/v1/operacion/abordaje/validar", headers=_headers(operador), json={"codigo": tiq.codigo}).status_code == 409
        param = db.get(ParametroSistema, "abordaje_ventana_min")
        if param is not None:
            param.valor = "120"
        else:
            db.add(ParametroSistema(clave="abordaje_ventana_min", valor="120", tipo_dato="entero", descripcion="test"))
        db.flush()

        res = client.post("/api/v1/operacion/abordaje/validar", headers=_headers(operador), json={"codigo": tiq.codigo})
        assert res.status_code == 200
    finally:
        fijar_reloj(None)


def test_TQ15_trans_inter_app_no_puede_borrar_cancelacion(app_engine):
    if TEST_DATABASE_URL_APP is None:
        pytest.skip("TEST_DATABASE_URL_APP no configurado en este entorno")

    with Session(app_engine) as ses:
        assert ses.execute(text("SELECT current_user")).scalar() == "trans_inter_app"
        with pytest.raises(ProgrammingError):
            ses.execute(delete(Cancelacion))


@pytest.mark.concurrencia
def test_TQ16_concurrencia_dos_abordajes_simultaneos_mismo_codigo(engine, app_engine):
    ahora = datetime.now(UTC)
    with Session(engine) as setup_db:
        operador = crear_usuario_directo(setup_db, rol="operador")
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2)
        bus, _ = crear_bus_apto(setup_db, terminal_actual=t1)
        cond = crear_conductor(setup_db)
        viaje, sillas = crear_viaje(
            setup_db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            creado_por=operador,
            salida_programada=ahora + timedelta(minutes=20),
        )
        compra, pago, tiq = crear_compra_pagada(setup_db, viaje=viaje, silla_viaje=sillas[0])
        setup_db.commit()
        ids = {
            "op": operador.id,
            "tiq": tiq.id,
            "codigo": tiq.codigo,
            "pago": pago.id,
            "compra": compra.id,
            "viaje": viaje.id,
            "bus": bus.id,
            "cond": cond.id,
            "ruta": ruta.id,
            "t1": t1.id,
            "t2": t2.id,
            "comprador": compra.usuario_id,
        }

    barrera = threading.Barrier(2)
    resultados: list[str] = []
    lock = threading.Lock()

    def abordar():
        barrera.wait()
        try:
            res = tiquete_service.validar_abordaje(
                None,
                codigo=str(ids["codigo"]),
                actor_id=int(ids["op"]),
                ahora=ahora,
                session_factory=lambda: Session(app_engine),
            )
            with lock:
                resultados.append(f"ok:{res.estado}")
        except ErrorNegocio as exc:
            with lock:
                resultados.append(f"err:{exc.status}:{exc.codigo}")

    try:
        h1 = threading.Thread(target=abordar)
        h2 = threading.Thread(target=abordar)
        h1.start()
        h2.start()
        h1.join()
        h2.join()
        assert sorted(resultados) == ["err:409:TIQUETE_YA_ABORDADO", "ok:abordado"]
    finally:
        with Session(engine) as clean_db:
            res_ids = list(
                clean_db.scalars(select(Reserva.id).where(Reserva.compra_id == ids["compra"])).all()
            )
            if res_ids:
                clean_db.execute(delete(DetalleReserva).where(DetalleReserva.reserva_id.in_(res_ids)))
                clean_db.execute(delete(Reserva).where(Reserva.id.in_(res_ids)))
            clean_db.execute(delete(Tiquete).where(Tiquete.id == ids["tiq"]))
            clean_db.execute(delete(Pago).where(Pago.id == ids["pago"]))
            clean_db.execute(delete(Compra).where(Compra.id == ids["compra"]))
            clean_db.execute(delete(SillaViaje).where(SillaViaje.viaje_id == ids["viaje"]))
            clean_db.execute(delete(Viaje).where(Viaje.id == ids["viaje"]))
            clean_db.execute(delete(DocumentoBus).where(DocumentoBus.bus_id == ids["bus"]))
            clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus"]))
            clean_db.execute(delete(Bus).where(Bus.id == ids["bus"]))
            clean_db.execute(delete(Conductor).where(Conductor.id == ids["cond"]))
            clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
            clean_db.commit()
