import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.security import create_access_token
from app.models import (
    Cancelacion,
    Compra,
    Pago,
    Reembolso,
)
from tests.factories import (
    crear_bus_con_sillas,
    crear_compra_pagada,
    crear_reserva_activa,
    crear_ruta,
    crear_terminal,
    crear_viaje,
)


def _headers_rol(crear_usuario, rol: str) -> dict[str, str]:
    u = crear_usuario(rol=rol)
    token = create_access_token(u, 30)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("ruta", "params"),
    [
        ("/api/v1/admin/reportes/ventas-por-ruta", {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-05"}),
        ("/api/v1/admin/reportes/ocupacion", {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-05"}),
        ("/api/v1/admin/reportes/ingresos", {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-05"}),
        ("/api/v1/admin/reportes/cancelaciones-reembolsos", {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-05"}),
        ("/api/v1/admin/reportes/puntualidad", {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-05"}),
        ("/api/v1/admin/reportes/resumen", {}),
    ],
)
def test_RP01_permisos_reportes_solo_administrador(client, crear_usuario, ruta, params):
    assert client.get(ruta, params=params).status_code == 401
    assert client.get(ruta, params=params, headers=_headers_rol(crear_usuario, "pasajero")).status_code == 403
    assert client.get(ruta, params=params, headers=_headers_rol(crear_usuario, "operador")).status_code == 403
    res = client.get(ruta, params=params, headers=_headers_rol(crear_usuario, "administrador"))
    assert res.status_code == 200
    assert res.headers.get("Cache-Control") == "no-store"


@pytest.mark.parametrize(
    "ruta",
    [
        "/api/v1/admin/reportes/ventas-por-ruta",
        "/api/v1/admin/reportes/ocupacion",
        "/api/v1/admin/reportes/ingresos",
        "/api/v1/admin/reportes/cancelaciones-reembolsos",
        "/api/v1/admin/reportes/puntualidad",
        "/api/v1/admin/reportes/resumen",
    ],
)
def test_RP02_rango_invertido_y_mayor_366_dias_retorna_422(client, crear_usuario, ruta):
    headers = _headers_rol(crear_usuario, "administrador")
    res_inv = client.get(
        ruta,
        headers=headers,
        params={"fecha_desde": "2026-12-10", "fecha_hasta": "2026-12-05"},
    )
    assert res_inv.status_code == 422
    assert res_inv.json()["codigo"] == "RANGO_FECHAS_INVALIDO"

    res_largo = client.get(
        ruta,
        headers=headers,
        params={"fecha_desde": "2025-01-01", "fecha_hasta": "2026-01-02"},
    )
    assert res_largo.status_code == 422
    assert res_largo.json()["codigo"] == "RANGO_FECHAS_INVALIDO"


def test_RP03_ventas_por_ruta_agrupa_bogota_filtra_y_pagina(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    t1 = crear_terminal(db, ciudad="Pamplona")
    t2 = crear_terminal(db, ciudad="Cúcuta")
    t3 = crear_terminal(db, ciudad="Bucaramanga")
    ruta_a = crear_ruta(db, origen=t1, destino=t2, precio=Decimal(30000))
    ruta_b = crear_ruta(db, origen=t2, destino=t3, precio=Decimal(45000))
    viaje_a, sillas_a = crear_viaje(db, ruta=ruta_a, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    viaje_b, sillas_b = crear_viaje(db, ruta=ruta_b, salida_programada=datetime(2026, 12, 10, 16, 0, tzinfo=UTC))

    # 2026-12-06T03:00Z = 2026-12-05 22:00 en Colombia
    _, _, tiq_1 = crear_compra_pagada(db, viaje=viaje_a, silla_viaje=sillas_a[0], precio=Decimal(30000))
    tiq_1.creado_en = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)
    _, _, tiq_2 = crear_compra_pagada(db, viaje=viaje_a, silla_viaje=sillas_a[1], precio=Decimal(30000))
    tiq_2.creado_en = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    _, _, tiq_3 = crear_compra_pagada(db, viaje=viaje_b, silla_viaje=sillas_b[0], precio=Decimal(45000))
    tiq_3.creado_en = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ventas-por-ruta",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-06", "pagina": 1, "tamano": 1},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 2
    assert len(body["items"]) == 1
    assert body["totales"] == {"tiquetes_emitidos": 3, "valor_bruto": 105000}

    res_filtro = client.get(
        "/api/v1/admin/reportes/ventas-por-ruta",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-06", "ruta_id": ruta_a.id},
    )
    assert res_filtro.status_code == 200
    data_a = res_filtro.json()
    assert data_a["total"] == 1
    assert data_a["items"][0]["fecha"] == "2026-12-05"
    assert data_a["items"][0]["tiquetes_emitidos"] == 2
    assert data_a["items"][0]["valor_bruto"] == 60000
    assert data_a["totales"] == {"tiquetes_emitidos": 2, "valor_bruto": 60000}


def test_RP04_ventas_por_ruta_excluye_compras_pendiente_expirada_abandonada(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(40000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))

    # Pendiente (reserva activa)
    crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[0])
    # Expirada y abandonada (sin tiquetes emitidos)
    u = crear_usuario()
    ahora = datetime.now(UTC)
    c_exp = Compra(usuario_id=u.id, viaje_id=viaje.id, total=Decimal(40000), estado="expirada", creado_en=ahora)
    c_ab = Compra(usuario_id=u.id, viaje_id=viaje.id, total=Decimal(40000), estado="abandonada", creado_en=ahora)
    db.add_all([c_exp, c_ab])
    db.flush()

    hoy_col = datetime.now(UTC)
    res = client.get(
        "/api/v1/admin/reportes/ventas-por-ruta",
        headers=headers,
        params={
            "fecha_desde": (hoy_col - timedelta(days=1)).date().isoformat(),
            "fecha_hasta": (hoy_col + timedelta(days=1)).date().isoformat(),
            "ruta_id": ruta.id,
        },
    )
    assert res.status_code == 200
    assert res.json()["items"] == []
    assert res.json()["totales"] == {"tiquetes_emitidos": 0, "valor_bruto": 0}


def test_RP05_ocupacion_calcula_capacidad_ocupadas_y_porcentaje(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(50000))
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        salida_programada=datetime(2026, 12, 5, 16, 0, tzinfo=UTC),
    )
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    _, _, tiq2 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])
    viaje.estado = "en_curso"
    viaje.salida_real = viaje.salida_programada
    db.flush()
    viaje.estado = "finalizado"
    viaje.llegada_real = viaje.llegada_estimada
    db.flush()
    tiq2.estado = "no_presentado"
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ocupacion",
        headers=headers,
        params={
            "fecha_desde": "2026-12-05",
            "fecha_hasta": "2026-12-05",
            "ruta_id": ruta.id,
            "estado": "finalizado",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["viaje_id"] == viaje.id
    assert item["capacidad"] == len(sillas)
    assert item["ocupadas"] == 2
    assert item["porcentaje_ocupacion"] == 50.0
    assert body["resumen"]["ocupacion_promedio_pct"] == 50.0


def test_RP06_ocupacion_excluye_tiquetes_cancelados(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(50000))
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        salida_programada=datetime(2026, 12, 5, 16, 0, tzinfo=UTC),
    )
    compra1, _, tiq1 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0])
    compra2, _, tiq2 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1])
    crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[2])

    admin = crear_usuario(rol="administrador")
    sillas[0].estado = "disponible"
    sillas[1].estado = "disponible"
    tiq1.estado = "cancelado"
    compra1.estado = "cancelada"
    tiq2.estado = "cancelado_por_empresa"
    compra2.estado = "cancelada"
    db.add_all(
        [
            Cancelacion(
                tiquete_id=tiq1.id,
                origen="usuario",
                regla_aplicada="estandar",
                solicitada_por_id=admin.id,
                minutos_antelacion=1500,
                porcentaje_reembolso=Decimal(90),
                valor_reembolso=Decimal(45000),
            ),
            Cancelacion(
                tiquete_id=tiq2.id,
                origen="empresa",
                regla_aplicada="cancelacion_viaje",
                solicitada_por_id=admin.id,
                minutos_antelacion=0,
                porcentaje_reembolso=Decimal(100),
                valor_reembolso=Decimal(50000),
            ),
        ]
    )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ocupacion",
        headers=headers,
        params={
            "fecha_desde": "2026-12-05",
            "fecha_hasta": "2026-12-05",
            "ruta_id": ruta.id,
            "estado": "programado",
        },
    )
    assert res.status_code == 200
    item = res.json()["items"][0]
    assert item["ocupadas"] == 1
    assert item["porcentaje_ocupacion"] == 25.0


