# Trans-Inter-backend

API REST desarrollada con **FastAPI** para la plataforma **Trans-Inter**, un sistema de gestión de transporte intermunicipal que permite administrar la venta de tiquetes, reservas temporales de sillas, rutas, despachos, pagos en línea y cálculos de reembolsos.

Este repositorio contiene la lógica del servidor, los modelos de datos, las operaciones de acceso a la base de datos y los servicios necesarios para soportar las funcionalidades del sistema.

## ¿Para qué sirve este repositorio?

El backend constituye la capa de servicios de Trans-Inter y se encarga de:

- **Gestión de usuarios:** administración de usuarios, roles y permisos del sistema.
- **Gestión de rutas y despachos:** administración de trayectos, terminales, horarios y operaciones de transporte.
- **Venta de tiquetes:** gestión de compras y emisión de tiquetes de viaje.
- **Reservas de sillas:** administración de reservas temporales (*seat holds*) y disponibilidad de asientos.
- **Pagos en línea:** integración y gestión de operaciones de pago.
- **Reembolsos:** aplicación de políticas y cálculos de devolución de dinero.
- **Persistencia de datos:** comunicación con PostgreSQL mediante SQLAlchemy y administración de cambios del esquema mediante Alembic.

## Tecnologías utilizadas

| Tecnología | Propósito |
|---|---|
| Python | Lenguaje de programación principal |
| FastAPI | Desarrollo de la API REST |
| SQLAlchemy | Modelado y acceso a datos mediante ORM |
| Alembic | Control de versiones y migraciones de base de datos |
| PostgreSQL | Sistema gestor de base de datos |
| Psycopg | Controlador de conexión con PostgreSQL |
| Pydantic | Validación y estructuración de datos |
| HTTPX | Cliente HTTP para Brevo API REST y Mercado Pago |
| Pytest / Ruff | Pruebas automáticas y análisis estático |
| Docker | Ejecución del entorno de infraestructura |

## Estructura del ecosistema

El backend forma parte del ecosistema de tres repositorios de la organización **Transporte-Intermunicipal**.

Para garantizar el funcionamiento de Docker Compose, los volúmenes y las rutas relativas, los repositorios deben estar ubicados al mismo nivel:

```text
Transporte-Intermunicipal/
├── Trans-Inter-backend/   # API REST (este repositorio)
├── Trans-Inter-frontend/  # Aplicación web cliente
└── Trans-Inter-infra/     # Infraestructura y orquestación Docker
```

### Clonación del ecosistema

Si todavía no tienes los repositorios del proyecto, puedes utilizar el script de clonación disponible en `Trans-Inter-infra`:

```bash
cd Trans-Inter-infra
bash scripts/clone-repos.sh
```

## Requisitos previos

Antes de ejecutar el backend, asegúrate de contar con:

- **Git** (2.30 o superior).
- **Python** (versión definida en la configuración del proyecto).
- **Docker Engine** (24.0 o superior).
- **Docker Compose** (v2 o superior).
- Un entorno virtual de Python.
- Acceso al repositorio `Trans-Inter-infra`.

## Configuración del entorno local

### 1. Clonar los repositorios

Ubícate en la carpeta raíz del ecosistema y asegúrate de tener los tres repositorios disponibles.

### 2. Configurar las variables de entorno

Desde la raíz de `Trans-Inter-backend`, crea el archivo `.env` tomando como referencia la plantilla:

```bash
cp .env.example .env
```

Configura las variables necesarias, especialmente `DATABASE_URL`, utilizando el controlador `postgresql+psycopg://` y los datos de conexión correspondientes al entorno Docker.

> **Importante:** No compartas ni subas el archivo `.env` al repositorio. Utiliza únicamente credenciales locales de desarrollo.

### 3. Levantar la infraestructura con Docker

La infraestructura y los servicios de PostgreSQL se administran desde el repositorio `Trans-Inter-infra`.

Desde su directorio ejecuta:

```bash
cd ../Trans-Inter-infra
docker compose up -d
```

Verifica que los contenedores estén en ejecución:

```bash
docker compose ps
```

### 4. Preparar el entorno Python

Regresa al directorio del backend:

```bash
cd ../Trans-Inter-backend
```

Crea y activa un entorno virtual:

**Windows (PowerShell):**

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**Linux / macOS:**

```bash
python3 -m venv venv
source venv/bin/activate
```

Instala las dependencias del proyecto:

```bash
pip install -r requirements.txt
```

### 5. Aplicar las migraciones de base de datos

Una vez PostgreSQL esté disponible, ejecuta las migraciones de Alembic:

```bash
python -m alembic upgrade head
```

Para verificar que los modelos ORM y el esquema de la base de datos estén sincronizados:

```bash
python -m alembic check
```

### 6. Ejecutar la carga inicial de datos (Seed)

Para registrar los parámetros y datos iniciales del sistema:

```bash
python -m bd.seed
```

El proceso está diseñado para ser idempotente, por lo que puede ejecutarse nuevamente sin generar duplicados de los registros iniciales.

Si deseas poblar además un entorno completo de demostración con flota, conductores, rutas con paradas, viajes en curso/programados/finalizados, reservas activas, pagos, tiquetes y alertas operativas:

```bash
python -m bd.seed_demo
```

### 7. Iniciar el servidor FastAPI

Ejecuta el servidor de desarrollo:

```bash
uvicorn app.main:app --reload
```

> **Nota:** El comando supone que el punto de entrada de la aplicación está definido en `app/main.py`. Si su ubicación cambia, debe ajustarse el comando de ejecución.

## Documentación de la API

Una vez iniciado el servidor, FastAPI proporciona documentación interactiva de los endpoints.

| Recurso | Dirección local |
|---|---|
| Swagger UI | http://127.0.0.1:8000/docs |
| ReDoc | http://127.0.0.1:8000/redoc |
| OpenAPI JSON | http://127.0.0.1:8000/openapi.json |

Estas interfaces permiten consultar los endpoints disponibles, sus parámetros, esquemas de entrada y respuestas.

## Base de datos y migraciones

El proyecto utiliza **PostgreSQL** como sistema gestor de base de datos.

La definición de los modelos se encuentra en:

```text
app/models/
```

Las migraciones de Alembic se almacenan en:

```text
alembic/
├── env.py
├── script.py.mako
└── versions/
```

Los scripts SQL y la carga inicial de datos se organizan en:

```text
bd/
├── seed.py
└── sql/
```

Comandos principales para administrar las migraciones:

