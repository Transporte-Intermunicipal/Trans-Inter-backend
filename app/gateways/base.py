from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal, Protocol, runtime_checkable

EstadoConsultaPasarela = Literal["aprobado", "rechazado", "no_aprobado", "pendiente"]


@dataclass(frozen=True, slots=True)
class ResultadoInicioPago:
    """Respuesta estandarizada de la pasarela al iniciar un cobro."""

    referencia_externa: str
    url_pago: str
    estado: str = "pendiente"
    respuesta_pasarela: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ResultadoConsultaPago:
    """Resultado de consultar el estado definitivo de un pago en la pasarela."""

    referencia_externa: str
    estado: EstadoConsultaPasarela
    monto_pasarela: Decimal | None = None
    codigo_autorizacion: str | None = None
    respuesta_pasarela: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ResultadoSolicitudReembolso:
    """Respuesta estandarizada al solicitar un reembolso a la pasarela."""

    referencia_externa: str
    estado: str
    respuesta_pasarela: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class PasarelaPagos(Protocol):
    """Contrato común para proveedores de pasarela de pagos (RN-PAG-11)."""

    def iniciar_pago(
        self,
        *,
        compra_id: int,
        valor: int,
        metodo: str,
        referencia_externa: str | None = None,
    ) -> ResultadoInicioPago: ...

    def consultar_pago(self, referencia_externa: str) -> ResultadoConsultaPago: ...

    def verificar_firma_webhook(
        self,
        payload_bytes: bytes,
        signature_header: str | None,
    ) -> bool: ...

    def solicitar_reembolso(
        self,
        *,
        referencia_pago: str,
        valor: Decimal | int,
        motivo: str,
    ) -> ResultadoSolicitudReembolso: ...
