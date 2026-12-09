from app.core.config import get_settings
from app.gateways.base import PasarelaPagos
from app.gateways.mercadopago import PasarelaMercadoPago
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

    if nombre == "mercadopago":
        return PasarelaMercadoPago(
            access_token=settings.mercadopago_access_token or "",
            frontend_url=settings.frontend_url,
            webhook_secret=settings.mercadopago_webhook_secret,
            sandbox=settings.mercadopago_sandbox,
            currency_id=settings.mercadopago_currency_id,
            notification_url=settings.mercadopago_notification_url,
            api_base_url=settings.mercadopago_api_base_url,
        )

    raise ValueError(f"Proveedor de pasarela desconocido: {nombre!r}.")