```bash
# Consultar la migración actual
python -m alembic current

# Generar una nueva migración
python -m alembic revision --autogenerate -m "descripcion_cambio"

# Aplicar todas las migraciones pendientes
python -m alembic upgrade head

# Consultar el historial de migraciones
python -m alembic history

# Verificar diferencias entre modelos y esquema
python -m alembic check
```

## Estructura del repositorio

```text
Trans-Inter-backend/
├── app/
│   ├── api/                # Dependencias y endpoints v1 (/api/v1)
│   ├── core/               # Configuración, base de datos, seguridad, errores y rate limit
│   ├── gateways/           # Adaptadores de pasarela (simulador y Mercado Pago)
│   ├── models/             # Modelos ORM de SQLAlchemy
│   ├── schemas/            # Esquemas de validación Pydantic
│   ├── services/           # Lógica de negocio y envío de correo (SMTP/Brevo)
│   ├── utils/              # Reloj, paginación y utilidades
│   ├── workers/            # Runner, registry y jobs en segundo plano
│   └── main.py             # Punto de entrada de FastAPI y worker embebido opcional
│
├── alembic/
│   ├── versions/           # Historial de migraciones
│   └── env.py              # Configuración de Alembic
│
├── bd/
│   ├── sql/                # Scripts SQL
│   ├── seed.py             # Datos iniciales
│   └── seed_demo.py        # Datos de demostración completos
│
├── tests/                  # Pruebas unitarias, API y workers (pytest)
├── .env.example            # Plantilla de variables de entorno
├── .gitignore
├── alembic.ini             # Configuración de Alembic
├── pytest.ini              # Configuración de pytest
├── requirements.txt        # Dependencias de Python
└── README.md
```

*Nota: La estructura refleja los módulos vigentes de `Trans-Inter-backend`.*

## Convenciones y seguridad

Para mantener la calidad y consistencia del código, todos los colaboradores deben seguir las normas establecidas por la organización.

