from app.core.config import get_settings
from app.gateways.base import PasarelaPagos
from app.gateways.simulador import PasarelaSimulador


def obtener_pasarela(
    provider: str | None = None,
    *,
    webhook_secret: str | None = None,
) -> PasarelaPagos:
    """Instancia la implementación configurada de PasarelaPagos (RN-PAG-11)."""
    settings = get_settings()
    nombre = (provider if provider is not None else settings.pasarela_provider).strip().lower()
    secreto = (
        webhook_secret
        if webhook_secret is not None
        else settings.pasarela_webhook_secret
    )

    if nombre == "simulador":
        return PasarelaSimulador(
            webhook_secret=secreto,
            base_url=settings.simulador_url_pago_base,
            reembolso_fallar=settings.simulador_reembolso_fallar,
        )

    raise ValueError(f"Proveedor de pasarela desconocido: {nombre!r}.")
