import time
from collections.abc import Callable, Sequence
from typing import TypeVar

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import ErrorNegocio, obtener_sqlstate, traducir_error_db

T = TypeVar("T")

_RETENTABLES_SQLSTATE = ("40P01", "40001")
_BACKOFF_POR_DEFECTO = (0.05, 0.15, 0.35)


def ejecutar_transaccion(
    session_factory: Callable[[], Session],
    fn: Callable[[Session], T],
    *,
    lock_timeout_ms: int = 5000,
    max_reintentos: int = 3,
    backoff_segundos: Sequence[float] = _BACKOFF_POR_DEFECTO,
) -> T:
    """Ejecuta una unidad de trabajo transaccional con lock_timeout y reintentos 40P01/40001."""
    if lock_timeout_ms <= 0:
        raise ValueError("lock_timeout_ms debe ser positivo.")
    if max_reintentos < 1:
        raise ValueError("max_reintentos debe ser al menos 1.")

    intento = 0
    while True:
        db = session_factory()
        try:
            db.execute(text(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'"))
            resultado = fn(db)
            db.commit()
            return resultado
        except ErrorNegocio:
            db.rollback()
            raise
        except DBAPIError as error:
            db.rollback()
            sqlstate = obtener_sqlstate(error)
            if sqlstate in _RETENTABLES_SQLSTATE and intento < max_reintentos - 1:
                espera = (
                    backoff_segundos[min(intento, len(backoff_segundos) - 1)]
                    if backoff_segundos
                    else 0.0
                )
                intento += 1
                if espera > 0:
                    time.sleep(espera)
                continue
            raise traducir_error_db(error) from error
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


class _SessionNoCloseProxy:
    """Adapta una sesión existente (p. ej. SAVEPOINT en pruebas) para ejecutar_transaccion."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._nested = (
            session.begin_nested()
            if getattr(session, "join_transaction_mode", None) == "create_savepoint"
            else None
        )

    def __getattr__(self, name: str):
        return getattr(self._session, name)

    def commit(self) -> None:
        if self._nested is not None:
            if self._nested.is_active:
                self._nested.commit()
        else:
            self._session.commit()

    def rollback(self) -> None:
        if self._nested is not None:
            if self._nested.is_active:
                self._nested.rollback()
        else:
            self._session.rollback()

    def close(self) -> None:
        self._nested = None


def ejecutar_en_contexto(
    db: Session | None,
    session_factory: Callable[[], Session] | None,
    fn: Callable[[Session], T],
    *,
    lock_timeout_ms: int = 5000,
    max_reintentos: int = 3,
    backoff_segundos: Sequence[float] = _BACKOFF_POR_DEFECTO,
) -> T:
    """Ejecuta fn dentro de ejecutar_transaccion usando session_factory o proxy sobre db."""
    if session_factory is not None:
        return ejecutar_transaccion(
            session_factory,
            fn,
            lock_timeout_ms=lock_timeout_ms,
            max_reintentos=max_reintentos,
            backoff_segundos=backoff_segundos,
        )
    assert db is not None
    return ejecutar_transaccion(
        lambda: _SessionNoCloseProxy(db),  # type: ignore[arg-type]
        fn,
        lock_timeout_ms=lock_timeout_ms,
        max_reintentos=max_reintentos,
        backoff_segundos=backoff_segundos,
    )