def test_RP07_ingresos_solo_pagos_aprobados(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(80000))
    bus, _ = crear_bus_con_sillas(db, cantidad_sillas=6)
    viaje, sillas = crear_viaje(
        db,
        ruta=ruta,
        bus=bus,
        salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC),
    )
    fecha = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)

    _, pago_ok, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(80000))
    pago_ok.fecha_pago = fecha
    pago_ok.monto_pasarela = Decimal(80000)

    u = crear_usuario()
    for idx, estado_pago in enumerate(("pendiente", "rechazado", "expirado", "en_revision"), start=1):
        compra, _, _ = crear_reserva_activa(db, viaje=viaje, silla_viaje=sillas[idx], usuario=u)
        db.add(
            Pago(
                compra_id=compra.id,
                referencia_externa=f"NO-{estado_pago}-{uuid.uuid4().hex[:6]}",
                metodo="tarjeta",
                valor=Decimal(80000),
                monto_pasarela=Decimal(80000) if estado_pago != "pendiente" else None,
                estado=estado_pago,
                numero_intento=1,
                creado_en=fecha,
                fecha_expiracion=fecha + timedelta(minutes=15),
                fecha_pago=fecha if estado_pago != "pendiente" else None,
            )
        )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ingresos",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ingresos_brutos"] == 80000
    assert body["reembolsos_aprobados"] == 0
    assert body["ingresos_netos"] == 80000
    assert body["cantidad_pagos_aprobados"] == 1


