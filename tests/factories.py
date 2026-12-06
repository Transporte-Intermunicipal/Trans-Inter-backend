import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import (
    Bus,
    Compra,
    Conductor,
    DetalleReserva,
    DocumentoBus,
    Pago,
    ParadaRuta,
    PoliticaReembolso,
    Reserva,
    Ruta,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Usuario,
    Viaje,
)
from app.utils.fechas import hoy_bogota


def _uid(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


def crear_usuario_directo(db: Session, **datos) -> Usuario:
    ident = _uid()
    valores = {
        "nombre": "Usuario Fabrica",
        "tipo_documento": "CC",
        "numero_documento": ident.upper(),
        "correo": f"{ident}@example.com",
        "telefono": "3001234567",
        "password_hash": hash_password("ClaveSegura123"),
        "rol": "pasajero",
        "estado": "activo",
        "intentos_fallidos": 0,
        "bloqueado_hasta": None,
        "ultimo_login_en": None,
        "terminos_aceptados_en": datetime.now(UTC),
    }
    valores.update(datos)
    usuario = Usuario(**valores)
    db.add(usuario)
    db.flush()
    return usuario


def crear_terminal(db: Session, **datos) -> Terminal:
    ident = _uid()
    valores = {
        "nombre": f"Terminal {ident}",
        "ciudad": f"Ciudad {ident}",
        "departamento": "Norte de Santander",
        "direccion": "Calle 1 # 2-3",
        "estado": "activa",
    }
    valores.update(datos)
    terminal = Terminal(**valores)
    db.add(terminal)
    db.flush()
    return terminal


def crear_ruta(
    db: Session,
    origen: Terminal | None = None,
    destino: Terminal | None = None,
    **datos,
) -> Ruta:
    if origen is None:
        origen = crear_terminal(db)
    if destino is None:
        destino = crear_terminal(db)
    valores = {
        "terminal_origen_id": origen.id,
        "terminal_destino_id": destino.id,
        "distancia_km": Decimal("120.50"),
        "duracion_estimada_min": 180,
        "precio": Decimal(50000),
        "estado": "activa",
    }
    valores.update(datos)
    ruta = Ruta(**valores)
    db.add(ruta)
    db.flush()
    return ruta


def crear_parada(db: Session, ruta: Ruta, **datos) -> ParadaRuta:
    valores = {
        "ruta_id": ruta.id,
        "orden": 1,
        "tipo": "descanso",
        "nombre": f"Parada {_uid()}",
        "terminal_id": None,
        "minutos_desde_origen": 60,
    }
    valores.update(datos)
    parada = ParadaRuta(**valores)
    db.add(parada)
    db.flush()
    return parada


def crear_bus_con_sillas(
    db: Session,
    terminal_actual: Terminal | None = None,
    cantidad_sillas: int = 4,
    **datos,
) -> tuple[Bus, list[Silla]]:
    if terminal_actual is None:
        terminal_actual = crear_terminal(db)
    placa = _uid("BUS")[:6].upper()
    valores = {
        "placa": placa,
        "modelo": "Marcopolo G7",
        "terminal_actual_id": terminal_actual.id,
        "estado": "activo",
    }
    valores.update(datos)
    bus = Bus(**valores)
    db.add(bus)
    db.flush()

    sillas: list[Silla] = []
    for num in range(1, cantidad_sillas + 1):
        silla = Silla(bus_id=bus.id, numero=str(num), tipo="estandar")
        db.add(silla)
        sillas.append(silla)
    db.flush()
    return bus, sillas


def crear_conductor(db: Session, **datos) -> Conductor:
    ident = _uid().upper()
    valores = {
        "tipo_documento": "CC",
        "numero_documento": ident,
        "nombre": f"Conductor {ident}",
        "telefono": "3112223344",
        "numero_licencia": f"LIC{ident}",
        "categoria_licencia": "C2",
        "vencimiento_licencia": hoy_bogota() + timedelta(days=365),
        "estado": "activo",
    }
    valores.update(datos)
    conductor = Conductor(**valores)
    db.add(conductor)
    db.flush()
    return conductor


def crear_documento_bus(
    db: Session,
    bus: Bus | None = None,
    **datos,
) -> DocumentoBus:
    if bus is None:
        bus, _ = crear_bus_con_sillas(db)
    ident = _uid().upper()
    valores = {
        "bus_id": bus.id,
        "tipo": "soat",
        "numero": f"DOC-{ident}",
        "fecha_vencimiento": hoy_bogota() + timedelta(days=180),
    }
    valores.update(datos)
    doc = DocumentoBus(**valores)
    db.add(doc)
    db.flush()
    return doc


def crear_bus_apto(
    db: Session,
    terminal_actual: Terminal | None = None,
    capacidad: int = 4,
    dias_vigencia: int = 365,
    **datos_bus,
) -> tuple[Bus, list[Silla]]:
    """Crea un bus activo con sillas y sus 3 documentos vigentes."""
    bus, sillas = crear_bus_con_sillas(
        db,
        terminal_actual=terminal_actual,
        cantidad_sillas=capacidad,
        **datos_bus,
    )
    venc = hoy_bogota() + timedelta(days=dias_vigencia)
    for tipo in ("soat", "revision_tecnomecanica", "tarjeta_operacion"):
        crear_documento_bus(db, bus=bus, tipo=tipo, fecha_vencimiento=venc)
    return bus, sillas


def crear_viaje(
    db: Session,
    ruta: Ruta | None = None,
    bus: Bus | None = None,
    conductor: Conductor | None = None,
    creado_por: Usuario | None = None,
    **datos,
) -> tuple[Viaje, list[SillaViaje]]:
    if ruta is None:
        ruta = crear_ruta(db)
    if bus is None:
        origen = db.get(Terminal, ruta.terminal_origen_id)
        bus, _ = crear_bus_con_sillas(db, terminal_actual=origen)
    if conductor is None:
        conductor = crear_conductor(db)
    if creado_por is None:
        creado_por = crear_usuario_directo(db, rol="administrador")

    ahora = datetime.now(UTC)
    salida = datos.pop("salida_programada", ahora + timedelta(days=2))
    llegada = datos.pop(
        "llegada_estimada",
        salida + timedelta(minutes=ruta.duracion_estimada_min),
    )
    bloqueo = datos.pop("bloqueo_hasta", llegada + timedelta(minutes=30))

    valores = {
        "ruta_id": ruta.id,
        "bus_id": bus.id,
        "conductor_id": conductor.id,
        "salida_programada": salida,
        "llegada_estimada": llegada,
        "bloqueo_hasta": bloqueo,
        "estado": "programado",
        "creado_por_id": creado_por.id,
    }
    valores.update(datos)
    viaje = Viaje(**valores)
    db.add(viaje)
    db.flush()

    sillas_bus = list(db.scalars(select(Silla).where(Silla.bus_id == bus.id).order_by(Silla.id)))
    sillas_viaje: list[SillaViaje] = []
    for silla in sillas_bus:
        sv = SillaViaje(viaje_id=viaje.id, silla_id=silla.id, estado="disponible")
        db.add(sv)
        sillas_viaje.append(sv)
    db.flush()
    return viaje, sillas_viaje


def crear_reserva_activa(
    db: Session,
    viaje: Viaje,
    silla_viaje: SillaViaje,
    usuario: Usuario | None = None,
    precio: Decimal | None = None,
    fecha_expiracion: datetime | None = None,
) -> tuple[Compra, Reserva, DetalleReserva]:
    if usuario is None:
        usuario = crear_usuario_directo(db)
    if precio is None:
        ruta = db.get(Ruta, viaje.ruta_id)
        precio = ruta.precio

    ahora = datetime.now(UTC)
    compra = Compra(
        usuario_id=usuario.id,
        viaje_id=viaje.id,
        total=precio,
        estado="pendiente",
    )
    db.add(compra)
    db.flush()

    reserva = Reserva(
        compra_id=compra.id,
        fecha_expiracion=fecha_expiracion or (ahora + timedelta(minutes=10)),
        estado="activa",
    )
    db.add(reserva)
    db.flush()

    silla_viaje.estado = "reservada"
    detalle = DetalleReserva(
        reserva_id=reserva.id,
        silla_viaje_id=silla_viaje.id,
        pasajero_nombre="Pasajero Reserva",
        pasajero_tipo_documento="CC",
        pasajero_numero_documento=_uid().upper(),
        precio=precio,
        activo=True,
    )
    db.add(detalle)
    db.flush()
    return compra, reserva, detalle


def crear_compra_pagada(
    db: Session,
    viaje: Viaje,
    silla_viaje: SillaViaje,
    usuario: Usuario | None = None,
    precio: Decimal | None = None,
) -> tuple[Compra, Pago, Tiquete]:
    if usuario is None:
        usuario = crear_usuario_directo(db)
    if precio is None:
        ruta = db.get(Ruta, viaje.ruta_id)
        precio = ruta.precio

    ahora = datetime.now(UTC)
    compra = Compra(
        usuario_id=usuario.id,
        viaje_id=viaje.id,
        total=precio,
        estado="pagada",
        pagada_en=ahora,
    )
    db.add(compra)
    db.flush()

    reserva = Reserva(
        compra_id=compra.id,
        fecha_expiracion=ahora + timedelta(minutes=10),
        estado="confirmada",
        cerrada_en=ahora,
    )
    db.add(reserva)
    db.flush()

    silla_viaje.estado = "reservada"
    db.flush()
    silla_viaje.estado = "ocupada"
    detalle = DetalleReserva(
        reserva_id=reserva.id,
        silla_viaje_id=silla_viaje.id,
        pasajero_nombre="Pasajero Pagado",
        pasajero_tipo_documento="CC",
        pasajero_numero_documento=_uid().upper(),
        precio=precio,
        activo=False,
    )
    db.add(detalle)

    pago = Pago(
        compra_id=compra.id,
        referencia_externa=f"REF-{_uid()}",
        metodo="pse",
        valor=precio,
        monto_pasarela=precio,
        estado="aprobado",
        numero_intento=1,
        fecha_expiracion=ahora + timedelta(minutes=15),
        fecha_pago=ahora,
    )
    db.add(pago)

    tiquete = Tiquete(
        compra_id=compra.id,
        viaje_id=viaje.id,
        silla_viaje_id=silla_viaje.id,
        codigo=f"TIQ-{_uid().upper()}",
        pasajero_nombre="Pasajero Pagado",
        pasajero_tipo_documento="CC",
        pasajero_numero_documento=_uid().upper(),
        precio=precio,
        estado="emitido",
    )
    db.add(tiquete)
    db.flush()
    return compra, pago, tiquete


def crear_politica_reembolso(
    db: Session,
    rangos: list[tuple[int, Decimal | int]] | None = None,
    *,
    vigente_desde: datetime | None = None,
    vigente_hasta: datetime | None = None,
) -> list[PoliticaReembolso]:
    """Inserta rangos de política de reembolso en la sesión actual."""
    if rangos is None:
        rangos = [(1440, 90), (120, 50), (0, 0)]
    marca = vigente_desde or datetime.now(UTC)
    filas = [
        PoliticaReembolso(
            minutos_minimos=minutos,
            porcentaje=Decimal(porcentaje),
            vigente_desde=marca,
            vigente_hasta=vigente_hasta,
        )
        for minutos, porcentaje in rangos
    ]
    db.add_all(filas)
    db.flush()
    return filas
