import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio
from app.db.transacciones import ejecutar_transaccion
from app.models import Bus, Conductor, Ruta, Silla, Terminal, Usuario, Viaje
from tests.factories import (
    crear_bus_con_sillas,
    crear_conductor,
    crear_ruta,
    crear_terminal,
    crear_usuario_directo,
)


@pytest.mark.concurrencia
def test_SQ01_lock_timeout_55p03_con_fila_bloqueada(engine, app_engine):
    ident = uuid.uuid4().hex[:8]
    with Session(engine) as setup_db:
        term = crear_terminal(setup_db, nombre=f"LockTerm {ident}")
        setup_db.commit()
        term_id = term.id

    listo = threading.Event()
    liberar = threading.Event()

    def sostener_bloqueo():
        with Session(app_engine) as holder:
            holder.execute(
                select(Terminal).where(Terminal.id == term_id).with_for_update()
            ).first()
            listo.set()
            liberar.wait(timeout=5)
            holder.rollback()

    t = threading.Thread(target=sostener_bloqueo)
    t.start()
    try:
        assert listo.wait(timeout=3)
        with pytest.raises(ErrorNegocio) as exc:
            ejecutar_transaccion(
                lambda: Session(app_engine),
                lambda db: db.scalar(
                    select(Terminal).where(Terminal.id == term_id).with_for_update()
                ),
                lock_timeout_ms=150,
                max_reintentos=1,
            )
        assert exc.value.status == 503
        assert exc.value.codigo == "BLOQUEO_AGOTADO"
    finally:
        liberar.set()
        t.join(timeout=5)
        with Session(engine) as clean_db:
            clean_db.execute(delete(Terminal).where(Terminal.id == term_id))
            clean_db.commit()


def test_SQ02_reintenta_con_exito_tras_40p01_en_primer_intento(app_engine):
    llamadas = 0

    def fn(db: Session) -> str:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            raise DBAPIError(
                "SELECT 1",
                {},
                SimpleNamespace(sqlstate="40P01", diag=SimpleNamespace(constraint_name=None)),  # type: ignore[arg-type]
            )
        return str(db.scalar(text("SELECT 1")))

    res = ejecutar_transaccion(
        lambda: Session(app_engine),
        fn,
        backoff_segundos=(0.0,),
    )
    assert res == "1"
    assert llamadas == 2


@pytest.mark.concurrencia
def test_SQ03_violacion_real_ex_viaje_bus_sin_cruce_23p01(engine, app_engine):
    with Session(engine) as setup_db:
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2)
        bus, _ = crear_bus_con_sillas(setup_db, terminal_actual=t1)
        cond1 = crear_conductor(setup_db)
        cond2 = crear_conductor(setup_db)
        admin = crear_usuario_directo(setup_db, rol="administrador")
        salida = datetime.now(UTC) + timedelta(days=3)
        llegada = salida + timedelta(hours=2)
        bloqueo = llegada + timedelta(minutes=30)
        v1 = Viaje(
            ruta_id=ruta.id,
            bus_id=bus.id,
            conductor_id=cond1.id,
            salida_programada=salida,
            llegada_estimada=llegada,
            bloqueo_hasta=bloqueo,
            estado="programado",
            creado_por_id=admin.id,
        )
        setup_db.add(v1)
        setup_db.commit()
        ids = {
            "t1": t1.id,
            "t2": t2.id,
            "ruta": ruta.id,
            "bus": bus.id,
            "conds": [cond1.id, cond2.id],
            "admin": admin.id,
            "v1": v1.id,
        }

    try:
        with pytest.raises(ErrorNegocio) as exc:
            ejecutar_transaccion(
                lambda: Session(app_engine),
                lambda db: db.add(
                    Viaje(
                        ruta_id=ids["ruta"],
                        bus_id=ids["bus"],
                        conductor_id=ids["conds"][1],
                        salida_programada=salida + timedelta(minutes=30),
                        llegada_estimada=llegada + timedelta(minutes=30),
                        bloqueo_hasta=bloqueo + timedelta(minutes=30),
                        estado="programado",
                        creado_por_id=ids["admin"],
                    )
                ),
            )
        assert exc.value.status == 409
        assert exc.value.codigo == "CRUCE_HORARIO_BUS"
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Viaje).where(Viaje.bus_id == ids["bus"]))
            clean_db.execute(delete(Silla).where(Silla.bus_id == ids["bus"]))
            clean_db.execute(delete(Bus).where(Bus.id == ids["bus"]))
            clean_db.execute(delete(Conductor).where(Conductor.id.in_(ids["conds"])))
            clean_db.execute(delete(Ruta).where(Ruta.id == ids["ruta"]))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([ids["t1"], ids["t2"]])))
            clean_db.execute(delete(Usuario).where(Usuario.id == ids["admin"]))
            clean_db.commit()