def test_RP08_ingresos_descuenta_solo_reembolsos_aprobados(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(100000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    fecha = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)

    _, pago1, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(100000))
    pago1.fecha_pago = fecha
    _, pago2, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1], precio=Decimal(100000))
    pago2.fecha_pago = fecha
    _, pago3, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[2], precio=Decimal(100000))
    pago3.fecha_pago = fecha

    db.add_all(
        [
            Reembolso(
                pago_id=pago1.id,
                motivo="monto_inconsistente",
                valor=Decimal(25000),
                estado="aprobado",
                fecha_solicitud=fecha,
                fecha_resolucion=fecha,
            ),
            Reembolso(
                pago_id=pago1.id,
                motivo="monto_inconsistente",
                valor=Decimal(10000),
                estado="pendiente",
            ),
            Reembolso(
                pago_id=pago2.id,
                motivo="monto_inconsistente",
                valor=Decimal(30000),
                estado="fallido",
                fecha_solicitud=fecha,
            ),
            Reembolso(
                pago_id=pago2.id,
                motivo="monto_inconsistente",
                valor=Decimal(20000),
                estado="en_revision",
                fecha_solicitud=fecha,
            ),
            Reembolso(
                pago_id=pago3.id,
                motivo="monto_inconsistente",
                valor=Decimal(40000),
                estado="anulado",
                fecha_solicitud=fecha,
                fecha_resolucion=fecha,
            ),
        ]
    )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ingresos",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ingresos_brutos"] == 300000
    assert body["reembolsos_aprobados"] == 25000
    assert body["ingresos_netos"] == 275000


