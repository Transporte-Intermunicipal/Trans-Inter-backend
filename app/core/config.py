
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuración central de la aplicación."""

    frontend_url: str = Field(
        default="http://localhost:5173",
        validation_alias="FRONTEND_URL",
    )
    smtp_host: str = Field(
        default="localhost",
        validation_alias="SMTP_HOST",
    )
    smtp_port: int = Field(
        default=1025,
        validation_alias="SMTP_PORT",
    )
    smtp_from: str = Field(
        default="noreply@transinter.com",
        validation_alias="SMTP_FROM",
    )
    email_provider: str = Field(
        default="smtp",
        validation_alias="EMAIL_PROVIDER",
    )
    email_from: str = Field(
        default="noreply@transinter.com",
        validation_alias="EMAIL_FROM",
    )
    email_from_name: str = Field(
        default="VÍA · Trans-Inter",
        validation_alias="EMAIL_FROM_NAME",
    )
    brevo_api_key: str | None = Field(
        default=None,
        validation_alias="BREVO_API_KEY",
    )
    brevo_api_url: str = Field(
        default="https://api.brevo.com/v3/smtp/email",
        validation_alias="BREVO_API_URL",
    )


    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Base de datos
    database_url: str = Field(validation_alias="DATABASE_URL")
    test_database_url: str | None = Field(
        default=None,
        validation_alias="TEST_DATABASE_URL",
    )
    test_database_url_app: str | None = Field(
        default=None,
        validation_alias="TEST_DATABASE_URL_APP",
    )

    # Seguridad y autenticación
    secret_key: str = Field(validation_alias="SECRET_KEY")
    algorithm: str = Field(default="HS256", validation_alias="ALGORITHM")
    access_token_expire_minutes: int = Field(
        default=30,
        validation_alias="ACCESS_TOKEN_EXPIRE_MINUTES",
    )

    # Aplicación
    environment: str = Field(
        default="development",
        validation_alias="ENVIRONMENT",
    )
    cors_origins: str = Field(
        default="http://localhost:5173",
        validation_alias="CORS_ORIGINS",
    )

    # Pasarela de pagos
    pasarela_provider: str = Field(
        default="simulador",
        validation_alias="PASARELA_PROVIDER",
    )
    pasarela_webhook_secret: str = Field(
        default="dev-pasarela-webhook-secret",
        validation_alias="PASARELA_WEBHOOK_SECRET",
    )
    mercadopago_access_token: str | None = Field(
        default=None,
        validation_alias="MERCADOPAGO_ACCESS_TOKEN",
    )
    mercadopago_webhook_secret: str | None = Field(
        default=None,
        validation_alias="MERCADOPAGO_WEBHOOK_SECRET",
    )
    mercadopago_sandbox: bool = Field(
        default=True,
        validation_alias="MERCADOPAGO_SANDBOX",
    )
    mercadopago_currency_id: str = Field(
        default="COP",
        validation_alias="MERCADOPAGO_CURRENCY_ID",
    )
    mercadopago_notification_url: str | None = Field(
        default=None,
        validation_alias="MERCADOPAGO_NOTIFICATION_URL",
    )
    mercadopago_api_base_url: str = Field(
        default="https://api.mercadopago.com",
        validation_alias="MERCADOPAGO_API_BASE_URL",
    )
    simulador_checkout_base_url: str | None = Field(
        default=None,
        validation_alias="SIMULADOR_CHECKOUT_BASE_URL",
    )
    simulador_reembolso_fallar: bool = Field(
        default=False,
        validation_alias="SIMULADOR_REEMBOLSO_FALLAR",
    )

    # Worker embebido y cron externo (Render gratis / despliegue en un solo servicio)
    embedded_worker_enabled: bool = Field(
        default=False,
        validation_alias="EMBEDDED_WORKER_ENABLED",
    )
    embedded_worker_tick_seconds: float = Field(
        default=5.0,
        validation_alias="EMBEDDED_WORKER_TICK_SECONDS",
    )
    cron_secret: str | None = Field(
        default=None,
        validation_alias="CRON_SECRET",
    )

    # Rate limiting (RN-CUE-15)
    rate_limit_enabled: bool = Field(
        default=True,
        validation_alias="RATE_LIMIT_ENABLED",
    )
    rate_limit_auth_per_minute: int = Field(
        default=10,
        validation_alias="RATE_LIMIT_AUTH_PER_MINUTE",
    )
    trusted_proxy_ips: str = Field(
        default="",
        validation_alias="TRUSTED_PROXY_IPS",
    )

    @property
    def remitente_correo(self) -> str:
        """Devuelve el remitente configurado priorizando EMAIL_FROM sobre SMTP_FROM."""
        if "email_from" in self.model_fields_set and self.email_from.strip():
            return self.email_from.strip()
        if "smtp_from" in self.model_fields_set and self.smtp_from.strip():
            return self.smtp_from.strip()
        return (self.email_from or self.smtp_from).strip()

    @model_validator(mode="after")
    def validate_security_settings(self):
        """Evita utilizar claves de ejemplo fuera de desarrollo."""
        proveedor_email = self.email_provider.strip().lower()
        if proveedor_email not in {"smtp", "brevo"}:
            raise ValueError(
                "EMAIL_PROVIDER debe ser 'smtp' o 'brevo'."
            )
        if proveedor_email == "brevo" and not (self.brevo_api_key or "").strip():
            raise ValueError(
                "BREVO_API_KEY es obligatorio cuando EMAIL_PROVIDER=brevo."
            )

        proveedor_pago = self.pasarela_provider.strip().lower()
        if proveedor_pago not in {"simulador", "mercadopago"}:
            raise ValueError(
                "PASARELA_PROVIDER debe ser 'simulador' o 'mercadopago'."
            )
        if proveedor_pago == "mercadopago" and not (
            self.mercadopago_access_token or ""
        ).strip():
            raise ValueError(
                "MERCADOPAGO_ACCESS_TOKEN es obligatorio cuando PASARELA_PROVIDER=mercadopago."
            )

        if self.environment.lower() != "development":
            placeholders = (
                "cambia-esto",
                "change-me",
                "your-secret",
                "secret-key",
            )

            secret = self.secret_key.strip().lower()

            if any(value in secret for value in placeholders):
                raise ValueError(
                    "SECRET_KEY debe ser reemplazada por una clave segura "
                    "fuera del entorno development."
                )

            if len(self.secret_key) < 32:
                raise ValueError(
                    "SECRET_KEY debe tener al menos 32 caracteres "
                    "fuera del entorno development."
                )

        if self.access_token_expire_minutes <= 0:
            raise ValueError(
                "ACCESS_TOKEN_EXPIRE_MINUTES debe ser mayor que cero."
            )

        if self.embedded_worker_tick_seconds <= 0:
            raise ValueError(
                "EMBEDDED_WORKER_TICK_SECONDS debe ser mayor que cero."
            )

        return self

    @property
    def simulador_url_pago_base(self) -> str:
        """URL base para abrir el checkout simulado en el navegador."""
        if self.simulador_checkout_base_url and self.simulador_checkout_base_url.strip():
            return self.simulador_checkout_base_url.strip().rstrip("/")
        return f"{self.frontend_url.rstrip('/')}/simulador-pago"

    @property
    def cors_origins_list(self) -> list[str]:
        """Convierte los orígenes CORS separados por comas en una lista."""

        return [
            origin.strip().rstrip("/")
            for origin in self.cors_origins.split(",")
            if origin.strip().rstrip("/")
        ]


@lru_cache
def get_settings() -> Settings:
    """Devuelve una instancia reutilizable de la configuración."""

    return Settings()
