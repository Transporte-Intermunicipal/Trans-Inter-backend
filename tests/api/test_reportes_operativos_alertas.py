from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import create_access_token
from app.models import Pago, Reembolso
from app.utils.fechas import fijar_reloj
from tests.conftest import TEST_DATABASE_URL_APP
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_conductor,
    crear_documento_bus,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


def test_VR01_puntualidad_calcula_a_tiempo_retrasados_promedio_y_maximo(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, duracion_estimada_min=120)

    # Viaje 1: 3 min tarde (a tiempo)
    s1 = datetime(2026, 12, 5, 13, 0, tzinfo=UTC)
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=s1,
        estado="finalizado",
        salida_real=s1 + timedelta(minutes=3),
        llegada_real=s1 + timedelta(minutes=123),
    )
    # Viaje 2: 20 min tarde (retrasado)
    s2 = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=s2,
        estado="finalizado",
        salida_real=s2 + timedelta(minutes=20),
        llegada_real=s2 + timedelta(minutes=140),
    )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/puntualidad",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total_viajes"] == 2
    assert body["viajes_finalizados"] == 2
    assert body["viajes_a_tiempo"] == 1
    assert body["viajes_retrasados"] == 1
    assert body["porcentaje_a_tiempo"] == 50.0
    assert body["retraso_promedio_min"] == 11.5
    assert body["retraso_maximo_min"] == 20
    assert body["viajes_cancelados"] == 0
    assert body["porcentaje_cancelados"] == 0.0


def test_VR02_puntualidad_reporta_cancelados_sin_distorsionar_promedio(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    admin = crear_usuario(rol="administrador")
    ruta = crear_ruta(db, duracion_estimada_min=120)

    s1 = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=s1,
        estado="finalizado",
        salida_real=s1 + timedelta(minutes=10),
        llegada_real=s1 + timedelta(minutes=130),
    )
    s2 = datetime(2026, 12, 5, 18, 0, tzinfo=UTC)
    crear_viaje(
        db,
        ruta=ruta,
        salida_programada=s2,
        estado="cancelado",
        motivo_cancelacion="Falla mecánica",
        cancelado_por_id=admin.id,
        cancelado_en=s2 - timedelta(hours=1),
    )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/puntualidad",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total_viajes"] == 2
    assert body["viajes_finalizados"] == 1
    assert body["viajes_cancelados"] == 1
    assert body["porcentaje_cancelados"] == 50.0
    assert body["retraso_promedio_min"] == 10.0


def test_VR03_puntualidad_filtra_por_ruta_y_zona_bogota(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta_objetivo = crear_ruta(db, duracion_estimada_min=60)
    otra_ruta = crear_ruta(db, duracion_estimada_min=60)

    # 2026-12-06T03:00Z = 2026-12-05 22:00 Colombia (dentro del día 5)
    s_col_5 = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)
    crear_viaje(
        db,
        ruta=ruta_objetivo,
        salida_programada=s_col_5,
        estado="finalizado",
        salida_real=s_col_5,
        llegada_real=s_col_5 + timedelta(minutes=60),
    )
    # 2026-12-06T06:00Z = 2026-12-06 01:00 Colombia (día 6, fuera de filtro)
    s_col_6 = datetime(2026, 12, 6, 6, 0, tzinfo=UTC)
    crear_viaje(
        db,
        ruta=ruta_objetivo,
        salida_programada=s_col_6,
        estado="finalizado",
        salida_real=s_col_6 + timedelta(minutes=50),
        llegada_real=s_col_6 + timedelta(minutes=110),
    )
    # Otra ruta en día 5 con 30 min de retraso
    crear_viaje(
        db,
        ruta=otra_ruta,
        salida_programada=s_col_5,
        estado="finalizado",
        salida_real=s_col_5 + timedelta(minutes=30),
        llegada_real=s_col_5 + timedelta(minutes=90),
    )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/puntualidad",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta_objetivo.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total_viajes"] == 1
    assert body["viajes_a_tiempo"] == 1
    assert body["retraso_maximo_min"] == 0


def test_VR04_permisos_viajes_en_riesgo(client, crear_usuario):
    url = "/api/v1/admin/alertas/viajes-en-riesgo"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=_headers_rol(crear_usuario, "pasajero")).status_code == 403
    assert client.get(url, headers=_headers_rol(crear_usuario, "operador")).status_code == 403
    res = client.get(url, headers=_headers_rol(crear_usuario, "administrador"))
    assert res.status_code == 200
    assert res.headers.get("Cache-Control") == "no-store"