- Consulta la [Guía de Contribución](https://github.com/Transporte-Intermunicipal/.github/blob/main/CONTRIBUTING.md).
- Utiliza las convenciones de ramas establecidas (`main` y `develop`).
- Sigue el estándar **Conventional Commits** para los mensajes de confirmación.
- Realiza los cambios mediante ramas de trabajo y Pull Requests.
- Incluye migraciones cuando se modifique el esquema de la base de datos.
- No subas archivos `.env`, contraseñas, tokens ni credenciales reales.
- Documenta los nuevos endpoints y funcionalidades cuando corresponda.

## Catálogo (`terminales`, `rutas` y `paradas`)

Módulo `N1` montado bajo el prefijo `/api/v1`. Las rutas públicas solo exponen registros en estado `activa` (`Cache-Control: public, max-age=60`) y las de administración requieren el rol `administrador` (`Cache-Control: no-store`).

### Endpoints públicos

| Método y ruta | Descripción |
|---|---|
| `GET /api/v1/terminales` | Lista terminales activas paginadas (`pagina`, `tamano`, filtros `ciudad`, `q`) |
| `GET /api/v1/terminales/{id}` | Detalle de una terminal activa (`404` si no existe o está inactiva) |
| `GET /api/v1/rutas` | Lista rutas activas cuyas terminales también estén activas (filtros `origen_id`, `destino_id`) |
| `GET /api/v1/rutas/origenes` | Terminales activas que son origen de al menos una ruta activa |
| `GET /api/v1/rutas/destinos?origen_id=` | Terminales activas alcanzables desde `origen_id` |
| `GET /api/v1/rutas/{id}` | Detalle de ruta activa con paradas ordenadas y `duracion_min` (`PAR-20`) |

### Endpoints de administración (`administrador`)

| Método y ruta | Descripción |
|---|---|
| `GET /api/v1/admin/terminales` | Lista todas las terminales (`estado`, `ciudad`, `q`) |
| `GET /api/v1/admin/terminales/{id}` | Detalle de terminal (activa o inactiva) |
| `POST /api/v1/admin/terminales` | Crea terminal en estado `activa` (`201`) |
| `PATCH /api/v1/admin/terminales/{id}` | Edición parcial de nombre, ciudad, departamento o dirección |
| `PATCH /api/v1/admin/terminales/{id}/estado` | Activa o desactiva la terminal validando dependencias |
| `GET /api/v1/admin/rutas` | Lista todas las rutas (`estado`, `origen_id`, `destino_id`) |
| `GET /api/v1/admin/rutas/{id}` | Detalle de ruta con paradas (activa o inactiva) |
| `POST /api/v1/admin/rutas` | Crea ruta en estado `activa` con precio entero en COP (`201`) |
| `PATCH /api/v1/admin/rutas/{id}` | Edición parcial de `distancia_km`, `duracion_estimada_min` y `precio` |
| `PATCH /api/v1/admin/rutas/{id}/estado` | Activa o desactiva la ruta validando terminales y viajes futuros |
| `PUT /api/v1/admin/rutas/{id}/paradas` | Reemplaza atómicamente la lista completa de paradas |

### Ejemplo de `PUT /api/v1/admin/rutas/{id}/paradas`

El servidor asigna `orden` según la posición en la lista (`1, 2, ...`). Enviar `"paradas": []` elimina todas las paradas.

```json
{
  "paradas": [
    {
      "tipo": "planilla",
      "nombre": "Terminal de Bucaramanga",
      "terminal_id": 2,
      "minutos_desde_origen": 180
    },
    {
      "tipo": "descanso",
      "nombre": "Restaurante El Camino, km 40",
      "terminal_id": null,
      "minutos_desde_origen": 300
    }
  ]
}
```

### Códigos de error y formato `detalles`

Los errores de negocio devuelven `{ "detail": "...", "codigo": "...", "detalles": ... }` (el campo `detalles` es opcional):

| `codigo` | HTTP | `detalles` |
|---|---|---|
| `TERMINAL_NO_ENCONTRADA` | `404` / `422` | — |
| `TERMINAL_DUPLICADA` | `409` | — |
| `TERMINAL_CON_VIAJES_FUTUROS` | `409` | `{ "viajes_futuros": 3 }` |
| `TERMINAL_CON_RUTAS_ACTIVAS` | `409` | `{ "rutas_activas": 2 }` |
| `TERMINAL_INACTIVA` | `422` / `409` | — |
| `RUTA_NO_ENCONTRADA` | `404` | — |
| `RUTA_DUPLICADA` | `409` | — |
| `RUTA_TERMINAL_IGUAL` | `422` | — |
| `RUTA_CON_VIAJES_FUTUROS` | `409` | `{ "viajes_futuros": 5, "con_ventas": 2, "con_reservas_activas": 1 }` |
| `DURACION_INCOMPATIBLE_PARADAS` | `422` | `{ "duracion_minima_min": 321 }` |
| `PARADAS_INVALIDAS` | `422` | `[ { "posicion": 2, "campo": "minutos_desde_origen", "motivo": "SEPARACION_INSUFICIENTE" } ]` |
| `VALIDACION` | `422` | — |

## Flota (`buses`, `sillas`, `documentos` y `conductores`)

Módulo administrativo (`administrador`) con respuestas `Cache-Control: no-store`. Todas las comparaciones de fechas de vencimiento y alertas se evalúan en zona horaria `America/Bogota` mediante `app/utils/fechas.py` (`hoy_bogota()`, `fecha_bogota()`).

### Endpoints (`/api/v1/admin`)

| Método y ruta | Descripción |
|---|---|
| `GET /admin/buses` | Lista paginada con filtros `estado`, `terminal_actual_id`, `q` |
| `GET /admin/buses/{id}` | Detalle con capacidad y estado de `soat`, `revision_tecnomecanica`, `tarjeta_operacion` |
| `POST /admin/buses` | Crea bus y sus `N` sillas `estandar` en una sola transacción (`201`) |
| `PATCH /admin/buses/{id}` | Edición parcial de `placa` y `modelo` |
| `PATCH /admin/buses/{id}/estado` | Cambia estado (`activo`, `mantenimiento`, `inactivo`) validando viajes pendientes |
| `PATCH /admin/buses/{id}/ubicacion` | Corrige `terminal_actual_id` si no hay viajes pendientes |
| `GET /admin/buses/{id}/sillas` | Sillas físicas ordenadas numéricamente |
| `GET /admin/buses/{id}/documentos` | Historial de documentos (filtro `tipo`), con `vigente` y `ultimo_de_su_tipo` |
| `POST /admin/buses/{id}/documentos` | Registra documento o renovación (`201`) |
| `PATCH /admin/buses/{id}/documentos/{documento_id}` | Corrige `numero` o `fecha_vencimiento` |
| `GET /admin/conductores` | Lista paginada (filtros `estado`, `q`, `licencia_por_vencer`) |
| `GET /admin/conductores/{id}` | Detalle con estado y días restantes de licencia |
| `POST /admin/conductores` | Crea conductor validando `PAR-21` y vigencia de licencia (`201`) |
| `PATCH /admin/conductores/{id}` | Edición parcial de datos del conductor |
| `PATCH /admin/conductores/{id}/estado` | Cambia estado (`activo`, `inactivo`, `suspendido`) validando viajes pendientes |
| `GET /admin/alertas/documentos` | Alertas paginadas de documentos y licencias vencidos o por vencer en `PAR-17` días |

### Códigos de error de Flota

| `codigo` | HTTP | Notas / `detalles` |
|---|---|---|
| `BUS_NO_ENCONTRADO` | `404` | — |
| `BUS_DUPLICADO` | `409` | Placa normalizada duplicada |
| `BUS_CON_VIAJES_PENDIENTES` | `409` | `{ "viajes_futuros": N, "viajes_en_curso": M }` |
| `DOCUMENTO_NO_ENCONTRADO` | `404` | — |
| `DOCUMENTO_VENCIDO` | `422` | Fecha anterior a hoy en Colombia |
| `DOCUMENTO_DUPLICADO` | `409` | — |
| `CONDUCTOR_NO_ENCONTRADO` | `404` | — |
| `CONDUCTOR_DUPLICADO` | `409` | — |
| `CONDUCTOR_CON_VIAJES_PENDIENTES` | `409` | `{ "viajes_futuros": N, "viajes_en_curso": M }` |
| `CATEGORIA_NO_HABILITADA` | `422` | `{ "habilitadas": ["C2", "C3"] }` (`PAR-21`) |
| `LICENCIA_VENCIDA` | `422` | — |

### Vigencia y funciones reutilizables (`app/services/vigencia.py`)

- Un documento o licencia está **vigente** hasta `hasta` si `fecha_vencimiento >= fecha_bogota(hasta)` (el día exacto de vencimiento sigue siendo válido).
- Estado de documento/licencia frente a `PAR-17` (`documentos_alerta_dias`): `sin_registro`, `vigente` (`> PAR-17` días), `por_vencer` (`0..PAR-17` días), `vencido` (`< 0` días).
- `bus_documentos_vigentes(db, bus_id, hasta)`: comprueba el documento más reciente de cada uno de los tres tipos (`SIN_REGISTRO` / `VENCIDO`).
- `conductor_apto(db, conductor_id, hasta)`: comprueba estado `activo`, licencia vigente y categoría en `PAR-21` (`INACTIVO`, `SUSPENDIDO`, `LICENCIA_VENCIDA`, `CATEGORIA_NO_HABILITADA`).

## Consulta pública (`/api/v1`)

Endpoints públicos sin autenticación (`RN-CON-01` a `07`) con filtrado por fecha calendario de `America/Bogota` convertida a rango UTC, respeto a `PAR-03` y `PAR-04`, disponibilidad efectiva (`RN-RES-09`, `RN-RES-10`) y mapa de sillas sin PII.

| Endpoint | Descripción |
|---|---|
| `GET /viajes` | Busca viajes `programado` en ventana de venta (`origen_id`, `destino_id`, `fecha`, paginado) |
| `GET /viajes/{id}` | Detalle público con `venta_abierta`, `duracion_parada_min` e itinerario de `parada_ruta` |
| `GET /viajes/{id}/sillas` | Mapa de sillas ordenado numéricamente (`Cache-Control: no-store`, sin PII) |

## Errores `SQLSTATE` y transacciones

- [errors.py](app/core/errors.py): traduce `23505`, `23P01` (`CRUCE_HORARIO_BUS` / `CRUCE_HORARIO_CONDUCTOR`), `23514` (`VALIDACION`), `23503` (`REFERENCIA_INVALIDA`), `55P03` (`BLOQUEO_AGOTADO`), `40P01`/`40001` y `TI001`–`TI021` (`ERROR_INTERNO_BD` con log estructurado).
- [transacciones.py](app/db/transacciones.py): `ejecutar_transaccion` fija `SET LOCAL lock_timeout = '5s'` y reintenta ante `40P01`/`40001` con backoff exponencial.

## Workers

Runner independiente para las 5 tareas periódicas de `05` §9.4 (`expirar_reservas`, `expirar_pagos`, `reintentar_reembolsos`, `enviar_notificaciones`, `conciliacion`), coordinado con `pg_try_advisory_lock`:

```bash
python -m app.workers.runner
python -m app.workers.runner --once expirar_reservas
```
## Viajes (`/api/v1`)

Incluye programación administrativa, disponibilidad de flota, reprogramación (`reprogramacion_viaje`), operación en tiempo real (`operador`/`administrador`) y cierre automático de viajes futuros sin ventas al desactivar una ruta (`RN-RUT-09`).

| Endpoint | Descripción |
|---|---|
| `GET /admin/viajes` | Lista paginada con filtros `estado`, `ruta_id`, `bus_id`, `conductor_id`, `fecha_desde`, `fecha_hasta` |
| `GET /admin/viajes/{id}` | Detalle completo con indicadores derivados (`retraso_min`, `en_riesgo`, `venta_abierta`) e historial |
| `POST /admin/viajes` | Programa viaje validando vigencias, continuidad geográfica, `PAR-16` y generando `silla_viaje` (`201`) |
| `PATCH /admin/viajes/{id}` | Edita `bus_id`, `conductor_id` o `llegada_estimada` si no tiene ventas ni reservas activas |
| `POST /admin/viajes/{id}/reprogramar` | Cambia horario (`E9`), recalcula `bloqueo_hasta`, registra `reprogramacion_viaje` y evalúa `PAR-18` |
| `POST /admin/viajes/{id}/cancelar` | Cancela viaje `programado` sin ventas ni reservas activas con `motivo` obligatorio |
| `GET /admin/viajes/{id}/reprogramaciones` | Historial de reprogramaciones ordenado por `creado_en DESC` |
| `GET /admin/buses/disponibles` | Buses `activo` sin cruce, con documentos vigentes y continuidad geográfica para `ruta_id` |
| `GET /admin/conductores/disponibles` | Conductores `activo`, aptos (`PAR-21`), sin cruce y dentro de `PAR-16` |
| `GET /operacion/viajes` | Tablero operativo paginado (`programado`, `en_curso`) con filtros `estado`, `fecha`, `terminal_origen_id` |
| `POST /operacion/viajes/{id}/iniciar` | Inicia viaje (`programado` → `en_curso`, `PAR-09`, bus en terminal origen, `INV-10`) |
| `POST /operacion/viajes/{id}/finalizar` | Finaliza viaje (`E7`), pasa tiquetes `emitido` a `no_presentado` y mueve `bus.terminal_actual_id` |

### Códigos de error de Viajes y SQLSTATE

| `codigo` | HTTP | Notas |
|---|---|---|
| `VIAJE_NO_ENCONTRADO` | `404` | — |
| `RUTA_NO_ENCONTRADA` / `RUTA_INACTIVA` | `422` | — |
| `BUS_NO_ENCONTRADO` / `BUS_NO_ACTIVO` | `422` | — |
| `BUS_DOCUMENTOS_NO_VIGENTES` | `422` | `detalles.fallos` |
| `CONDUCTOR_NO_ENCONTRADO` / `CONDUCTOR_NO_APTO` | `422` | `detalles.motivos` |
| `HORARIO_INVALIDO` | `422` | Salida pasada o sin zona horaria, `llegada <= salida`, o `salida_nueva == salida_anterior` |
| `HORAS_CONDUCCION_EXCEDIDAS` | `422` | `PAR-16` en ventana móvil de 24 h (`detalles.max_horas_24h`, `horas_acumuladas`) |
| `CRUCE_HORARIO_BUS` / `CRUCE_HORARIO_CONDUCTOR` | `409` | Solapamiento o `ex_viaje_*_sin_cruce` (`SQLSTATE 23P01`) |
| `CONTINUIDAD_GEOGRAFICA_INVALIDA` | `409` | `detalles.terminal_esperada_id`, `terminal_origen_id` |
| `VIAJE_CON_VENTAS` | `409` | `detalles.tiquetes_vigentes`, `reservas_activas` |
| `VIAJE_ESTADO_INVALIDO` | `409` | Estado incompatible con editar, cancelar, reprogramar, iniciar o finalizar |
| `INICIO_MUY_ANTICIPADO` | `409` | Antes de `salida_programada - PAR-09` |
| `BUS_NO_EN_TERMINAL_ORIGEN` | `409` | El bus no se encuentra en la terminal de origen |
| `BUS_EN_OTRO_VIAJE` / `CONDUCTOR_EN_OTRO_VIAJE` | `409` | `uq_viaje_*_en_curso` (`INV-10`) |
| `BLOQUEO_AGOTADO` | `503` | `SQLSTATE 55P03` (`lock_timeout`) |
| `ERROR_INTERNO_BD` | `500` | Violación de invariante `TI001`–`TI021` con log estructurado |
## Administración (`/api/v1`)

Incluye gestión administrativa (`rol = "administrador"` con `Cache-Control: no-store`) y consulta pública de la política de reembolso:

- `GET /politica-reembolso` (público, `Cache-Control: public, max-age=60`): rangos vigentes ordenados por `minutos_minimos DESC`.

| Endpoint admin | Descripción |
|---|---|
| `GET /admin/usuarios` | Lista paginada con filtros `rol`, `estado` y `q` (`nombre, id`) |
| `GET /admin/usuarios/{id}` | Detalle de usuario sin exponer `password_hash` |
| `POST /admin/usuarios` | Crea `operador` o `administrador` en estado `activo` (`PAR-15`, `201`) |
| `PATCH /admin/usuarios/{id}` | Edita parcialmente `nombre` y `telefono` (`extra="forbid"`) |
| `PATCH /admin/usuarios/{id}/estado` | Cambia estado entre `activo` e `inactivo` con bloqueo `FOR UPDATE` |
| `GET /admin/parametros` | Lista las 23 claves sembradas ordenadas por `clave` |
| `GET /admin/parametros/{clave}` | Detalle del parámetro |
| `PATCH /admin/parametros/{clave}` | Actualiza `valor` validando tipo/rango y guarda `actualizado_por_id` |
| `GET /admin/politica-reembolso` | Rangos vigentes de reembolso |
| `GET /admin/politica-reembolso/historial` | Versiones cerradas paginadas (`vigente_desde DESC, minutos_minimos DESC`) |
| `PUT /admin/politica-reembolso` | Cierra la versión vigente y crea la nueva de forma atómica |

### Códigos de error de Administración

| `codigo` | HTTP | Notas |
|---|---|---|
| `USUARIO_NO_ENCONTRADO` | `404` | — |
| `USUARIO_DUPLICADO` | `409` | Correo (`uq_usuario_correo_lower`) o documento (`uq_usuario_documento`) |
| `AUTO_DESACTIVACION_PROHIBIDA` | `409` | El administrador intenta inactivar su propia cuenta |
| `ULTIMO_ADMINISTRADOR_ACTIVO` | `409` | Protección contra inactivación del último administrador activo |
| `TRANSICION_ESTADO_INVALIDA` | `409` | Transición no permitida (ej. `pendiente_verificacion` a `inactivo`) |
| `PARAMETRO_NO_ENCONTRADO` | `404` | — |
| `PARAMETRO_VALOR_REQUERIDO` | `422` | `null` o vacío en parámetros distintos de `conduccion_max_horas_24h` (`PAR-16`) |
| `PARAMETRO_VALOR_INVALIDO` | `422` | Tipo o rango inválido (incluye cotas de `PAR-05`, `PAR-15`, `PAR-16`, `PAR-21`) |
| `POLITICA_SIN_RANGO_CERO` | `422` | Falta rango con `minutos_minimos = 0` (`RN-DAT-08`) |
| `POLITICA_RANGOS_DUPLICADOS` | `422` | Dos rangos con el mismo `minutos_minimos` |
| `POLITICA_NO_MONOTONA` | `422` | Porcentaje decreciente al aumentar `minutos_minimos` |

### Función reutilizable (`app/services/politica_reembolso_service.py`)

- `calcular_porcentaje_reembolso(db, minutos_restantes) -> Decimal`: devuelve el porcentaje vigente aplicable (`minutos_minimos <= max(0, minutos_restantes)` ordenado descendentemente).

## Reservas y compras (`/api/v1`)

Módulo transaccional para reserva temporal de sillas (`E1`), consulta y liberación voluntaria (`RN-RES-08`), e historial de compras (`Compras`), con cabecera `Cache-Control: no-store`.

### Endpoints principales

| Método y ruta | Acceso | Descripción |
|---|---|---|
| `POST /api/v1/reservas` | Autenticado | Crea compra `pendiente`, reserva `activa` y bloquea sillas (`E1`) |
| `GET /api/v1/reservas/activa` | Autenticado | Consulta la reserva activa vigente del usuario |
| `GET /api/v1/reservas/{reserva_id}` | Dueño / Admin | Detalle de reserva (`404` para terceros) |
| `POST /api/v1/reservas/{reserva_id}/liberar` | Dueño / Admin | Libera reserva activa (`motivo_cierre = voluntaria`), abandona compra y deja `pago` intacto |
| `GET /api/v1/mis-compras` | Autenticado | Lista paginada de compras del usuario (filtro `estado`) |
| `GET /api/v1/mis-compras/{compra_id}` | Dueño / Admin | Detalle de compra con reservas y tiquetes emitidos (`404` para terceros) |
| `GET /api/v1/admin/compras` | `administrador` | Lista global paginada con filtros `usuario_id`, `viaje_id`, `estado`, `fecha_desde`, `fecha_hasta` |

### Parámetros dinámicos y concurrencia

- Lee vía `obtener_parametro`: `reserva_duracion_min` (`PAR-01`), `pago_gracia_min` (`PAR-02`), `venta_cierre_antes_min` (`PAR-03`), `venta_anticipacion_max_dias` (`PAR-04`), `compra_max_pasajeros` (`PAR-05`), `reservas_activas_max_usuario` (`PAR-06`).
- Todas las transiciones críticas ejecutan dentro de `ejecutar_transaccion` (`lock_timeout = 5000ms`, reintentos ante `40P01`/`40001`) siguiendo el orden global de bloqueos: `usuario FOR UPDATE` → `viaje FOR SHARE` → `silla_viaje ORDER BY id FOR UPDATE` → `compra` → `reserva` → `pago`.
- **Job `expirar_reservas` (`E4`)**: `app/workers/jobs/expirar_reservas.py` (conectado en `app/workers/registry.py`) procesa lotes de hasta `100` reservas vencidas que ya superaron `reserva_duracion_min` (y `pago_gracia_min` adicional si tienen `pago` en estado `pendiente`), liberando sillas a `disponible`, pasando la reserva a `expirada` (`motivo_cierre = expirada_tiempo`) y la compra a `abandonada` sin alterar `pago.estado`.

### Códigos de error del módulo

| `codigo` | HTTP | Notas |
|---|---|---|
| `RESERVA_ACTIVA_EXISTENTE` | `409` | El usuario ya alcanzó `reservas_activas_max_usuario` (`PAR-06`) |
| `MAXIMO_PASAJEROS_EXCEDIDO` | `422` | Cantidad de pasajeros fuera de `[1, compra_max_pasajeros]` (`PAR-05`) |
| `VIAJE_NO_ENCONTRADO` | `404` | El `viaje_id` no existe |
| `VIAJE_VENTA_CERRADA` | `422` | Viaje no `programado` o fuera de ventana (`PAR-03`, `PAR-04`) |
| `SILLA_INVALIDA` | `422` | Silla inexistente, de otro viaje o repetida en la solicitud |
| `SILLA_NO_DISPONIBLE` | `409` | Incluye `detalles.sillas_no_disponibles` y hasta 5 `sillas_sugeridas` |
| `DOCUMENTO_DUPLICADO_EN_RESERVA` | `422` | Dos pasajeros con el mismo `(tipo, numero)` en la misma reserva |
| `PASAJERO_YA_TIENE_TIQUETE` | `409` | Pasajero con tiquete vigente (`emitido`/`abordado`/`no_presentado`) en el viaje (`RN-RES-04`) |
| `RESERVA_NO_ENCONTRADA` | `404` | Inexistente, expirada en consulta activa o perteneciente a otro usuario |
| `RESERVA_NO_ACTIVA` | `409` | Intento de liberar una reserva que no está `activa` |
| `COMPRA_NO_ENCONTRADA` | `404` | Compra inexistente o perteneciente a otro usuario |
| `BLOQUEO_AGOTADO` | `409` | Conflicto de bloqueo o contención transaccional (`ejecutar_transaccion`) |

## Reportes y alertas (`/api/v1`)

Módulo de solo lectura exclusivo para `administrador` (`RN-REP-01`, `Cache-Control: no-store`). Todas las fechas y agrupaciones diarias se evalúan en zona horaria `America/Bogota` (`RN-VIA-14`) con validación de rango `fecha_desde <= fecha_hasta` y máximo `366` días (`422 RANGO_FECHAS_INVALIDO`).

### Endpoints

| Método y ruta | Descripción |
|---|---|
| `GET /api/v1/admin/reportes/ventas-por-ruta` | Ventas brutas por ruta y día calendario Colombia sobre `vw_ventas_ruta_dia` (`fecha_desde`, `fecha_hasta`, `ruta_id?`, paginado + `totales`) |
| `GET /api/v1/admin/reportes/ocupacion` | Ocupación por viaje sobre `vw_ocupacion_viaje` (`capacidad`, `ocupadas` vigentes, `porcentaje_ocupacion`, resumen agregado) |
| `GET /api/v1/admin/reportes/ingresos` | Ingresos netos en COP (`RN-REP-03`) sobre `vw_ingresos_pago`: `ingresos_brutos`, `reembolsos_aprobados` de pagos aprobados, `ingresos_netos` y `desglose_diario` (`ruta_id?`, `metodo?`) |
| `GET /api/v1/admin/reportes/cancelaciones-reembolsos` | Cancelaciones agrupadas por `(origen, regla_aplicada)` y reembolsos por `(estado, motivo)` |
| `GET /api/v1/admin/reportes/puntualidad` | Puntualidad de viajes `finalizado` (`salida_real <= salida_programada + 5 min` a tiempo) y conteo independiente de `cancelado` |
| `GET /api/v1/admin/alertas/viajes-en-riesgo` | Viajes `programado` o `en_curso` con retraso proyectado que invade el siguiente viaje no cancelado del mismo bus o conductor (`RN-VIA-10`, borde semiabierto `H10`) |
| `GET /api/v1/admin/reportes/resumen` | Tablero consolidado: KPIs del rango (por defecto últimos 30 días en Colombia) y conteo de alertas pendientes (`documentos_por_vencer` `RN-FLO-09`, `viajes_en_riesgo`, `pagos_en_revision`, `reembolsos_en_revision`) |

### Códigos de error

| `codigo` | HTTP | Cuándo |
|---|---|---|
| `RANGO_FECHAS_INVALIDO` | `422` | `fecha_desde > fecha_hasta` o amplitud mayor a 366 días |
| `VALIDACION` | `422` | Parámetros de fecha o filtros inválidos |
## Pagos y pasarela (`/api/v1`)

Módulo de cobros, emisión atómica de tiquetes (`E2`), webhook autenticado por HMAC (`RN-PAG-05`), verificación activa, manejo de casos anómalos (`E3`, `E8`, `E10`, `RN-PAG-10`), bandeja administrativa y worker `expirar_pagos` (`RN-PAG-13`).

### Adaptador común de pasarela y variables de entorno

- **Interfaz `PasarelaPagos`** ([app/gateways/base.py](app/gateways/base.py)): define `iniciar_pago`, `consultar_pago`, `verificar_firma_webhook` y `solicitar_reembolso`, instanciada mediante `obtener_pasarela()` ([app/gateways/factory.py](app/gateways/factory.py)). Toda respuesta persistida en `pago.respuesta_pasarela` se sanitiza eliminando datos de tarjeta o CVV (`RN-PAG-04`).
- **Simulador visual (`PASARELA_PROVIDER=simulador`)** ([app/gateways/simulador.py](app/gateways/simulador.py)): genera referencias `SIM-*` hacia el checkout web (`/simulador-pago/{referencia}` cuando se configura `FRONTEND_URL` o `SIMULADOR_CHECKOUT_BASE_URL`), permite simular aprobación/rechazo/monto inconsistente desde la interfaz y soporta `SIMULADOR_REEMBOLSO_FALLAR=true` para probar fallos de reembolso (`RN-CAN-10`).
- **Mercado Pago Checkout Pro (`PASARELA_PROVIDER=mercadopago`)** ([app/gateways/mercadopago.py](app/gateways/mercadopago.py)): crea preferencias en `/checkout/preferences` (`MERCADOPAGO_SANDBOX=true` usa `sandbox_init_point`), configura `back_urls` de retorno al checkout, agrega `source_news=webhooks` en `MERCADOPAGO_NOTIFICATION_URL` cuando usa `https://`, verifica pagos por API (`GET /v1/payments/search` y `/v1/payments/{id}`) y ejecuta reembolsos totales o parciales (`POST /v1/payments/{id}/refunds`).
- **Variables de entorno clave**:
  - `PASARELA_PROVIDER`: `simulador` (por defecto) o `mercadopago`.
  - `PASARELA_WEBHOOK_SECRET`: secreto HMAC-SHA256 para `/webhooks/pasarela`.
  - `MERCADOPAGO_ACCESS_TOKEN`, `MERCADOPAGO_WEBHOOK_SECRET`, `MERCADOPAGO_SANDBOX`, `MERCADOPAGO_CURRENCY_ID`, `MERCADOPAGO_NOTIFICATION_URL`.

### Firma de webhooks

- `POST /api/v1/webhooks/pasarela`: exige `X-Pasarela-Signature: sha256=<hex>` (`hmac.compare_digest` con `PASARELA_WEBHOOK_SECRET`).
- `POST /api/v1/webhooks/mercadopago`: exige `x-signature` (`ts=...,v1=...`) validada con `MERCADOPAGO_WEBHOOK_SECRET` sobre el manifesto `id:<data.id en minúsculas>;[request-id:<x-request-id>;]ts:<ts>;`, ignora eventos distintos de `payment` y consulta `GET /v1/payments/{id}` antes de confirmar el pago.

### Endpoints y etiquetas OpenAPI

| Método y ruta | Etiqueta | Acceso | Descripción |
|---|---|---|---|
| `POST /api/v1/compras/{compra_id}/pagos` | `Pagos` | Dueño | Inicia cobro (`tarjeta` o `pse`), verifica reserva vigente, límite `PAR-10` y ausencia de pago `pendiente` |
| `GET /api/v1/compras/{compra_id}/pagos` | `Pagos` | Dueño / Admin | Lista intentos ordenados con `puede_reintentar`, `intentos_restantes` y `pago_en_verificacion` |
| `GET /api/v1/pagos/{id}` | `Pagos` | Dueño / Admin | Detalle de pago sin datos sensibles |
| `GET /api/v1/pagos/por-referencia/{referencia}` | `Pagos` | Dueño / Admin | Consulta detalle de pago por `referencia_externa` para retomar el checkout |
| `POST /api/v1/pagos/por-referencia/{referencia}/simular` | `Pagos` | Dueño / Admin | Ejecuta aprobación/rechazo/monto inconsistente firmado cuando `PASARELA_PROVIDER=simulador` |
| `POST /api/v1/pagos/{id}/verificar` | `Pagos` | Dueño / Admin | Consulta activamente la pasarela configurada y confirma el pago si ya fue aprobado/rechazado |
| `POST /api/v1/webhooks/pasarela` | `Webhooks` | Firma HMAC | Procesa de forma idempotente aprobaciones y rechazos del simulador (`E2`, `E3`, `E8`, `E10`, `RN-PAG-10`) |
| `POST /api/v1/webhooks/mercadopago` | `Webhooks` | Firma `x-signature` | Receptor nativo de Webhooks v2 de Mercado Pago |
| `GET /api/v1/admin/pagos/en-revision` | `Pagos - admin` | `administrador` | Bandeja paginada (`creado_en ASC`) indicando `monto_inconsistente` o `pago_duplicado` |
| `POST /api/v1/admin/pagos/{id}/validar` | `Pagos - admin` | `administrador` | Valida pago `monto_inconsistente` (`E2` o reembolso `pago_tardio` `E8`) |
| `POST /api/v1/admin/pagos/{id}/descartar` | `Pagos - admin` | `administrador` | Descarta pago `monto_inconsistente` (`rechazado`) y crea reembolso por `monto_pasarela` |

### Casos anómalos y worker `expirar_pagos`

- **`E3` (rechazos y agotamiento `PAR-10`)**: los rechazos previos mantienen la reserva activa para reintento; al alcanzar `pago_intentos_max`, la reserva pasa a `liberada` (`intentos_agotados`), la compra a `abandonada` y las sillas a `disponible`.
- **`E8` (pago tardío)**: aprobación cuando la reserva ya cerró sin otro pago aprobado -> pago `aprobado`, sin tiquetes (`compra.pagada_en` queda `NULL`), reembolso `pendiente` con motivo `pago_tardio`.
- **`RN-PAG-10` (monto inconsistente)**: si `monto_pasarela != compra.total`, el pago pasa a `en_revision` para que el administrador decida validar o descartar (reembolso `monto_inconsistente`).
- **`E10` (pago duplicado)**: segunda aprobación sobre una compra ya pagada -> pago a `en_revision` y reembolso automático `pago_duplicado`; bloqueado para `/validar` y `/descartar` (`409 PAGO_DUPLICADO_SOLO_REEMBOLSO`).
- **Worker `expirar_pagos` (`RN-PAG-13`)**: [app/workers/jobs/expirar_pagos.py](app/workers/jobs/expirar_pagos.py) conectado en [app/workers/registry.py](app/workers/registry.py) consulta `consultar_pago` fuera de transacción antes de cerrar pagos vencidos como `expirado` o aplicar `E2`/`E3`/`E8`/`E10`.

## Sesiones y verificación (`/api/v1/auth`)

- **Sesiones revocables (`RN-CUE-09`, `RN-CUE-11`)**: `POST /api/v1/auth/login` y `POST /api/v1/auth/refresh` entregan `access_token` + `refresh_token`, guardando únicamente el digest SHA-256 en `sesion` con vigencia `token_refresh_dias` (`PAR-14`). `POST /auth/logout` revoca el refresh token actual (`204`), `POST /auth/logout-all` revoca todas las sesiones del usuario autenticado (`204`), y `password/change`, `password/reset` e inactivación administrativa revocan sesiones activas.
- **Verificación de correo (`RN-CUE-14`, `PAR-13`)**: `POST /auth/register` registra en estado `pendiente_verificacion` y encola correo `registro`. `POST /auth/login` con contraseña correcta antes de verificar devuelve `403 CORREO_NO_VERIFICADO` (con contraseña incorrecta mantiene `401 "Credenciales inválidas"`). `POST /auth/verify-email` consume el token atómicamente y `POST /auth/resend-verification` reenvía enlace con respuesta `202` genérica.
- **Rate limiting por IP (`RN-CUE-15`)**: limitador por ventana deslizante ([app/core/rate_limit.py](app/core/rate_limit.py)) aplicado a `login`, `register`, `password/forgot` y `resend-verification`, configurado con `RATE_LIMIT_ENABLED`, `RATE_LIMIT_AUTH_PER_MINUTE` y `TRUSTED_PROXY_IPS`, devolviendo `429 TOO_MANY_REQUESTS` + `Retry-After`.

## Notificaciones (`/api/v1`, worker `enviar_notificaciones`)

- Cola transaccional `notificacion` ([app/services/notificacion_service.py](app/services/notificacion_service.py)) con plantillas en español para los 7 eventos (`registro`, `recuperacion`, `compra_confirmada`, `cancelacion`, `reembolso`, `viaje_cancelado`, `viaje_reprogramado`), sin revertir operaciones ante fallos de correo ni exponer contraseñas o datos de tarjeta.
- Transporte desacoplado en [app/services/email_sender.py](app/services/email_sender.py): `EMAIL_PROVIDER=smtp` (local con Mailpit usando `SMTP_HOST`/`SMTP_PORT`) o `EMAIL_PROVIDER=brevo` vía API REST HTTPS (`BREVO_API_KEY`, `EMAIL_FROM`, `EMAIL_FROM_NAME`) para entornos donde SMTP está bloqueado (p. ej. Render gratuito).
- El worker [app/workers/jobs/enviar_notificaciones.py](app/workers/jobs/enviar_notificaciones.py) procesa lotes de 50 con `FOR UPDATE SKIP LOCKED`, reintenta hasta 3 veces antes de marcar `fallida` y limpia enlaces con token en `notificacion.carga` (`{"enviado": true}`) tras confirmar el envío (`RN-NOT-03`).

## Workers, modo embebido y cron interno

- **Proceso dedicado (Docker local):** `python -m app.workers.runner` ejecuta periódicamente `expirar_reservas`, `expirar_pagos`, `reintentar_reembolsos`, `enviar_notificaciones`, `alertas_operativas` y `conciliacion` usando *advisory locks* de PostgreSQL.
- **Modo embebido (despliegue en un único servicio):** activando `EMBEDDED_WORKER_ENABLED=true` (`EMBEDDED_WORKER_TICK_SECONDS=5.0`), el `lifespan` de [app/main.py](app/main.py) inicia el ciclo en segundo plano dentro de FastAPI.
- **Disparo por cron externo (`POST /api/v1/internal/cron/tick`):** protegido con `X-Cron-Secret` en tiempo constante (`CRON_SECRET`; `503` si falta configurar y `401` si es inválido) y filtro opcional `?job=<nombre>`.

## Auditoría y conciliación (`/api/v1/admin`)

- **Auditoría inmutable (`RN-AUD-01` a `03`)**: [app/services/auditoria_service.py](app/services/auditoria_service.py) registra eventos relevantes dentro de la transacción sanitizando claves sensibles, protegida por `trg_auditoria_inmutable` (`TI003`) y permisos de `trans_inter_app`, y consultable vía `GET /api/v1/admin/auditoria`.
- **Conciliación (`05` §10)**: [app/services/conciliacion_service.py](app/services/conciliacion_service.py) expone `GET /api/v1/admin/conciliacion` (`C1`–`C8`) y el job horario [app/workers/jobs/conciliacion.py](app/workers/jobs/conciliacion.py) registra alertas en `auditoria` (`actor_tipo = 'sistema'`) cuando detecta anomalías.

## Tiquetes, abordaje, cancelaciones y reembolsos (`/api/v1`)

Módulo transaccional final del Bloque 2 (`Cache-Control: no-store`): consulta de tiquetes con QR PNG (`segno`), validación de abordaje (`PAR-08`), cancelación voluntaria en 2 pasos (`E5`), cancelación completa de viaje con ventas (`E6`, `H8`), cambio de conductor (`RN-VIA-13`), resolución manual de reembolsos y worker `reintentar_reembolsos` (`PAR-11`).

### Endpoints

| Método y ruta | Etiqueta | Acceso | Descripción |
|---|---|---|---|
| `GET /api/v1/mis-tiquetes` | `Tiquetes` | Autenticado | Lista paginada de tiquetes propios (`estado`, `viaje_id`) |
| `GET /api/v1/tiquetes/{id}` | `Tiquetes` | Dueño / Admin | Detalle con itinerario estimado de `parada_ruta` (`RN-TIQ-09`) |
| `GET /api/v1/tiquetes/{id}/qr` | `Tiquetes` | Dueño / Admin | Imagen `image/png` del código QR único del tiquete |
| `GET /api/v1/tiquetes/{id}/cancelacion/preview` | `Tiquetes` | Dueño | Paso 1 `E5`: calcula `regla_aplicada`, `%` y `valor_reembolso` (`ROUND_HALF_UP`) |
| `POST /api/v1/tiquetes/{id}/cancelar` | `Tiquetes` | Dueño | Paso 2 `E5`: cancela tiquete, libera silla, recalcula compra y encola reembolso si `> 0` |
| `POST /api/v1/operacion/abordaje/validar` | `Abordaje` | `operador` / `admin` | Valida QR dentro de `abordaje_ventana_min` (`PAR-08`) pasando de `emitido` a `abordado` |
| `GET /api/v1/operacion/viajes/{viaje_id}/tiquetes` | `Abordaje` | `operador` / `admin` | Lista de pasajeros/abordaje del viaje (`estado`, `q`) |
| `POST /api/v1/admin/viajes/{viaje_id}/cancelar` | `Viajes - admin` | `administrador` | Extensión `E6`: libera reservas activas, reembolsa emitidos al `100 %` y bloquea si hay `abordado` |
| `PATCH /api/v1/admin/viajes/{viaje_id}/conductor` | `Viajes - admin` | `administrador` | Reasigna conductor apto sin cruce ni exceso `PAR-16` aun en viajes con ventas (`RN-VIA-13`) |
| `GET /api/v1/admin/reembolsos` | `Reembolsos - admin` | `administrador` | Bandeja paginada con filtros `estado`, `motivo`, `pago_id`, `compra_id` |
| `POST /api/v1/admin/reembolsos/{id}/resolver` | `Reembolsos - admin` | `administrador` | Resolución manual (`aprobar` / `anular`) sobre reembolsos `en_revision` (incluyendo cierre `E10`) |

### Códigos de error principales

| `codigo` | HTTP | Cuándo |
|---|---|---|
| `TIQUETE_NO_ENCONTRADO` | `404` | El tiquete o QR no existe o pertenece a otro usuario |
| `REEMBOLSO_NO_ENCONTRADO` | `404` | El reembolso no existe |
| `ABORDAJE_FUERA_DE_ESTADO` | `409` | El viaje no está `programado` |
| `VENTANA_ABORDAJE_NO_ABIERTA` | `409` | Faltan más de `PAR-08` min para `salida_programada` |
| `TIQUETE_YA_ABORDADO` | `409` | Segunda validación del mismo código QR |
| `TIQUETE_NO_VALIDO_ABORDAJE` | `409` | Tiquete `cancelado`, `cancelado_por_empresa` o `no_presentado` |
| `TIQUETE_NO_CANCELABLE` | `409` | Tiquete no `emitido`, viaje no `programado` o salida ya pasada |
| `VIAJE_CON_TIQUETES_ABORDADOS` | `409` | `E6` rechazado por tener tiquetes en estado `abordado` |
| `REEMBOLSO_SUPERA_COBRADO` | `409` | `TI014`: reembolsos acumulados exceden `pago.monto_pasarela` |
| `REEMBOLSO_NO_EN_REVISION` | `409` | Resolución manual sobre reembolso que no está `en_revision` |

- **Worker `reintentar_reembolsos` (`PAR-11`)**: [app/workers/jobs/reintentar_reembolsos.py](app/workers/jobs/reintentar_reembolsos.py) conectado en [app/workers/registry.py](app/workers/registry.py) selecciona lotes de 50 reembolsos `pendiente`/`fallido` con `FOR UPDATE SKIP LOCKED`, transiciona a `solicitado` antes de llamar a `PasarelaPagos.solicitar_reembolso(...)`, escala a `en_revision` al alcanzar `reembolso_reintentos_max` y cierra pagos `pago_duplicado` (`en_revision` -> `rechazado`) al aprobarse.

## Pruebas automáticas y lint

Las pruebas usan `trans_inter_test` mediante `TEST_DATABASE_URL` (dueño) y `TEST_DATABASE_URL_APP` (rol restringido `trans_inter_app`, documentadas en `.env.example`). Si en tu `.env` local activaste `mercadopago` o `brevo`, fija los proveedores de prueba en la sesión antes de correr toda la batería heredada:

```powershell
$env:PASARELA_PROVIDER = 'simulador'
$env:EMAIL_PROVIDER = 'smtp'
python -m ruff check app tests
python -m pytest -v
```

## Relación con los demás repositorios

| Repositorio | Responsabilidad |
|---|---|
| `Trans-Inter-backend` | API REST, lógica de negocio y persistencia de datos |
| `Trans-Inter-frontend` | Interfaz web y experiencia de usuario |
| `Trans-Inter-infra` | Infraestructura, Docker Compose, scripts y documentación arquitectónica |
| `.github` | Plantillas, convenciones y normas compartidas de la organización |

---

**Trans-Inter** — Plataforma de Transporte Intermunicipal.