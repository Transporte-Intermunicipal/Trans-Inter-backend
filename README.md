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
│   ├── models/             # Modelos ORM de SQLAlchemy
│   ├── schemas/            # Esquemas de validación Pydantic
│   ├── routes/             # Endpoints de la API
│   ├── services/           # Lógica de negocio
│   └── main.py             # Punto de entrada de FastAPI
│
├── alembic/
│   ├── versions/           # Historial de migraciones
│   └── env.py              # Configuración de Alembic
│
├── bd/
│   ├── sql/                # Scripts SQL
│   └── seed.py             # Datos iniciales
│
├── .env.example            # Plantilla de variables de entorno
├── .gitignore
├── alembic.ini             # Configuración de Alembic
├── requirements.txt        # Dependencias de Python
└── README.md
```

*Nota: La estructura representa la organización prevista del backend y debe mantenerse sincronizada con los directorios realmente existentes.*

## Convenciones y seguridad

Para mantener la calidad y consistencia del código, todos los colaboradores deben seguir las normas establecidas por la organización.

- Consulta la [Guía de Contribución](https://github.com/Transporte-Intermunicipal/.github/blob/main/CONTRIBUTING.md).
- Utiliza las convenciones de ramas establecidas (`main` y `develop`).
- Sigue el estándar **Conventional Commits** para los mensajes de confirmación.
- Realiza los cambios mediante ramas de trabajo y Pull Requests.
- Incluye migraciones cuando se modifique el esquema de la base de datos.
- No subas archivos `.env`, contraseñas, tokens ni credenciales reales.
- Documenta los nuevos endpoints y funcionalidades cuando corresponda.

## Relación con los demás repositorios

| Repositorio | Responsabilidad |
|---|---|
| `Trans-Inter-backend` | API REST, lógica de negocio y persistencia de datos |
| `Trans-Inter-frontend` | Interfaz web y experiencia de usuario |
| `Trans-Inter-infra` | Infraestructura, Docker Compose, scripts y documentación arquitectónica |
| `.github` | Plantillas, convenciones y normas compartidas de la organización |

---

**Trans-Inter** — Plataforma de Transporte Intermunicipal.