def test_VR05_detecta_viaje_en_curso_con_retraso_que_invade_bus(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        headers = _headers_rol(crear_usuario, "administrador")
        t1 = crear_terminal(db, ciudad="Pamplona")
        t2 = crear_terminal(db, ciudad="Cúcuta")
        ruta = crear_ruta(db, origen=t1, destino=t2, duracion_estimada_min=150)
        bus, _ = crear_bus_con_sillas(db, terminal_actual=t1, placa="RIESG1")

        # Salió 45 min tarde; bloqueo_hasta normal = 16:00 -> proyectado 16:45
        salida1 = ahora - timedelta(minutes=180)
        v1, _ = crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            salida_programada=salida1,
            llegada_estimada=ahora - timedelta(minutes=30),
            bloqueo_hasta=ahora,
            estado="en_curso",
            salida_real=salida1 + timedelta(minutes=45),
        )
        v2, _ = crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            salida_programada=ahora + timedelta(minutes=30),
            llegada_estimada=ahora + timedelta(minutes=180),
            bloqueo_hasta=ahora + timedelta(minutes=210),
        )
        db.flush()

        res = client.get("/api/v1/admin/alertas/viajes-en-riesgo", headers=headers)
        assert res.status_code == 200
        items = res.json()["items"]
        assert len(items) == 1
        assert items[0]["viaje_id"] == v1.id
        assert items[0]["ruta_nombre"] == "Pamplona → Cúcuta"
        assert items[0]["retraso_min"] == 45
        assert items[0]["conflictos"] == [
            {
                "recurso": "bus",
                "recurso_id": bus.id,
                "referencia": "RIESG1",
                "viaje_afectado_id": v2.id,
                "salida_programada_afectado": (ahora + timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
                "solapamiento_min": 15,
            }
        ]
    finally:
        fijar_reloj(None)


def test_VR06_detecta_viaje_programado_retrasado_mismo_conductor(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        headers = _headers_rol(crear_usuario, "administrador")
        ruta = crear_ruta(db, duracion_estimada_min=60)
        cond = crear_conductor(db, nombre="Conductor Alerta")

        # Programado con salida_programada hace 40 min -> retraso_min = 40; bloqueo_hasta = 17:00 -> 17:40
        v1, _ = crear_viaje(
            db,
            ruta=ruta,
            conductor=cond,
            salida_programada=ahora - timedelta(minutes=40),
            llegada_estimada=ahora + timedelta(minutes=30),
            bloqueo_hasta=ahora + timedelta(minutes=60),
            estado="programado",
        )
        v2, _ = crear_viaje(
            db,
            ruta=ruta,
            conductor=cond,
            salida_programada=ahora + timedelta(minutes=80),
            llegada_estimada=ahora + timedelta(minutes=140),
            bloqueo_hasta=ahora + timedelta(minutes=170),
        )
        db.flush()

        res = client.get("/api/v1/admin/alertas/viajes-en-riesgo", headers=headers)
        assert res.status_code == 200
        items = res.json()["items"]
        assert len(items) == 1
        assert items[0]["viaje_id"] == v1.id
        assert items[0]["conflictos"][0]["recurso"] == "conductor"
        assert items[0]["conflictos"][0]["viaje_afectado_id"] == v2.id
        assert items[0]["conflictos"][0]["solapamiento_min"] == 20
    finally:
        fijar_reloj(None)


def test_VR07_borde_semiabierto_bloqueo_igual_siguiente_salida_no_es_riesgo(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        headers = _headers_rol(crear_usuario, "administrador")
        bus, _ = crear_bus_con_sillas(db, placa="EDGE01")
        cond = crear_conductor(db)
        ruta = crear_ruta(db, duracion_estimada_min=120)

        s1 = ahora - timedelta(minutes=150)
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=s1,
            llegada_estimada=ahora - timedelta(minutes=30),
            bloqueo_hasta=ahora,
            estado="en_curso",
            salida_real=s1 + timedelta(minutes=30),
        )
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=ahora + timedelta(minutes=30),
            llegada_estimada=ahora + timedelta(minutes=150),
            bloqueo_hasta=ahora + timedelta(minutes=180),
        )
        db.flush()

        res = client.get("/api/v1/admin/alertas/viajes-en-riesgo", headers=headers)
        assert res.status_code == 200
        assert res.json()["items"] == []
    finally:
        fijar_reloj(None)


def test_VR08_siguiente_viaje_cancelado_no_genera_riesgo(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        headers = _headers_rol(crear_usuario, "administrador")
        admin = crear_usuario(rol="administrador")
        bus, _ = crear_bus_con_sillas(db, placa="CANC01")
        cond = crear_conductor(db)
        ruta = crear_ruta(db, duracion_estimada_min=120)

        s1 = ahora - timedelta(minutes=180)
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=s1,
            llegada_estimada=ahora - timedelta(minutes=30),
            bloqueo_hasta=ahora,
            estado="en_curso",
            salida_real=s1 + timedelta(minutes=45),
        )
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=ahora + timedelta(minutes=15),
            llegada_estimada=ahora + timedelta(minutes=135),
            bloqueo_hasta=ahora + timedelta(minutes=165),
            estado="cancelado",
            motivo_cancelacion="Cancelado antes de salir",
            cancelado_por_id=admin.id,
            cancelado_en=ahora - timedelta(hours=1),
        )
        db.flush()

        res = client.get("/api/v1/admin/alertas/viajes-en-riesgo", headers=headers)
        assert res.status_code == 200
        assert res.json()["items"] == []
    finally:
        fijar_reloj(None)


