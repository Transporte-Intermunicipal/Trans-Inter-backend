"""Semilla de demostracion idempotente con flota, rutas, viajes y trafico realista.

Uso:
    python -m bd.seed_demo

Prerrequisito: haber ejecutado migraciones (alembic upgrade head). Ejecuta
automaticamente la semilla base (`bd.seed.run_seed`) si faltan parametros o
terminales iniciales, y luego puebla el catalogo completo, flota, documentos,
viajes pasados/en curso/programados/cancelados, compras, reservas activas,
pagos, tiquetes, cancelaciones, reembolsos, notificaciones y auditoria.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pwdlib import PasswordHash
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import (
    Auditoria,
    Bus,
    Cancelacion,
    Compra,
    Conductor,
    DetalleReserva,
    DocumentoBus,
    Notificacion,
    Pago,
    ParadaRuta,
    Reembolso,
    ReprogramacionViaje,
    Reserva,
    Ruta,
    Sesion,
    Silla,
    SillaViaje,
    Terminal,
    Tiquete,
    Usuario,
    Viaje,
)
from bd.seed import SeedSettings
from bd.seed import run_seed as run_base_seed

SENTINEL_PLACA = "VLA-101"
DEMO_PASSWORD_PLAIN = "ViaDemo2026!"

TERMINALES_EXTRA = [
    {
        "nombre": "Terminal de Transportes de Cartagena",
        "ciudad": "Cartagena",
        "departamento": "Bolivar",
        "direccion": "Diagonal 56 # 80-120",
        "estado": "activa",
    },
    {
        "nombre": "Terminal de Transportes de Pereira",
        "ciudad": "Pereira",
        "departamento": "Risaralda",
        "direccion": "Calle 17 # 23-157",
        "estado": "activa",
    },
    {
        "nombre": "Terminal de Transportes de Santa Marta",
        "ciudad": "Santa Marta",
        "departamento": "Magdalena",
        "direccion": "Calle 41 # 31-17",
        "estado": "activa",
    },
    {
        "nombre": "Terminal de Transportes de Tunja",
        "ciudad": "Tunja",
        "departamento": "Boyaca",
        "direccion": "Carrera 7 # 16-40",
        "estado": "activa",
    },
]

USUARIOS_DEMO = [
    # Operadores
    ("CC", "1010000101", "Andres Felipe Morales", "operador.salitre@transinter.com", "3104458801", "operador", "activo"),
    ("CC", "1010000102", "Valentina Ospina Rojas", "operador.medellin@transinter.com", "3112209944", "operador", "activo"),
    # Pasajeros frecuentes
    ("CC", "1020780101", "Laura Camila Gomez", "laura.gomez@demo.transinter.com", "3125540011", "pasajero", "activo"),
    ("CC", "1020780102", "Carlos Eduardo Mendez", "carlos.mendez@demo.transinter.com", "3146610022", "pasajero", "activo"),
    ("CC", "1020780103", "Sofia Alejandra Ramirez", "sofia.ramirez@demo.transinter.com", "3157720033", "pasajero", "activo"),
    ("CC", "1020780104", "Juan Sebastian Torres", "juan.torres@demo.transinter.com", "3168830044", "pasajero", "activo"),
    ("CE", "45001201", "Mariana Isabel Delgado", "mariana.delgado@demo.transinter.com", "3179940055", "pasajero", "activo"),
    ("CC", "1020780106", "Daniel Alejandro Ruiz", "daniel.ruiz@demo.transinter.com", "3181150066", "pasajero", "activo"),
    ("CC", "1020780107", "Paula Andrea Castro", "paula.castro@demo.transinter.com", "3192260077", "pasajero", "activo"),
    ("PAS", "CO9845120", "Diego Fernando Navarro", "diego.navarro@demo.transinter.com", "3203370088", "pasajero", "activo"),
    ("CC", "1020780109", "Camila Victoria Herrera", "camila.herrera@demo.transinter.com", "3214480099", "pasajero", "activo"),
    ("CC", "1020780110", "Mateo Nicolas Vargas", "mateo.vargas@demo.transinter.com", "3225590100", "pasajero", "activo"),
    ("CC", "1020780111", "Juliana Marcela Pardo", "juliana.pardo@demo.transinter.com", "3006610111", "pasajero", "activo"),
    ("CC", "1020780112", "Santiago Esteban Quintero", "santiago.quintero@demo.transinter.com", "3017720122", "pasajero", "pendiente_verificacion"),
]

# Pool extra de pasajeros acompanantes para llenar viajes sin violar uq_tiquete_documento_viaje_vigente
ACOMPANANTES = [
    ("CC", "80112201", "Lucia Fernanda Diaz"),
    ("CC", "80112202", "Gabriel Antonio Silva"),
    ("TI", "1098445501", "Tomas David Gomez"),
    ("CC", "80112204", "Natalia Patricia Leon"),
    ("CC", "80112205", "Esteban Mauricio Rojas"),
    ("CE", "55019201", "Elena Sofia Ortiz"),
    ("CC", "80112207", "Felipe Andres Cardenas"),
    ("CC", "80112208", "Diana Carolina Mejia"),
    ("RC", "1150998801", "Emiliano Mendez Gomez"),
    ("CC", "80112210", "Sergio Ivan Montoya"),
    ("CC", "80112211", "Isabela Cristina Velez"),
    ("PAS", "AR7721902", "Federico Agustin Suarez"),
    ("CC", "80112213", "Valeria Lucia Acosta"),
    ("CC", "80112214", "Miguel Angel Guerrero"),
    ("CC", "80112215", "Tatiana Andrea Benitez"),
    ("CC", "80112216", "Oscar Javier Pineda"),
    ("CC", "80112217", "Manuela Ortiz Salazar"),
    ("CC", "80112218", "Ricardo Alfonso Cabrera"),
    ("CC", "80112219", "Adriana Paola Moreno"),
    ("CC", "80112220", "Camilo Ernesto Zapata"),
    ("CC", "80112221", "Karen Lorena Rincon"),
    ("CC", "80112222", "Julian David Arias"),
    ("CC", "80112223", "Monica Liliana Bravo"),
    ("CC", "80112224", "Ivan Dario Escobar"),
    ("CC", "80112225", "Salome Ramirez Perez"),
    ("CC", "80112226", "Brayan Steven Lopez"),
    ("CC", "80112227", "Sara Valentina Munoz"),
    ("CC", "80112228", "Cristian Camilo Parra"),
    ("CC", "80112229", "Angie Katherine Gil"),
    ("CC", "80112230", "Mauricio Alejandro Cortes"),
]

BUSES_DEMO = [
    ("VLA-101", "Marcopolo Paradiso G8 1200", ("Bogota", "Terminal de Transporte Salitre"), "activo", 40, 8),
    ("VLA-102", "Busscar Vissta Buss DD", ("Bogota", "Terminal de Transporte Salitre"), "activo", 40, 95),
    ("VLA-103", "Volvo 9800 Express", ("Medellin", "Terminal del Norte"), "activo", 36, 14),
    ("VLA-104", "Scania Irizar i6s", ("Medellin", "Terminal del Sur"), "activo", 36, 120),
    ("VLA-105", "Mercedes-Benz O500 RSD", ("Cali", "Terminal de Transportes de Cali"), "activo", 36, 150),
    ("VLA-106", "Marcopolo Viaggio 1050", ("Bucaramanga", "Terminal de Transportes de Bucaramanga"), "activo", 32, 22),
    ("VLA-107", "Scania Touring Executive", ("Barranquilla", "Terminal Metropolitana de Transportes"), "activo", 40, 180),
    ("VLA-108", "Busscar El Buss 340", ("Cartagena", "Terminal de Transportes de Cartagena"), "activo", 32, 210),
    ("VLA-109", "Irizar New Century", ("Pereira", "Terminal de Transportes de Pereira"), "activo", 36, 175),
    ("VLA-110", "Marcopolo Paradiso 1350", ("Bogota", "Terminal de Transporte Salitre"), "activo", 40, 240),
    ("VLA-111", "Volvo B11R Executive", ("Bogota", "Terminal de Transporte Salitre"), "mantenimiento", 36, 160),
    ("VLA-112", "Hino AK8 Intermunicipal", ("Tunja", "Terminal de Transportes de Tunja"), "inactivo", 32, 60),
]

CONDUCTORES_DEMO = [
    ("CC", "79401001", "Jorge Enrique Salcedo", "3102001001", "LIC-BOG-9001", "C3", 280, "activo"),
    ("CC", "79401002", "Luis Alberto Pinzon", "3102001002", "LIC-BOG-9002", "C3", 9, "activo"),
    ("CC", "71202003", "Nelson Dario Aristizabal", "3102001003", "LIC-MED-9003", "C3", 310, "activo"),
    ("CC", "71202004", "Fabio Alonso Giraldo", "3102001004", "LIC-MED-9004", "C2", 18, "activo"),
    ("CC", "94303005", "Hector Fabio Caicedo", "3102001005", "LIC-CAL-9005", "C3", 250, "activo"),
    ("CC", "91404006", "Oscar Mauricio Rueda", "3102001006", "LIC-BUC-9006", "C2", 190, "activo"),
    ("CC", "72505007", "Rafael Eduardo Barraza", "3102001007", "LIC-BAQ-9007", "C3", 220, "activo"),
    ("CC", "73606008", "Gustavo Adolfo Martelo", "3102001008", "LIC-CTG-9008", "C2", 165, "activo"),
    ("CC", "10887009", "Wilson Javier Loaiza", "3102001009", "LIC-PEI-9009", "C3", 340, "activo"),
    ("CC", "79401010", "Edgar Hernan Cifuentes", "3102001010", "LIC-BOG-9010", "C3", 295, "activo"),
    ("CC", "79401011", "Jhon Fredy Santamaria", "3102001011", "LIC-TUN-9011", "C2", 260, "activo"),
    ("CC", "71202012", "Alvaro Jose Restrepo", "3102001012", "LIC-MED-9012", "C2", 120, "suspendido"),
]

# (key, origen, destino, distancia_km, duracion_min, precio_cop, paradas[(tipo, nombre, min_desde_origen, terminal_ciudad_opt)])
RUTAS_DEMO = [
    (
        "BOG-MED",
        ("Bogota", "Terminal de Transporte Salitre"),
        ("Medellin", "Terminal del Norte"),
        415.5,
        540,
        98000,
        [
            ("descanso", "Parador La Vega - Villeta", 110, None),
            ("planilla", "Estacion Puerto Triunfo", 285, None),
            ("descanso", "Parador Marinilla", 475, None),
        ],
    ),
    (
        "MED-BOG",
        ("Medellin", "Terminal del Norte"),
        ("Bogota", "Terminal de Transporte Salitre"),
        415.5,
        540,
        98000,
        [
            ("planilla", "Control Santuario", 65, None),
            ("descanso", "Parador Doradal", 220, None),
            ("descanso", "Parador Honda", 355, None),
        ],
    ),
    (
        "BOG-CAL",
        ("Bogota", "Terminal de Transporte Salitre"),
        ("Cali", "Terminal de Transportes de Cali"),
        460.0,
        600,
        112000,
        [
            ("planilla", "Terminal Satelite Ibague", 240, None),
            ("descanso", "Alto de La Linea - Cajamarca", 325, None),
            ("planilla", "Parador Buga", 520, None),
        ],
    ),
    (
        "CAL-BOG",
        ("Cali", "Terminal de Transportes de Cali"),
        ("Bogota", "Terminal de Transporte Salitre"),
        460.0,
        600,
        112000,
        [
            ("planilla", "Planilla Palmira - Buga", 70, None),
            ("descanso", "Parador Calarca", 230, None),
            ("descanso", "Parador Melgar", 465, None),
        ],
    ),
    (
        "BOG-BUC",
        ("Bogota", "Terminal de Transporte Salitre"),
        ("Bucaramanga", "Terminal de Transportes de Bucaramanga"),
        398.0,
        510,
        94000,
        [
            ("planilla", "Terminal de Tunja", 150, ("Tunja", "Terminal de Transportes de Tunja")),
            ("descanso", "Parador Barbosa", 280, None),
            ("descanso", "Parador San Gil", 395, None),
        ],
    ),
    (
        "BUC-BOG",
        ("Bucaramanga", "Terminal de Transportes de Bucaramanga"),
        ("Bogota", "Terminal de Transporte Salitre"),
        398.0,
        510,
        94000,
        [
            ("descanso", "Parador Socorro", 130, None),
            ("planilla", "Terminal de Tunja", 345, ("Tunja", "Terminal de Transportes de Tunja")),
        ],
    ),
    (
        "MED-CAL",
        ("Medellin", "Terminal del Sur"),
        ("Cali", "Terminal de Transportes de Cali"),
        418.0,
        520,
        105000,
        [
            ("descanso", "Parador La Pintada", 120, None),
            ("planilla", "Terminal de Pereira", 275, ("Pereira", "Terminal de Transportes de Pereira")),
            ("descanso", "Parador Tulua", 410, None),
        ],
    ),
    (
        "CAL-MED",
        ("Cali", "Terminal de Transportes de Cali"),
        ("Medellin", "Terminal del Sur"),
        418.0,
        520,
        105000,
        [
            ("planilla", "Planilla Buga", 75, None),
            ("planilla", "Terminal de Pereira", 240, ("Pereira", "Terminal de Transportes de Pereira")),
            ("descanso", "Parador La Pintada", 395, None),
        ],
    ),
    (
        "MED-CTG",
        ("Medellin", "Terminal del Norte"),
        ("Cartagena", "Terminal de Transportes de Cartagena"),
        645.0,
        780,
        148000,
        [
            ("descanso", "Parador Caucasia", 315, None),
            ("planilla", "Planilla Sincelejo", 545, None),
        ],
    ),
    (
        "CTG-MED",
        ("Cartagena", "Terminal de Transportes de Cartagena"),
        ("Medellin", "Terminal del Norte"),
        645.0,
        780,
        148000,
        [
            ("planilla", "Planilla Sincelejo", 215, None),
            ("descanso", "Parador Caucasia", 470, None),
        ],
    ),
    (
        "BOG-PEI",
        ("Bogota", "Terminal de Transporte Salitre"),
        ("Pereira", "Terminal de Transportes de Pereira"),
        325.0,
        450,
        84000,
        [
            ("descanso", "Parador Honda", 185, None),
            ("planilla", "Control Letras - Manizales", 355, None),
        ],
    ),
    (
        "BOG-TUN",
        ("Bogota", "Terminal de Transporte Salitre"),
        ("Tunja", "Terminal de Transportes de Tunja"),
        142.0,
        165,
        42000,
        [
            ("descanso", "Parador Ventaquemada", 120, None),
        ],
    ),
    (
        "BAQ-CTG",
        ("Barranquilla", "Terminal Metropolitana de Transportes"),
        ("Cartagena", "Terminal de Transportes de Cartagena"),
        125.0,
        150,
        38000,
        [
            ("descanso", "Parador Lomita Arena", 75, None),
        ],
    ),
    (
        "BAQ-SMA",
        ("Barranquilla", "Terminal Metropolitana de Transportes"),
        ("Santa Marta", "Terminal de Transportes de Santa Marta"),
        98.0,
        120,
        32000,
        [
            ("planilla", "Peaje Cienaga", 75, None),
        ],
    ),
]


def _sha256(text_val: str) -> str:
    return hashlib.sha256(text_val.encode("utf-8")).hexdigest()


def run_demo_seed() -> None:
    # Asegurar que parametros, politica de reembolso, admin y terminales base existan.
    run_base_seed()

    settings = SeedSettings()
    engine = create_engine(settings.DATABASE_URL, future=True)

    with engine.connect() as check_conn:
        ya_cargado = check_conn.execute(
            select(Bus.id).where(Bus.placa == SENTINEL_PLACA)
        ).first()
    if ya_cargado is not None:
        _imprimir_resumen(engine, ya_existia=True)
        return

    ahora = datetime.now(UTC).replace(second=0, microsecond=0)
    hoy = ahora.date()
    hasher = PasswordHash.recommended()
    demo_pw_hash = hasher.hash(DEMO_PASSWORD_PLAIN)

    with Session(engine) as db, db.begin():
        db.execute(text("SET TIME ZONE 'UTC'"))

        # 1. Terminales adicionales
        db.execute(
            pg_insert(Terminal)
            .values(TERMINALES_EXTRA)
            .on_conflict_do_nothing(index_elements=["ciudad", "nombre"])
        )
        terminales_rows = db.scalars(select(Terminal)).all()
        terminales: dict[tuple[str, str], Terminal] = {
            (t.ciudad, t.nombre): t for t in terminales_rows
        }

        # 2. Usuarios demo (operadores + pasajeros) y sesiones
        admin = db.scalar(
            select(Usuario)
            .where(Usuario.rol == "administrador", Usuario.estado == "activo")
            .order_by(Usuario.id.asc())
        )
        if admin is None:
            raise RuntimeError("No existe un usuario administrador activo.")

        for tipo_doc, num_doc, nombre, correo, tel, rol, estado in USUARIOS_DEMO:
            db.execute(
                pg_insert(Usuario)
                .values(
                    tipo_documento=tipo_doc,
                    numero_documento=num_doc,
                    nombre=nombre,
                    correo=correo.lower(),
                    telefono=tel,
                    password_hash=demo_pw_hash,
                    rol=rol,
                    estado=estado,
                    ultimo_login_en=ahora - timedelta(hours=3) if estado == "activo" else None,
                    terminos_aceptados_en=ahora - timedelta(days=20),
                )
                .on_conflict_do_nothing()
            )

        usuarios_all = db.scalars(select(Usuario).order_by(Usuario.id.asc())).all()
        operadores = [u for u in usuarios_all if u.rol == "operador" and u.estado == "activo"]
        pasajeros = [u for u in usuarios_all if u.rol == "pasajero" and u.estado == "activo"]
        operador_principal = operadores[0] if operadores else admin

        for idx, usr in enumerate([admin, *operadores, *pasajeros[:4]]):
            db.add(
                Sesion(
                    usuario_id=usr.id,
                    refresh_token_hash=_sha256(f"demo-session-{usr.id}-{idx}"),
                    expira_en=ahora + timedelta(days=7),
                    revocada_en=None if idx < 5 else ahora - timedelta(hours=2),
                    ip=f"190.24.10.{20 + idx}",
                )
            )

        # 3. Rutas + paradas
        rutas_by_key: dict[str, Ruta] = {}
        for key, orig_k, dest_k, dist_km, dur_min, precio, paradas in RUTAS_DEMO:
            orig_t = terminales[orig_k]
            dest_t = terminales[dest_k]
            ruta_obj = Ruta(
                terminal_origen_id=orig_t.id,
                terminal_destino_id=dest_t.id,
                distancia_km=Decimal(str(dist_km)),
                duracion_estimada_min=dur_min,
                precio=Decimal(str(precio)),
                estado="activa",
            )
            db.add(ruta_obj)
            db.flush()
            rutas_by_key[key] = ruta_obj

            for orden, (p_tipo, p_nombre, p_min, p_term_key) in enumerate(paradas, start=1):
                p_term_id = terminales[p_term_key].id if p_term_key else None
                db.add(
                    ParadaRuta(
                        ruta_id=ruta_obj.id,
                        orden=orden,
                        tipo=p_tipo,
                        nombre=p_nombre,
                        terminal_id=p_term_id,
                        minutos_desde_origen=p_min,
                    )
                )

        # 4. Buses + sillas + documentos_bus
        buses_by_placa: dict[str, Bus] = {}
        sillas_by_bus: dict[int, list[Silla]] = {}
        for placa, modelo, term_key, estado, capacidad, soat_dias in BUSES_DEMO:
            bus_obj = Bus(
                placa=placa,
                modelo=modelo,
                terminal_actual_id=terminales[term_key].id,
                estado=estado,
            )
            db.add(bus_obj)
            db.flush()
            buses_by_placa[placa] = bus_obj

            sillas_bus: list[Silla] = []
            for num in range(1, capacidad + 1):
                s = Silla(bus_id=bus_obj.id, numero=str(num), tipo="estandar")
                db.add(s)
                sillas_bus.append(s)
            db.flush()
            sillas_by_bus[bus_obj.id] = sillas_bus

            docs = [
                ("soat", f"SOAT-{placa}-2026", hoy + timedelta(days=soat_dias)),
                ("revision_tecnomecanica", f"RTM-{placa}-2026", hoy + timedelta(days=soat_dias + 45)),
                ("tarjeta_operacion", f"TOP-{placa}-2026", hoy + timedelta(days=soat_dias + 90)),
            ]
            for doc_tipo, doc_num, doc_venc in docs:
                db.add(
                    DocumentoBus(
                        bus_id=bus_obj.id,
                        tipo=doc_tipo,
                        numero=doc_num,
                        fecha_vencimiento=doc_venc,
                    )
                )

        # 5. Conductores
        conductores: list[Conductor] = []
        for tipo_doc, num_doc, nombre, tel, num_lic, cat, dias_vence, estado in CONDUCTORES_DEMO:
            c = Conductor(
                tipo_documento=tipo_doc,
                numero_documento=num_doc,
                nombre=nombre,
                telefono=tel,
                numero_licencia=num_lic,
                categoria_licencia=cat,
                vencimiento_licencia=hoy + timedelta(days=dias_vence),
                estado=estado,
            )
            db.add(c)
            conductores.append(c)
        db.flush()

        # 6. Programacion de viajes sin traslapes por bus ni por conductor
        # Cada slot define: (ruta_key, bus_idx, cond_idx, salida_dt, estado, retraso_min, pct_ocupacion, etiqueta)
        # Slots asignados por carril (bus_idx == cond_idx para simplificar cero cruces):
        plan_viajes: list[tuple[str, int, datetime, str, int, float, str]] = [
            # --- Carril 0 (VLA-101, Salcedo) ---
            ("MED-BOG", 0, ahora - timedelta(days=4, hours=14), "finalizado", 5, 0.72, "hist"),
            ("BOG-MED", 0, ahora - timedelta(days=2, hours=12), "finalizado", 0, 0.85, "hist"),
            # En curso con retraso de 48 min que invade el siguiente viaje -> ViajeEnRiesgo!
            ("BOG-MED", 0, ahora - timedelta(hours=4, minutes=10), "en_curso", 48, 0.78, "riesgo_live"),
            ("MED-BOG", 0, ahora + timedelta(hours=5, minutes=40), "programado", 0, 0.55, "venta"),
            ("BOG-MED", 0, ahora + timedelta(days=1, hours=9), "programado", 0, 0.30, "venta"),
            ("MED-BOG", 0, ahora + timedelta(days=2, hours=11), "programado", 0, 0.15, "venta"),

            # --- Carril 1 (VLA-102, Pinzon) ---
            ("CAL-BOG", 1, ahora - timedelta(days=5, hours=11), "finalizado", 12, 0.80, "hist"),
            ("BOG-CAL", 1, ahora - timedelta(hours=4, minutes=30), "en_curso", 10, 0.82, "live"),
            ("CAL-BOG", 1, ahora + timedelta(hours=11), "programado", 0, 0.45, "venta"),
            ("BOG-CAL", 1, ahora + timedelta(days=1, hours=18), "programado", 0, 0.25, "venta"),
            ("CAL-BOG", 1, ahora + timedelta(days=3, hours=8), "programado", 0, 0.10, "venta"),

            # --- Carril 2 (VLA-103, Aristizabal) ---
            ("CTG-MED", 2, ahora - timedelta(days=4, hours=18), "finalizado", 0, 0.68, "hist"),
            ("MED-CTG", 2, ahora - timedelta(hours=4, minutes=45), "en_curso", 15, 0.75, "live"),
            ("CTG-MED", 2, ahora + timedelta(hours=13), "programado", 0, 0.40, "venta"),
            ("MED-CTG", 2, ahora + timedelta(days=2, hours=19), "programado", 0, 0.22, "venta"),

            # --- Carril 3 (VLA-104, Giraldo) ---
            ("CAL-MED", 3, ahora - timedelta(days=3, hours=12), "finalizado", 0, 0.75, "hist"),
            ("MED-CAL", 3, ahora - timedelta(hours=5, minutes=10), "en_curso", 8, 0.88, "live"),
            ("CAL-MED", 3, ahora + timedelta(hours=6, minutes=30), "programado", 0, 0.60, "venta"),
            ("MED-CAL", 3, ahora + timedelta(days=1, hours=14), "programado", 0, 0.35, "venta"),
            ("CAL-MED", 3, ahora + timedelta(days=2, hours=20), "programado", 0, 0.20, "venta"),

            # --- Carril 4 (VLA-105, Caicedo) ---
            ("MED-CAL", 4, ahora - timedelta(days=3, hours=15), "finalizado", 18, 0.64, "hist"),
            ("CAL-MED", 4, ahora - timedelta(hours=4, minutes=20), "en_curso", 0, 0.69, "live"),
            ("MED-CAL", 4, ahora + timedelta(hours=8), "programado", 0, 0.50, "venta"),
            ("CAL-MED", 4, ahora + timedelta(days=2, hours=7), "programado", 0, 0.28, "venta"),

            # --- Carril 5 (VLA-106, Rueda) ---
            ("BOG-BUC", 5, ahora - timedelta(days=2, hours=15), "finalizado", 0, 0.90, "hist"),
            ("BUC-BOG", 5, ahora - timedelta(hours=5, minutes=50), "en_curso", 12, 0.84, "live"),
            ("BOG-BUC", 5, ahora + timedelta(hours=4, minutes=30), "programado", 0, 1.00, "agotado"),
            ("BUC-BOG", 5, ahora + timedelta(days=1, hours=16), "programado", 0, 0.44, "venta"),
            ("BOG-BUC", 5, ahora + timedelta(days=3, hours=6), "programado", 0, 0.18, "venta"),

            # --- Carril 6 (VLA-107, Barraza) ---
            ("BAQ-CTG", 6, ahora - timedelta(days=6, hours=5), "finalizado", 0, 0.85, "hist"),
            ("BAQ-SMA", 6, ahora - timedelta(days=4, hours=4), "finalizado", 4, 0.70, "hist"),
            ("BAQ-CTG", 6, ahora + timedelta(minutes=50), "programado", 0, 0.55, "abordaje"),
            ("BAQ-SMA", 6, ahora + timedelta(hours=5), "programado", 0, 0.40, "venta"),
            ("BAQ-CTG", 6, ahora + timedelta(days=1, hours=7), "programado", 0, 0.30, "venta"),
            ("BAQ-SMA", 6, ahora + timedelta(days=2, hours=8), "programado", 0, 0.20, "venta"),

            # --- Carril 7 (VLA-108, Martelo) ---
            ("CTG-MED", 7, ahora - timedelta(days=5, hours=20), "finalizado", 0, 0.56, "hist"),
            ("BAQ-CTG", 7, ahora - timedelta(days=1, hours=7), "cancelado", 0, 0.25, "cancelado_empresa"),
            ("BAQ-CTG", 7, ahora + timedelta(hours=3), "programado", 0, 0.45, "venta"),
            ("BAQ-SMA", 7, ahora + timedelta(hours=9), "programado", 0, 0.30, "venta"),
            ("CTG-MED", 7, ahora + timedelta(days=1, hours=20), "programado", 0, 0.35, "venta"),

            # --- Carril 8 (VLA-109, Loaiza) ---
            ("BOG-PEI", 8, ahora - timedelta(days=2, hours=10), "finalizado", 6, 0.77, "hist"),
            ("BOG-PEI", 8, ahora + timedelta(hours=2, minutes=15), "programado", 0, 0.60, "reprogramado"),
            ("BOG-PEI", 8, ahora + timedelta(days=1, hours=13), "programado", 0, 0.33, "venta"),
            ("MED-CAL", 8, ahora + timedelta(days=2, hours=14), "programado", 0, 0.25, "venta"),

            # --- Carril 9 (VLA-110, Cifuentes) ---
            ("BOG-TUN", 9, ahora - timedelta(days=1, hours=6), "finalizado", 0, 0.92, "hist"),
            ("BOG-TUN", 9, ahora + timedelta(hours=1, minutes=45), "programado", 0, 1.00, "agotado"),
            ("BOG-TUN", 9, ahora + timedelta(hours=7, minutes=30), "programado", 0, 0.42, "venta"),
            ("BOG-MED", 9, ahora + timedelta(days=1, hours=6, minutes=30), "programado", 0, 0.38, "venta"),
            ("BOG-CAL", 9, ahora + timedelta(days=2, hours=7), "programado", 0, 0.30, "venta"),
            ("BOG-BUC", 9, ahora + timedelta(days=3, hours=12), "programado", 0, 0.15, "venta"),

            # --- Carril 10 (Santamaria con VLA-101/VLA-110 libres despues) ---
            ("BOG-TUN", 9, ahora + timedelta(days=4, hours=8), "cancelado", 0, 0.20, "cancelado_empresa"),
        ]

        bus_list = [buses_by_placa[b[0]] for b in BUSES_DEMO]
        tiq_seq = 1000
        pay_seq = 1000
        compra_counter = 0

        primer_programado_reprog: Viaje | None = None
        viajes_con_reservas_activas = 0
        reembolsos_revision_creados = 0
        pagos_revision_creados = 0

        for v_idx, (r_key, carril_idx, salida_prog, estado_v, retraso_min, pct_occ, etiqueta) in enumerate(plan_viajes):
            ruta = rutas_by_key[r_key]
            bus = bus_list[carril_idx]
            cond = conductores[carril_idx]
            dur = timedelta(minutes=ruta.duracion_estimada_min)
            llegada_est = salida_prog + dur
            bloqueo = llegada_est + timedelta(minutes=30)

            salida_real: datetime | None = None
            llegada_real: datetime | None = None
            motivo_canc: str | None = None
            canc_por: int | None = None
            canc_en: datetime | None = None

            if estado_v == "en_curso":
                salida_real = salida_prog + timedelta(minutes=retraso_min)
            elif estado_v == "finalizado":
                salida_real = salida_prog + timedelta(minutes=retraso_min)
                llegada_real = llegada_est + timedelta(minutes=max(0, retraso_min - 4))
            elif estado_v == "cancelado":
                motivo_canc = "Cierre preventivo vial por condiciones climaticas"
                canc_por = admin.id
                canc_en = min(ahora, salida_prog - timedelta(hours=3))

            viaje_obj = Viaje(
                ruta_id=ruta.id,
                bus_id=bus.id,
                conductor_id=cond.id,
                salida_programada=salida_prog,
                llegada_estimada=llegada_est,
                bloqueo_hasta=bloqueo,
                salida_real=salida_real,
                llegada_real=llegada_real,
                estado=estado_v,
                creado_por_id=admin.id,
                motivo_cancelacion=motivo_canc,
                cancelado_por_id=canc_por,
                cancelado_en=canc_en,
            )
            db.add(viaje_obj)
            db.flush()

            if etiqueta == "reprogramado" and primer_programado_reprog is None:
                primer_programado_reprog = viaje_obj
                db.add(
                    ReprogramacionViaje(
                        viaje_id=viaje_obj.id,
                        salida_anterior=salida_prog - timedelta(minutes=45),
                        salida_nueva=salida_prog,
                        motivo="Ajuste operativo de salida en Terminal Salitre",
                        usuario_id=operador_principal.id,
                    )
                )

            bus_sillas = sillas_by_bus[bus.id]

            # Pool de personas distintas por viaje para respetar uq_tiquete_documento_viaje_vigente
            personas_viaje: list[tuple[str, str, str, int | None]] = [
                (u.tipo_documento, u.numero_documento, u.nombre, u.id) for u in pasajeros
            ] + [(td, nd, nm, None) for td, nd, nm in ACOMPANANTES]

            target_vendidas = min(
                len(bus_sillas),
                max(1, round(len(bus_sillas) * pct_occ)),
            )
            if estado_v == "cancelado":
                target_vendidas = min(4, len(bus_sillas))

            pos_sv = 0
            pos_persona = (v_idx * 3) % len(pasajeros)

            # Crear 1 reserva activa (2 sillas) en dos viajes programados para ver sillas amarillas
            if (
                estado_v == "programado"
                and etiqueta == "venta"
                and viajes_con_reservas_activas < 2
                and pos_sv + 2 < len(bus_sillas)
            ):
                comprador_res = pasajeros[(v_idx + 1) % len(pasajeros)]
                sillas_res_pair = bus_sillas[pos_sv : pos_sv + 2]
                pos_sv += 2
                total_res = ruta.precio * 2
                compra_res = Compra(
                    usuario_id=comprador_res.id,
                    viaje_id=viaje_obj.id,
                    total=total_res,
                    estado="pendiente",
                    pagada_en=None,
                )
                db.add(compra_res)
                db.flush()

                res_activa = Reserva(
                    compra_id=compra_res.id,
                    fecha_expiracion=ahora + timedelta(minutes=8),
                    estado="activa",
                    motivo_cierre=None,
                    cerrada_en=None,
                )
                db.add(res_activa)
                db.flush()

                for j_idx, silla_base in enumerate(sillas_res_pair):
                    sv_r = SillaViaje(
                        viaje_id=viaje_obj.id,
                        silla_id=silla_base.id,
                        estado="reservada",
                    )
                    db.add(sv_r)
                    db.flush()
                    p_td, p_nd, p_nm, _ = personas_viaje[(pos_persona + j_idx) % len(personas_viaje)]
                    db.add(
                        DetalleReserva(
                            reserva_id=res_activa.id,
                            silla_viaje_id=sv_r.id,
                            pasajero_nombre=p_nm,
                            pasajero_tipo_documento=p_td,
                            pasajero_numero_documento=p_nd,
                            precio=ruta.precio,
                            activo=True,
                        )
                    )
                pos_persona += 2

                pay_seq += 1
                pago_pend = Pago(
                    compra_id=compra_res.id,
                    referencia_externa=f"SIM-PEND-{pay_seq}",
                    metodo="pse",
                    valor=total_res,
                    monto_pasarela=None,
                    estado="pendiente",
                    numero_intento=1,
                    fecha_expiracion=ahora + timedelta(minutes=8),
                    creado_en=ahora - timedelta(minutes=2),
                    actualizado_en=ahora - timedelta(minutes=2),
                )
                if pagos_revision_creados == 0:
                    pago_pend.estado = "en_revision"
                    pago_pend.monto_pasarela = total_res + Decimal(1000)
                    pagos_revision_creados += 1
                db.add(pago_pend)
                viajes_con_reservas_activas += 1

            # Llenar compras pagadas y tiquetes emitidos/abordados/cancelados
            vendidas_ahora = 0
            docs_usados_viaje: set[tuple[str, str]] = set()
            while vendidas_ahora < target_vendidas and pos_sv < len(bus_sillas):
                group_size = min(
                    3 if (compra_counter % 4 == 0) else (2 if (compra_counter % 2 == 0) else 1),
                    target_vendidas - vendidas_ahora,
                    len(bus_sillas) - pos_sv,
                )
                lote_sillas = bus_sillas[pos_sv : pos_sv + group_size]
                pos_sv += group_size
                vendidas_ahora += group_size
                compra_counter += 1

                comprador = pasajeros[compra_counter % len(pasajeros)]
                total_compra = ruta.precio * group_size
                momento_venta = min(
                    ahora - timedelta(minutes=15),
                    salida_prog - timedelta(hours=6 + (compra_counter % 24)),
                )
                if momento_venta > ahora:
                    momento_venta = ahora - timedelta(hours=1 + (compra_counter % 10))

                # Decidir si esta compra tiene cancelacion de usuario o de empresa
                cancelar_todo_usuario = (
                    estado_v == "programado"
                    and etiqueta == "venta"
                    and compra_counter % 29 == 0
                    and group_size == 1
                )
                cancelar_parcial_usuario = (
                    estado_v == "programado"
                    and etiqueta == "venta"
                    and compra_counter % 19 == 0
                    and group_size >= 2
                )

                if estado_v == "cancelado" or cancelar_todo_usuario:
                    estado_compra = "cancelada"
                elif cancelar_parcial_usuario:
                    estado_compra = "parcialmente_cancelada"
                else:
                    estado_compra = "pagada"

                compra_obj = Compra(
                    usuario_id=comprador.id,
                    viaje_id=viaje_obj.id,
                    total=total_compra,
                    estado=estado_compra,
                    pagada_en=momento_venta,
                    creado_en=momento_venta,
                    actualizado_en=momento_venta,
                )
                db.add(compra_obj)
                db.flush()

                res_conf = Reserva(
                    compra_id=compra_obj.id,
                    fecha_expiracion=momento_venta + timedelta(minutes=10),
                    estado="confirmada",
                    motivo_cierre=None,
                    cerrada_en=momento_venta,
                    creado_en=momento_venta,
                    actualizado_en=momento_venta,
                )
                db.add(res_conf)
                db.flush()

                pay_seq += 1
                metodo_pago = "tarjeta" if (compra_counter % 2 == 0) else "pse"
                pago_obj = Pago(
                    compra_id=compra_obj.id,
                    referencia_externa=f"SIM-OK-{pay_seq}",
                    metodo=metodo_pago,
                    valor=total_compra,
                    monto_pasarela=total_compra,
                    estado="aprobado",
                    numero_intento=1,
                    fecha_expiracion=momento_venta + timedelta(minutes=10),
                    fecha_pago=momento_venta,
                    respuesta_pasarela={"provider": "simulador", "autorizado": True},
                    creado_en=momento_venta,
                    actualizado_en=momento_venta,
                )
                db.add(pago_obj)
                db.flush()

                for idx_in_lote, silla_base in enumerate(lote_sillas):
                    # Elegir pasajero cuyo documento no este repetido vigente en este viaje
                    chosen: tuple[str, str, str] | None = None
                    for offset in range(len(personas_viaje)):
                        cand_td, cand_nd, cand_nm, _ = personas_viaje[
                            (pos_persona + offset) % len(personas_viaje)
                        ]
                        if (cand_td, cand_nd) not in docs_usados_viaje:
                            chosen = (cand_td, cand_nd, cand_nm)
                            docs_usados_viaje.add((cand_td, cand_nd))
                            pos_persona = (pos_persona + offset + 1) % len(personas_viaje)
                            break
                    if chosen is None:
                        chosen = ("CC", f"99{viaje_obj.id:03d}{silla_base.id:04d}", f"Pasajero {silla_base.id}")
                    p_td, p_nd, p_nm = chosen

                    tiq_seq += 1
                    es_cancelado_usr = cancelar_todo_usuario or (
                        cancelar_parcial_usuario and idx_in_lote == 0
                    )
                    abord_en: datetime | None = None
                    abord_por: int | None = None

                    if estado_v == "cancelado":
                        t_estado = "cancelado_por_empresa"
                    elif es_cancelado_usr:
                        t_estado = "cancelado"
                    elif estado_v == "finalizado":
                        t_estado = "no_presentado" if (tiq_seq % 17 == 0) else "emitido"
                    elif etiqueta == "abordaje" and idx_in_lote == 0:
                        t_estado = "abordado"
                        abord_en = ahora - timedelta(minutes=8)
                        abord_por = operador_principal.id
                    else:
                        t_estado = "emitido"

                    sv_estado = (
                        "ocupada"
                        if t_estado in ("emitido", "abordado", "no_presentado")
                        else "disponible"
                    )
                    sv_item = SillaViaje(
                        viaje_id=viaje_obj.id,
                        silla_id=silla_base.id,
                        estado=sv_estado,
                    )
                    db.add(sv_item)
                    db.flush()

                    db.add(
                        DetalleReserva(
                            reserva_id=res_conf.id,
                            silla_viaje_id=sv_item.id,
                            pasajero_nombre=p_nm,
                            pasajero_tipo_documento=p_td,
                            pasajero_numero_documento=p_nd,
                            precio=ruta.precio,
                            activo=False,
                        )
                    )

                    tiq_obj = Tiquete(
                        compra_id=compra_obj.id,
                        viaje_id=viaje_obj.id,
                        silla_viaje_id=sv_item.id,
                        codigo=f"VIA-2026-{tiq_seq:06d}",
                        pasajero_nombre=p_nm,
                        pasajero_tipo_documento=p_td,
                        pasajero_numero_documento=p_nd,
                        precio=ruta.precio,
                        estado=t_estado,
                        abordado_en=abord_en,
                        abordado_por_id=abord_por,
                        creado_en=momento_venta,
                        actualizado_en=momento_venta,
                    )
                    db.add(tiq_obj)
                    db.flush()

                    if t_estado == "cancelado_por_empresa":
                        canc_obj = Cancelacion(
                            tiquete_id=tiq_obj.id,
                            origen="empresa",
                            regla_aplicada="cancelacion_viaje",
                            solicitada_por_id=admin.id,
                            minutos_antelacion=180,
                            porcentaje_reembolso=Decimal("100.00"),
                            valor_reembolso=ruta.precio,
                        )
                        db.add(canc_obj)
                        db.flush()
                        db.add(
                            Reembolso(
                                pago_id=pago_obj.id,
                                cancelacion_id=canc_obj.id,
                                motivo="cancelacion_empresa",
                                valor=ruta.precio,
                                estado="aprobado",
                                referencia_externa=f"REF-EMP-{tiq_obj.id}",
                                intentos=1,
                                fecha_solicitud=canc_en or ahora,
                                fecha_resolucion=(canc_en or ahora) + timedelta(minutes=2),
                            )
                        )
                    elif t_estado == "cancelado":
                        valor_reem = Decimal(int((ruta.precio * Decimal("0.90")).to_integral_value()))
                        canc_obj = Cancelacion(
                            tiquete_id=tiq_obj.id,
                            origen="usuario",
                            regla_aplicada="estandar",
                            solicitada_por_id=comprador.id,
                            minutos_antelacion=1600,
                            porcentaje_reembolso=Decimal("90.00"),
                            valor_reembolso=valor_reem,
                        )
                        db.add(canc_obj)
                        db.flush()
                        reem_estado = "en_revision" if reembolsos_revision_creados == 0 else "aprobado"
                        if reem_estado == "en_revision":
                            reembolsos_revision_creados += 1
                        db.add(
                            Reembolso(
                                pago_id=pago_obj.id,
                                cancelacion_id=canc_obj.id,
                                motivo="cancelacion_usuario",
                                valor=valor_reem,
                                estado=reem_estado,
                                referencia_externa=f"REF-USR-{tiq_obj.id}",
                                intentos=1,
                                fecha_solicitud=ahora - timedelta(minutes=30),
                                fecha_resolucion=ahora - timedelta(minutes=25)
                                if reem_estado == "aprobado"
                                else None,
                            )
                        )

                # Notificacion y bitacora por muestra representativa
                if compra_counter % 5 == 0:
                    db.add(
                        Notificacion(
                            usuario_id=comprador.id,
                            tipo="compra_confirmada",
                            destinatario=comprador.correo,
                            carga={"compra_id": compra_obj.id, "viaje_id": viaje_obj.id},
                            estado="enviada",
                            intentos=1,
                            enviada_en=momento_venta + timedelta(seconds=10),
                        )
                    )
                    db.add(
                        Auditoria(
                            actor_tipo="usuario",
                            usuario_id=comprador.id,
                            entidad="compra",
                            entidad_id=compra_obj.id,
                            accion="COMPRA_PAGADA",
                            valores_nuevos={"total": int(total_compra), "estado": estado_compra},
                            ip="190.24.10.45",
                        )
                    )

            # Sillas restantes del bus quedan disponibles para este viaje
            for silla_libre in bus_sillas[pos_sv:]:
                db.add(
                    SillaViaje(
                        viaje_id=viaje_obj.id,
                        silla_id=silla_libre.id,
                        estado="disponible",
                    )
                )

        db.add(
            Auditoria(
                actor_tipo="usuario",
                usuario_id=admin.id,
                entidad="sistema",
                entidad_id=1,
                accion="SEED_DEMO_COMPLETADO",
                valores_nuevos={"rutas": len(rutas_by_key), "buses": len(BUSES_DEMO)},
                ip="127.0.0.1",
            )
        )

    _imprimir_resumen(engine, ya_existia=False)


def _imprimir_resumen(engine: Any, *, ya_existia: bool) -> None:
    with Session(engine) as db:
        totales = {
            "terminal": db.scalar(select(func.count()).select_from(Terminal)),
            "ruta": db.scalar(select(func.count()).select_from(Ruta)),
            "parada_ruta": db.scalar(select(func.count()).select_from(ParadaRuta)),
            "bus": db.scalar(select(func.count()).select_from(Bus)),
            "silla": db.scalar(select(func.count()).select_from(Silla)),
            "documento_bus": db.scalar(select(func.count()).select_from(DocumentoBus)),
            "conductor": db.scalar(select(func.count()).select_from(Conductor)),
            "usuario": db.scalar(select(func.count()).select_from(Usuario)),
            "viaje": db.scalar(select(func.count()).select_from(Viaje)),
            "compra": db.scalar(select(func.count()).select_from(Compra)),
            "reserva": db.scalar(select(func.count()).select_from(Reserva)),
            "pago": db.scalar(select(func.count()).select_from(Pago)),
            "tiquete": db.scalar(select(func.count()).select_from(Tiquete)),
            "cancelacion": db.scalar(select(func.count()).select_from(Cancelacion)),
            "reembolso": db.scalar(select(func.count()).select_from(Reembolso)),
            "notificacion": db.scalar(select(func.count()).select_from(Notificacion)),
            "auditoria": db.scalar(select(func.count()).select_from(Auditoria)),
        }

    encabezado = (
        "Semilla demo ya aplicada anteriormente (operacion idempotente sin cambios):"
        if ya_existia
        else "Semilla demo ejecutada correctamente:"
    )
    print(encabezado)
    for tabla, cantidad in totales.items():
        print(f"  - {tabla:<15}: {cantidad}")
    print("\nCuentas demo (clave: ViaDemo2026!):")
    print("  - Operador Salitre : operador.salitre@transinter.com")
    print("  - Operador Medellin: operador.medellin@transinter.com")
    print("  - Pasajero demo    : laura.gomez@demo.transinter.com")


if __name__ == "__main__":
    try:
        run_demo_seed()
    except (RuntimeError, SQLAlchemyError, ValueError, OSError) as exc:
        print(f"Error ejecutando seed_demo: {exc}", file=sys.stderr)
        sys.exit(1)