def test_RP09_reembolso_pago_duplicado_sobre_rechazado_no_resta_pago_legitimo(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(70000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    fecha = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)

    compra, pago_legitimo, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(70000))
    pago_legitimo.fecha_pago = fecha
    db.flush()

    pago_dup = Pago(
        compra_id=compra.id,
        referencia_externa=f"DUP-{uuid.uuid4().hex[:6]}",
        metodo="pse",
        valor=Decimal(70000),
        monto_pasarela=Decimal(70000),
        estado="rechazado",
        numero_intento=2,
        creado_en=fecha,
        fecha_expiracion=fecha + timedelta(minutes=15),
        fecha_pago=fecha,
    )
    db.add(pago_dup)
    db.flush()

    db.add(
        Reembolso(
            pago_id=pago_dup.id,
            motivo="pago_duplicado",
            valor=Decimal(70000),
            estado="aprobado",
            fecha_solicitud=fecha,
            fecha_resolucion=fecha,
        )
    )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ingresos",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ingresos_brutos"] == 70000
    assert body["reembolsos_aprobados"] == 0
    assert body["ingresos_netos"] == 70000


def test_RP10_pago_tardio_aprobado_con_reembolso_aprobado_neto_cero(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(60000))
    viaje, _sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    fecha = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)

    u = crear_usuario()
    compra = Compra(usuario_id=u.id, viaje_id=viaje.id, total=Decimal(60000), estado="abandonada")
    db.add(compra)
    db.flush()

    pago_tardio = Pago(
        compra_id=compra.id,
        referencia_externa=f"TARD-{uuid.uuid4().hex[:6]}",
        metodo="pse",
        valor=Decimal(60000),
        monto_pasarela=Decimal(60000),
        estado="aprobado",
        numero_intento=1,
        creado_en=fecha,
        fecha_expiracion=fecha + timedelta(minutes=15),
        fecha_pago=fecha,
    )
    db.add(pago_tardio)
    db.flush()

    db.add(
        Reembolso(
            pago_id=pago_tardio.id,
            motivo="pago_tardio",
            valor=Decimal(60000),
            estado="aprobado",
            fecha_solicitud=fecha,
            fecha_resolucion=fecha,
        )
    )
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ingresos",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ingresos_brutos"] == 60000
    assert body["reembolsos_aprobados"] == 60000
    assert body["ingresos_netos"] == 0


