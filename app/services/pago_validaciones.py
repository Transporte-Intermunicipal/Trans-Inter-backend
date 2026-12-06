import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

_CLAVES_SENSIBLES = frozenset(
    {
        "card_number",
        "numero_tarjeta",
        "cvv",
        "cvc",
        "pan",
        "token_tarjeta",
        "card_cvv",
        "card_pan",
        "security_code",
    }
)


def _es_clave_sensible(clave: object) -> bool:
    if not isinstance(clave, str):
        return False
    normalizada = clave.strip().lower().replace("-", "_").replace(" ", "_")
    return normalizada in _CLAVES_SENSIBLES


def sanitizar_respuesta_pasarela(data: Any) -> Any:
    """Elimina recursivamente claves de tarjeta o CVV antes de persistir JSONB (RN-PAG-04)."""
    if isinstance(data, dict):
        limpio: dict[str, Any] = {}
        for clave, valor in data.items():
            if _es_clave_sensible(clave):
                continue
            limpio[str(clave)] = sanitizar_respuesta_pasarela(valor)
        return limpio
    if isinstance(data, list):
        return [sanitizar_respuesta_pasarela(item) for item in data]
    return data


def _asegurar_utc(valor: datetime) -> datetime:
    if valor.tzinfo is None:
        return valor.replace(tzinfo=UTC)
    return valor.astimezone(UTC)


def calcular_expiracion_pago(
    creado_en: datetime,
    reserva_fecha_expiracion: datetime,
    *,
    gracia_min: int,
    espera_max_min: int,
) -> datetime:
    """Calcula MIN(reserva.fecha_expiracion + PAR-02, creado_en + PAR-19) en UTC."""
    creado_utc = _asegurar_utc(creado_en)
    reserva_utc = _asegurar_utc(reserva_fecha_expiracion)
    limite_gracia = reserva_utc + timedelta(minutes=int(gracia_min))
    limite_espera = creado_utc + timedelta(minutes=int(espera_max_min))
    return min(limite_gracia, limite_espera)


def generar_codigo_tiquete() -> str:
    """Genera un código único URL-safe de 24 caracteres (>140 bits de entropía)."""
    return secrets.token_urlsafe(18)


def monto_es_consistente(
    monto_pasarela: Decimal | float | str,
    total_compra: Decimal | int | str,
) -> bool:
    """Compara exactamente monto_pasarela == compra.total incluyendo centavos (RN-PAG-10)."""
    return Decimal(str(monto_pasarela)) == Decimal(str(total_compra))
