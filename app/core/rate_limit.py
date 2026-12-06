import math
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Protocol

from fastapi import Request

from app.core.config import get_settings
from app.core.errors import ErrorNegocio


class RateLimiterBackend(Protocol):
    """Interfaz común de limitador por ventana deslizante (intercambiable a Redis)."""

    def verificar_y_registrar(
        self,
        clave: str,
        *,
        limite: int,
        ventana_segundos: int,
        ahora: float,
    ) -> tuple[bool, int]: ...

    def reset(self) -> None: ...


class InMemorySlidingWindowLimiter:
    """Limitador por IP en memoria mediante ventana deslizante thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def verificar_y_registrar(
        self,
        clave: str,
        *,
        limite: int,
        ventana_segundos: int,
        ahora: float,
    ) -> tuple[bool, int]:
        if limite <= 0:
            return False, max(1, ventana_segundos)
        corte = ahora - ventana_segundos
        with self._lock:
            cola = self._buckets.setdefault(clave, deque())
            while cola and cola[0] <= corte:
                cola.popleft()
            if len(cola) >= limite:
                restante = max(1, math.ceil(ventana_segundos - (ahora - cola[0])))
                return False, restante
            cola.append(ahora)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


_backend: RateLimiterBackend = InMemorySlidingWindowLimiter()
_reloj_epoch: Callable[[], float] = time.monotonic


def obtener_rate_limiter() -> RateLimiterBackend:
    return _backend


def configurar_rate_limiter(
    *,
    backend: RateLimiterBackend | None = None,
    reloj: Callable[[], float] | None = None,
) -> None:
    """Permite sustituir backend o reloj (útil para Redis o pruebas deterministas)."""
    global _backend, _reloj_epoch
    if backend is not None:
        _backend = backend
    _reloj_epoch = reloj if reloj is not None else time.monotonic


def resetear_rate_limiter() -> None:
    _backend.reset()


def obtener_ip_cliente(request: Request) -> str:
    """Obtiene la IP del cliente respetando X-Forwarded-For solo si proviene de proxy confiable."""
    directa = request.client.host if request.client and request.client.host else "unknown"
    proxies_raw = get_settings().trusted_proxy_ips
    proxies = {p.strip() for p in proxies_raw.split(",") if p.strip()}
    if directa in proxies:
        xff = request.headers.get("X-Forwarded-For", "")
        if xff.strip():
            primera = xff.split(",")[0].strip()
            if primera:
                return primera[:45]
    return directa[:45]


def exigir_rate_limit_auth(request: Request) -> None:
    """Aplica rate limiting por IP en endpoints sensibles de autenticación (RN-CUE-15)."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return

    ip = obtener_ip_cliente(request)
    clave = f"{request.url.path}:{ip}"
    permitido, retry_after = _backend.verificar_y_registrar(
        clave,
        limite=int(settings.rate_limit_auth_per_minute),
        ventana_segundos=60,
        ahora=_reloj_epoch(),
    )
    if not permitido:
        raise ErrorNegocio(
            codigo="TOO_MANY_REQUESTS",
            detail="Demasiadas solicitudes. Intenta nuevamente en unos segundos.",
            status=429,
            headers={"Retry-After": str(retry_after)},
        )