def test_VR09_viajes_finalizados_o_cancelados_no_aparecen_en_riesgo(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        headers = _headers_rol(crear_usuario, "administrador")
        admin = crear_usuario(rol="administrador")
        bus, _ = crear_bus_con_sillas(db, placa="FIN001")
        cond = crear_conductor(db)
        ruta = crear_ruta(db, duracion_estimada_min=90)

        s1 = ahora - timedelta(minutes=150)
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=s1,
            llegada_estimada=ahora - timedelta(minutes=30),
            bloqueo_hasta=ahora,
            estado="finalizado",
            salida_real=s1 + timedelta(minutes=60),
            llegada_real=ahora,
        )
        s2 = ahora + timedelta(minutes=5)
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=s2,
            llegada_estimada=s2 + timedelta(minutes=90),
            bloqueo_hasta=s2 + timedelta(minutes=120),
            estado="cancelado",
            motivo_cancelacion="Cancelado",
            cancelado_por_id=admin.id,
            cancelado_en=ahora,
        )
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=ahora + timedelta(minutes=15),
            llegada_estimada=ahora + timedelta(minutes=105),
            bloqueo_hasta=ahora + timedelta(minutes=135),
        )
        db.flush()

        res = client.get("/api/v1/admin/alertas/viajes-en-riesgo", headers=headers)
        assert res.status_code == 200
        assert res.json()["items"] == []
    finally:
        fijar_reloj(None)


