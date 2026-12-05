from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio, obtener_nombre_restriccion
from app.models import Ruta, Terminal, Viaje
from app.schemas.catalogo import TerminalIn, TerminalUpdate
from app.services.catalogo_validaciones import normalizar_texto
from app.utils.paginacion import Paginacion


def _escapar_like(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def listar_terminales(
    db: Session,
    paginacion: Paginacion,
    *,
    solo_activas: bool,
    estado: str | None = None,
    ciudad: str | None = None,
    q: str | None = None,
) -> tuple[list[Terminal], int]:
    """Lista terminales con filtros y orden determinista (ciudad, nombre, id)."""
    filtros = []
    if solo_activas:
        filtros.append(Terminal.estado == "activa")
    elif estado is not None:
        filtros.append(Terminal.estado == estado)

    if ciudad:
        ciudad_norm = normalizar_texto(ciudad)
        if ciudad_norm:
            filtros.append(func.lower(Terminal.ciudad) == ciudad_norm.lower())

    if q:
        q_norm = normalizar_texto(q)
        if q_norm:
            patron = f"%{_escapar_like(q_norm)}%"
            filtros.append(Terminal.nombre.ilike(patron, escape="\\"))

    total = db.scalar(
        select(func.count()).select_from(Terminal).where(*filtros)
    ) or 0

    items = list(
        db.scalars(
            select(Terminal)
            .where(*filtros)
            .order_by(Terminal.ciudad.asc(), Terminal.nombre.asc(), Terminal.id.asc())
            .offset(paginacion.offset)
            .limit(paginacion.limit)
        ).all()
    )
    return items, int(total)


def obtener_terminal(
    db: Session,
    terminal_id: int,
    *,
    solo_activas: bool,
) -> Terminal:
    """Obtiene el detalle de una terminal o lanza 404."""
    terminal = db.get(Terminal, terminal_id)
    if terminal is None or (solo_activas and terminal.estado != "activa"):
        raise ErrorNegocio(
            codigo="TERMINAL_NO_ENCONTRADA",
            detail="Terminal no encontrada.",
            status=404,
        )
    return terminal


def _traducir_error_integridad_terminal(error: IntegrityError) -> ErrorNegocio:
    restriccion = obtener_nombre_restriccion(error)
    if restriccion == "uq_terminal_ciudad_nombre":
        return ErrorNegocio(
            codigo="TERMINAL_DUPLICADA",
            detail="Ya existe una terminal con ese nombre en la misma ciudad.",
            status=409,
        )
    if restriccion and restriccion.startswith("ck_"):
        return ErrorNegocio(
            codigo="VALIDACION",
            detail="Los datos de la terminal incumplen las restricciones del sistema.",
            status=422,
        )
    return ErrorNegocio(
        codigo="VALIDACION",
        detail="Error de integridad al guardar la terminal.",
        status=422,
    )


def _verificar_duplicado_terminal(
    db: Session,
    ciudad: str,
    nombre: str,
    *,
    excluir_id: int | None = None,
) -> None:
    stmt = select(Terminal.id).where(
        func.lower(Terminal.ciudad) == ciudad.lower(),
        func.lower(Terminal.nombre) == nombre.lower(),
    )
    if excluir_id is not None:
        stmt = stmt.where(Terminal.id != excluir_id)

    if db.scalar(stmt.limit(1)) is not None:
        raise ErrorNegocio(
            codigo="TERMINAL_DUPLICADA",
            detail="Ya existe una terminal con ese nombre en la misma ciudad.",
            status=409,
        )


def crear_terminal(db: Session, datos: TerminalIn) -> Terminal:
    """Crea una nueva terminal en estado activa."""
    _verificar_duplicado_terminal(db, datos.ciudad, datos.nombre)

    terminal = Terminal(
        nombre=datos.nombre,
        ciudad=datos.ciudad,
        departamento=datos.departamento,
        direccion=datos.direccion,
        estado="activa",
    )
    try:
        db.add(terminal)
        db.commit()
        db.refresh(terminal)
        return terminal
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_terminal(error) from error


def editar_terminal(
    db: Session,
    terminal_id: int,
    datos: TerminalUpdate,
) -> Terminal:
    """Edita parcialmente los datos de una terminal existente."""
    terminal = db.scalar(
        select(Terminal).where(Terminal.id == terminal_id).with_for_update()
    )
    if terminal is None:
        raise ErrorNegocio(
            codigo="TERMINAL_NO_ENCONTRADA",
            detail="Terminal no encontrada.",
            status=404,
        )

    nueva_ciudad = datos.ciudad if datos.ciudad is not None else terminal.ciudad
    nuevo_nombre = datos.nombre if datos.nombre is not None else terminal.nombre

    _verificar_duplicado_terminal(
        db,
        nueva_ciudad,
        nuevo_nombre,
        excluir_id=terminal.id,
    )

    if datos.nombre is not None:
        terminal.nombre = datos.nombre
    if datos.ciudad is not None:
        terminal.ciudad = datos.ciudad
    if datos.departamento is not None:
        terminal.departamento = datos.departamento
    if datos.direccion is not None:
        terminal.direccion = datos.direccion

    try:
        db.commit()
        db.refresh(terminal)
        return terminal
    except IntegrityError as error:
        db.rollback()
        raise _traducir_error_integridad_terminal(error) from error


def cambiar_estado_terminal(
    db: Session,
    terminal_id: int,
    nuevo_estado: str,
) -> Terminal:
    """Activa o desactiva una terminal validando dependencias futuras."""
    terminal = db.scalar(
        select(Terminal).where(Terminal.id == terminal_id).with_for_update()
    )
    if terminal is None:
        raise ErrorNegocio(
            codigo="TERMINAL_NO_ENCONTRADA",
            detail="Terminal no encontrada.",
            status=404,
        )

    if terminal.estado == nuevo_estado:
        return terminal

    if nuevo_estado == "inactiva":
        viajes_futuros = (
            db.scalar(
                select(func.count(Viaje.id))
                .join(Ruta, Ruta.id == Viaje.ruta_id)
                .where(
                    or_(
                        Ruta.terminal_origen_id == terminal_id,
                        Ruta.terminal_destino_id == terminal_id,
                    ),
                    Viaje.estado == "programado",
                    Viaje.salida_programada > func.now(),
                )
            )
            or 0
        )
        if viajes_futuros > 0:
            raise ErrorNegocio(
                codigo="TERMINAL_CON_VIAJES_FUTUROS",
                detail="La terminal tiene viajes futuros programados.",
                status=409,
                detalles={"viajes_futuros": int(viajes_futuros)},
            )

        rutas_activas = (
            db.scalar(
                select(func.count(Ruta.id)).where(
                    or_(
                        Ruta.terminal_origen_id == terminal_id,
                        Ruta.terminal_destino_id == terminal_id,
                    ),
                    Ruta.estado == "activa",
                )
            )
            or 0
        )
        if rutas_activas > 0:
            raise ErrorNegocio(
                codigo="TERMINAL_CON_RUTAS_ACTIVAS",
                detail="La terminal tiene rutas activas asociadas.",
                status=409,
                detalles={"rutas_activas": int(rutas_activas)},
            )

    terminal.estado = nuevo_estado
    db.commit()
    db.refresh(terminal)
    return terminal