def test_RP11_ingresos_filtra_ruta_y_metodo_con_desglose_diario(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta1 = crear_ruta(db, precio=Decimal(50000))
    ruta2 = crear_ruta(db, precio=Decimal(90000))
    viaje1, sillas1 = crear_viaje(db, ruta=ruta1, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    viaje2, _sillas2 = crear_viaje(db, ruta=ruta2, salida_programada=datetime(2026, 12, 10, 16, 0, tzinfo=UTC))

    fecha_tarj = datetime(2026, 12, 4, 17, 0, tzinfo=UTC)
    fecha_otra = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)
    u = crear_usuario()

    c_tarj = Compra(usuario_id=u.id, viaje_id=viaje1.id, total=Decimal(50000), estado="pagada", pagada_en=fecha_tarj)
    c_otra = Compra(usuario_id=u.id, viaje_id=viaje2.id, total=Decimal(90000), estado="pagada", pagada_en=fecha_otra)
    db.add_all([c_tarj, c_otra])
    db.flush()

    db.add_all(
        [
            Pago(
                compra_id=c_tarj.id,
                referencia_externa=f"TARJ-{uuid.uuid4().hex[:6]}",
                metodo="tarjeta",
                valor=Decimal(50000),
                monto_pasarela=Decimal(50000),
                estado="aprobado",
                numero_intento=1,
                creado_en=fecha_tarj,
                fecha_expiracion=fecha_tarj + timedelta(minutes=15),
                fecha_pago=fecha_tarj,
            ),
            Pago(
                compra_id=c_otra.id,
                referencia_externa=f"OTRA-{uuid.uuid4().hex[:6]}",
                metodo="tarjeta",
                valor=Decimal(90000),
                monto_pasarela=Decimal(90000),
                estado="aprobado",
                numero_intento=1,
                creado_en=fecha_otra,
                fecha_expiracion=fecha_otra + timedelta(minutes=15),
                fecha_pago=fecha_otra,
            ),
        ]
    )

    _, p_pse, _ = crear_compra_pagada(db, viaje=viaje1, silla_viaje=sillas1[1], precio=Decimal(50000))
    p_pse.fecha_pago = datetime(2026, 12, 5, 17, 0, tzinfo=UTC)
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ingresos",
        headers=headers,
        params={
            "fecha_desde": "2026-12-04",
            "fecha_hasta": "2026-12-05",
            "ruta_id": ruta1.id,
            "metodo": "tarjeta",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["ingresos_netos"] == 50000
    assert body["cantidad_pagos_aprobados"] == 1
    assert body["desglose_diario"] == [
        {
            "fecha": "2026-12-04",
            "ingresos_brutos": 50000,
            "reembolsos_aprobados": 0,
            "ingresos_netos": 50000,
        }
    ]


def test_RP12_ingresos_pago_22h_bogota_agrupa_en_dia_5(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    ruta = crear_ruta(db, precio=Decimal(45000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))

    _, pago, _ = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(45000))
    pago.fecha_pago = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)  # 22:00 del 5 en Bogotá
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/ingresos",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-06", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    desglose = res.json()["desglose_diario"]
    assert len(desglose) == 1
    assert desglose[0]["fecha"] == "2026-12-05"
    assert desglose[0]["ingresos_netos"] == 45000


def test_RP13_y_RP14_cancelaciones_por_origen_regla_y_reembolsos_por_estado_motivo(client, db, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    admin = crear_usuario(rol="administrador")
    ruta = crear_ruta(db, precio=Decimal(100000))
    viaje, sillas = crear_viaje(db, ruta=ruta, salida_programada=datetime(2026, 12, 10, 15, 0, tzinfo=UTC))
    fecha = datetime(2026, 12, 5, 16, 0, tzinfo=UTC)

    c1, p1, t1 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[0], precio=Decimal(100000))
    c2, p2, t2 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[1], precio=Decimal(100000))
    c3, p3, t3 = crear_compra_pagada(db, viaje=viaje, silla_viaje=sillas[2], precio=Decimal(100000))
    for p in (p1, p2, p3):
        p.fecha_pago = fecha
    for s in (sillas[0], sillas[1], sillas[2]):
        s.estado = "disponible"
    for c in (c1, c2, c3):
        c.estado = "cancelada"
    t1.estado = "cancelado"
    t2.estado = "cancelado"
    t3.estado = "cancelado_por_empresa"

    can1 = Cancelacion(
        tiquete_id=t1.id,
        origen="usuario",
        regla_aplicada="estandar",
        solicitada_por_id=admin.id,
        minutos_antelacion=1500,
        porcentaje_reembolso=Decimal(90),
        valor_reembolso=Decimal(90000),
        creado_en=fecha,
    )
    can2 = Cancelacion(
        tiquete_id=t2.id,
        origen="usuario",
        regla_aplicada="reprogramacion",
        solicitada_por_id=admin.id,
        minutos_antelacion=180,
        porcentaje_reembolso=Decimal(100),
        valor_reembolso=Decimal(100000),
        creado_en=fecha,
    )
    can3 = Cancelacion(
        tiquete_id=t3.id,
        origen="empresa",
        regla_aplicada="cancelacion_viaje",
        solicitada_por_id=admin.id,
        minutos_antelacion=0,
        porcentaje_reembolso=Decimal(100),
        valor_reembolso=Decimal(100000),
        creado_en=fecha,
    )
    db.add_all([can1, can2, can3])
    db.flush()

    r1 = Reembolso(
        pago_id=p1.id,
        cancelacion_id=can1.id,
        motivo="cancelacion_usuario",
        valor=Decimal(90000),
        estado="aprobado",
        fecha_solicitud=fecha,
        fecha_resolucion=fecha,
        creado_en=fecha,
    )
    r2 = Reembolso(
        pago_id=p2.id,
        cancelacion_id=can2.id,
        motivo="cancelacion_usuario",
        valor=Decimal(100000),
        estado="en_revision",
        fecha_solicitud=fecha,
        creado_en=fecha,
    )
    r3 = Reembolso(
        pago_id=p3.id,
        cancelacion_id=can3.id,
        motivo="cancelacion_empresa",
        valor=Decimal(100000),
        estado="pendiente",
        creado_en=fecha,
    )
    db.add_all([r1, r2, r3])
    db.flush()

    res = client.get(
        "/api/v1/admin/reportes/cancelaciones-reembolsos",
        headers=headers,
        params={"fecha_desde": "2026-12-05", "fecha_hasta": "2026-12-05", "ruta_id": ruta.id},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total_cancelaciones"] == 3
    assert body["monto_total_cancelaciones"] == 290000
    assert body["total_reembolsos"] == 3
    assert body["monto_total_reembolsos"] == 290000

    canc_map = {
        (g["origen"], g["regla_aplicada"]): (g["cantidad"], g["monto_total"])
        for g in body["cancelaciones_por_origen_regla"]
    }
    assert canc_map == {
        ("usuario", "estandar"): (1, 90000),
        ("usuario", "reprogramacion"): (1, 100000),
        ("empresa", "cancelacion_viaje"): (1, 100000),
    }

    reemb_map = {
        (g["estado"], g["motivo"]): (g["cantidad"], g["monto_total"])
        for g in body["reembolsos_por_estado_motivo"]
    }
    assert reemb_map == {
        ("aprobado", "cancelacion_usuario"): (1, 90000),
        ("en_revision", "cancelacion_usuario"): (1, 100000),
        ("pendiente", "cancelacion_empresa"): (1, 100000),
    }


def test_RP15_y_RP16_rango_vacio_y_ruta_inexistente_devuelven_ceros(client, crear_usuario):
    headers = _headers_rol(crear_usuario, "administrador")
    params_vacios = {"fecha_desde": "2020-01-01", "fecha_hasta": "2020-01-05"}
    params_ruta_inex = {"fecha_desde": "2026-12-01", "fecha_hasta": "2026-12-05", "ruta_id": 9999999}

    for params in (params_vacios, params_ruta_inex):
        r_ventas = client.get("/api/v1/admin/reportes/ventas-por-ruta", headers=headers, params=params)
        assert r_ventas.status_code == 200
        assert r_ventas.json()["items"] == []
        assert r_ventas.json()["totales"] == {"tiquetes_emitidos": 0, "valor_bruto": 0}

        r_ocup = client.get("/api/v1/admin/reportes/ocupacion", headers=headers, params=params)
        assert r_ocup.status_code == 200
        assert r_ocup.json()["items"] == []
        assert r_ocup.json()["resumen"] == {
            "total_viajes": 0,
            "capacidad_total": 0,
            "ocupadas_total": 0,
            "ocupacion_promedio_pct": 0.0,
        }

        r_ing = client.get("/api/v1/admin/reportes/ingresos", headers=headers, params=params)
        assert r_ing.status_code == 200
        assert r_ing.json()["ingresos_netos"] == 0
        assert r_ing.json()["desglose_diario"] == []

        r_can = client.get("/api/v1/admin/reportes/cancelaciones-reembolsos", headers=headers, params=params)
        assert r_can.status_code == 200
        assert r_can.json()["total_cancelaciones"] == 0
        assert r_can.json()["cancelaciones_por_origen_regla"] == []
        assert r_can.json()["reembolsos_por_estado_motivo"] == []

        r_punt = client.get("/api/v1/admin/reportes/puntualidad", headers=headers, params=params)
        assert r_punt.status_code == 200
        assert r_punt.json()["total_viajes"] == 0
        assert r_punt.json()["retraso_promedio_min"] == 0.0