def test_VR10_resumen_consolida_kpis_y_alertas(client, db, crear_usuario):
    ahora = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)
    fijar_reloj(lambda: ahora)
    try:
        headers = _headers_rol(crear_usuario, "administrador")
        admin = crear_usuario(rol="administrador")
        hoy_col = ahora.date()
        t1 = crear_terminal(db)
        t2 = crear_terminal(db)
        ruta = crear_ruta(db, origen=t1, destino=t2, precio=Decimal(100000), duracion_estimada_min=60)
        bus, _sillas = crear_bus_con_sillas(db, terminal_actual=t1, cantidad_sillas=2, placa="RESM01")
        crear_documento_bus(db, bus=bus, tipo="soat", fecha_vencimiento=hoy_col + timedelta(days=5))
        cond = crear_conductor(db, vencimiento_licencia=hoy_col + timedelta(days=365))

        # Viaje finalizado con 1 venta pagada y 1 reembolso en revisión
        s_fin = ahora - timedelta(hours=5)
        v_fin, sv_fin = crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=s_fin,
            llegada_estimada=s_fin + timedelta(minutes=60),
            bloqueo_hasta=s_fin + timedelta(minutes=90),
            estado="programado",
        )
        _, p_ok, t_ok = crear_compra_pagada(db, viaje=v_fin, silla_viaje=sv_fin[0], precio=Decimal(100000))
        p_ok.fecha_pago = s_fin
        t_ok.creado_en = s_fin
        v_fin.estado = "en_curso"
        v_fin.salida_real = s_fin
        db.flush()
        v_fin.estado = "finalizado"
        v_fin.llegada_real = s_fin + timedelta(minutes=60)

        # Viaje cancelado
        s_can = ahora - timedelta(hours=3)
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=s_can,
            llegada_estimada=s_can + timedelta(minutes=60),
            bloqueo_hasta=s_can + timedelta(minutes=90),
            estado="cancelado",
            motivo_cancelacion="Lluvia",
            cancelado_por_id=admin.id,
            cancelado_en=s_can,
        )

        # Viaje en curso que entra en riesgo frente al siguiente del mismo bus
        s_cur = ahora - timedelta(minutes=100)
        crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=s_cur,
            llegada_estimada=ahora - timedelta(minutes=30),
            bloqueo_hasta=ahora,
            estado="en_curso",
            salida_real=s_cur + timedelta(minutes=45),
        )
        v_sig, sv_sig = crear_viaje(
            db,
            ruta=ruta,
            bus=bus,
            conductor=cond,
            salida_programada=ahora + timedelta(minutes=30),
            llegada_estimada=ahora + timedelta(minutes=90),
            bloqueo_hasta=ahora + timedelta(minutes=120),
        )

        # Pago en revisión y reembolso en revisión
        comp_rev, _, _ = crear_reserva_activa(db, viaje=v_sig, silla_viaje=sv_sig[0])
        db.add(
            Pago(
                compra_id=comp_rev.id,
                referencia_externa="REV-RESUMEN-1",
                metodo="pse",
                valor=Decimal(100000),
                monto_pasarela=Decimal(100000),
                estado="en_revision",
                numero_intento=1,
                creado_en=ahora,
                fecha_expiracion=ahora + timedelta(minutes=10),
                fecha_pago=ahora,
            )
        )
        db.add(
            Reembolso(
                pago_id=p_ok.id,
                motivo="monto_inconsistente",
                valor=Decimal(10000),
                estado="en_revision",
                fecha_solicitud=ahora,
            )
        )
        db.flush()

        res = client.get(
            "/api/v1/admin/reportes/resumen",
            headers=headers,
            params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["kpis"] == {
            "ingresos_netos": 100000,
            "tiquetes_emitidos": 1,
            "ocupacion_promedio_pct": 12.5,
            "viajes_finalizados": 1,
            "viajes_cancelados": 1,
        }
        assert body["alertas_pendientes"] == {
            "documentos_por_vencer": 1,
            "viajes_en_riesgo": 1,
            "pagos_en_revision": 1,
            "reembolsos_en_revision": 1,
        }
    finally:
        fijar_reloj(None)


def test_VR11_resumen_sin_fechas_usa_ultimos_30_dias_colombia(client, crear_usuario):
    ahora = datetime(2026, 12, 5, 3, 0, tzinfo=UTC)  # 2026-12-04 22:00 en Bogotá
    fijar_reloj(lambda: ahora)
    try:
        headers = _headers_rol(crear_usuario, "administrador")
        res = client.get("/api/v1/admin/reportes/resumen", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["fecha_hasta"] == "2026-12-04"
        assert body["fecha_desde"] == "2026-11-04"
    finally:
        fijar_reloj(None)


def test_VR12_reportes_ejecutan_solo_lectura_con_rol_trans_inter_app(client, app_engine, crear_usuario):
    if TEST_DATABASE_URL_APP is None:
        pytest.skip("TEST_DATABASE_URL_APP no configurado en este entorno")

    with Session(app_engine) as ses:
        rol_actual = ses.execute(text("SELECT current_user")).scalar()
        assert rol_actual == "trans_inter_app"

    headers = _headers_rol(crear_usuario, "administrador")
    rango = {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-05"}
    rutas = [
        ("/api/v1/admin/reportes/ventas-por-ruta", rango),
        ("/api/v1/admin/reportes/ocupacion", rango),
        ("/api/v1/admin/reportes/ingresos", rango),
        ("/api/v1/admin/reportes/cancelaciones-reembolsos", rango),
        ("/api/v1/admin/reportes/puntualidad", rango),
        ("/api/v1/admin/alertas/viajes-en-riesgo", {}),
        ("/api/v1/admin/reportes/resumen", rango),
    ]
    for path, params in rutas:
        res = client.get(path, headers=headers, params=params)
        assert res.status_code == 200
