from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ZONA_BOGOTA = ZoneInfo("America/Bogota")

_reloj_actual: Callable[[], datetime] | None = None


def fijar_reloj(reloj: Callable[[], datetime] | None) -> None:
    """Permite inyectar un reloj determinista en pruebas y restaurarlo con None."""
    global _reloj_actual
    _reloj_actual = reloj


def ahora_utc() -> datetime:
    """Devuelve el instante actual en UTC o el provisto por el reloj inyectado."""
    if _reloj_actual is not None:
        instante = _reloj_actual()
        return instante if instante.tzinfo is not None else instante.replace(tzinfo=UTC)
    return datetime.now(UTC)


def fecha_bogota(instante: datetime) -> date:
    """Convierte un instante aware (o UTC si es naive) a su fecha en America/Bogota."""
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=UTC)
    return instante.astimezone(ZONA_BOGOTA).date()


def hoy_bogota() -> date:
    """Devuelve la fecha de hoy en America/Bogota (dependencia inyectable en FastAPI)."""
    return fecha_bogota(ahora_utc())


def rango_dia_bogota_utc(fecha: date) -> tuple[datetime, datetime]:
    """Convierte un día calendario en America/Bogota al rango semiabierto [inicio, fin) en UTC."""
    inicio = datetime.combine(fecha, time.min, tzinfo=ZONA_BOGOTA).astimezone(UTC)
    fin = datetime.combine(
        fecha + timedelta(days=1), time.min, tzinfo=ZONA_BOGOTA
    ).astimezone(UTC)
    return inicio, fin