@pytest.mark.concurrencia
def test_SQ04_violacion_real_uq_ruta_origen_destino_activa_23505(engine, app_engine):
    with Session(engine) as setup_db:
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        ruta = crear_ruta(setup_db, origen=t1, destino=t2, estado="activa")
        setup_db.commit()
        t1_id, t2_id, r_id = t1.id, t2.id, ruta.id

    try:
        with pytest.raises(ErrorNegocio) as exc:
            ejecutar_transaccion(
                lambda: Session(app_engine),
                lambda db: db.add(
                    Ruta(
                        terminal_origen_id=t1_id,
                        terminal_destino_id=t2_id,
                        distancia_km=100,
                        duracion_estimada_min=120,
                        precio=40000,
                        estado="activa",
                    )
                ),
            )
        assert exc.value.status == 409
        assert exc.value.codigo == "RUTA_DUPLICADA"
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Ruta).where(Ruta.id == r_id))
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([t1_id, t2_id])))
            clean_db.commit()


@pytest.mark.concurrencia
def test_SQ05_violacion_real_check_constraint_23514(engine, app_engine):
    with Session(engine) as setup_db:
        t1 = crear_terminal(setup_db)
        t2 = crear_terminal(setup_db)
        setup_db.commit()
        t1_id, t2_id = t1.id, t2.id

    try:
        with pytest.raises(ErrorNegocio) as exc:
            ejecutar_transaccion(
                lambda: Session(app_engine),
                lambda db: db.add(
                    Ruta(
                        terminal_origen_id=t1_id,
                        terminal_destino_id=t2_id,
                        distancia_km=100,
                        duracion_estimada_min=120,
                        precio=-1000,
                        estado="activa",
                    )
                ),
            )
        assert exc.value.status == 422
        assert exc.value.codigo == "VALIDACION"
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Terminal).where(Terminal.id.in_([t1_id, t2_id])))
            clean_db.commit()


def test_SQ06_violacion_real_fk_23503(app_engine):
    with pytest.raises(ErrorNegocio) as exc:
        ejecutar_transaccion(
            lambda: Session(app_engine),
            lambda db: db.add(
                Ruta(
                    terminal_origen_id=99999991,
                    terminal_destino_id=99999992,
                    distancia_km=50,
                    duracion_estimada_min=60,
                    precio=20000,
                    estado="activa",
                )
            ),
        )
    assert exc.value.status == 422
    assert exc.value.codigo == "REFERENCIA_INVALIDA"


@pytest.mark.concurrencia
def test_SQ07_violacion_real_trigger_ti001_500_y_log_error(engine, app_engine, caplog):
    with Session(engine) as setup_db:
        u = crear_usuario_directo(setup_db, rol="pasajero", estado="pendiente_verificacion")
        setup_db.commit()
        u_id = u.id

    try:
        with caplog.at_level(logging.ERROR), pytest.raises(ErrorNegocio) as exc:
            ejecutar_transaccion(
                lambda: Session(app_engine),
                lambda db: db.execute(
                    update(Usuario).where(Usuario.id == u_id).values(estado="inactivo")
                ),
            )
        assert exc.value.status == 500
        assert exc.value.codigo == "ERROR_INTERNO_BD"
        assert exc.value.detalles == {"sqlstate": "TI001"}
        assert any("TI001" in rec.message for rec in caplog.records)
    finally:
        with Session(engine) as clean_db:
            clean_db.execute(delete(Usuario).where(Usuario.id == u_id))
            clean_db.commit()


def test_SQ08_error_en_ejecutar_transaccion_hace_rollback_limpio(app_engine):
    nombre_unico = f"RollbackTerm-{uuid.uuid4().hex[:8]}"

    def fn(db: Session):
        db.add(
            Terminal(
                nombre=nombre_unico,
                ciudad="Bogotá",
                departamento="Cundinamarca",
                direccion="Calle 10",
                estado="activa",
            )
        )
        db.flush()
        raise RuntimeError("Fallo simulado mitad de transacción")

    with pytest.raises(RuntimeError):
        ejecutar_transaccion(lambda: Session(app_engine), fn)

    with Session(app_engine) as verify_db:
        assert (
            verify_db.scalar(
                select(Terminal.id).where(Terminal.nombre == nombre_unico)
            )
            is None
        )
