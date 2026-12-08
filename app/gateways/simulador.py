import hashlib
import hmac
import secrets
from decimal import Decimal

from app.gateways.base import (
    ResultadoConsultaPago,
    ResultadoInicioPago,
    ResultadoSolicitudReembolso,
)
from app.services.pago_validaciones import sanitizar_respuesta_pasarela
from app.utils.fechas import ahora_utc


class PasarelaSimulador:
    """Simulador sandbox de pasarela de pagos con firma HMAC-SHA256."""

    def __init__(
        self,
        webhook_secret: str,
        *,
        base_url: str = "https://sandbox.transinter.local/pagar",
        reembolso_fallar: bool = False,
    ) -> None:
        if not webhook_secret or not webhook_secret.strip():
            raise ValueError("El secreto de webhook de la pasarela es obligatorio.")
        self._webhook_secret = webhook_secret.encode("utf-8")
        self._base_url = base_url.rstrip("/")
        self._reembolso_fallar = bool(reembolso_fallar)
        self._transacciones: dict[str, ResultadoConsultaPago] = {}

    def registrar_estado(
        self,
        referencia_externa: str,
        resultado: ResultadoConsultaPago,
    ) -> None:
        """Permite fijar un resultado determinista para pruebas y sandbox."""
        self._transacciones[referencia_externa] = resultado

    def iniciar_pago(
        self,
        *,
        compra_id: int,
        valor: int,
        metodo: str,
        referencia_externa: str | None = None,
    ) -> ResultadoInicioPago:
        fecha_tag = ahora_utc().strftime("%Y%m%d")
        referencia = (
            referencia_externa.strip()
            if referencia_externa and referencia_externa.strip()
            else f"SIM-{fecha_tag}-{secrets.token_hex(4).upper()}"
        )
        url_pago = f"{self._base_url}/{referencia}"
        payload = sanitizar_respuesta_pasarela(
            {
                "provider": "simulador",
                "compra_id": compra_id,
                "referencia_externa": referencia,
                "metodo": metodo,
                "valor": int(valor),
                "estado": "pendiente",
                "url_pago": url_pago,
            }
        )
        self._transacciones.setdefault(
            referencia,
            ResultadoConsultaPago(
                referencia_externa=referencia,
                estado="no_aprobado",
                respuesta_pasarela={"provider": "simulador", "estado": "no_aprobado"},
            ),
        )
        return ResultadoInicioPago(
            referencia_externa=referencia,
            url_pago=url_pago,
            estado="pendiente",
            respuesta_pasarela=payload,
        )

    def consultar_pago(self, referencia_externa: str) -> ResultadoConsultaPago:
        registrado = self._transacciones.get(referencia_externa)
        if registrado is not None:
            return registrado
        return ResultadoConsultaPago(
            referencia_externa=referencia_externa,
            estado="no_aprobado",
            respuesta_pasarela={
                "provider": "simulador",
                "referencia_externa": referencia_externa,
                "estado": "no_aprobado",
            },
        )

    def firmar_webhook(self, payload_bytes: bytes) -> str:
        """Genera la cabecera X-Pasarela-Signature en formato sha256=<hex>."""
        digest = hmac.new(self._webhook_secret, payload_bytes, hashlib.sha256).hexdigest()
        return f"sha256={digest}"

    def verificar_firma_webhook(
        self,
        payload_bytes: bytes,
        signature_header: str | None,
    ) -> bool:
        """Verifica en tiempo constante la cabecera sha256=<hex>."""
        if not signature_header or not signature_header.strip():
            return False
        prefijo, separador, firma_recibida = signature_header.strip().partition("=")
        if separador != "=" or prefijo.lower() != "sha256" or not firma_recibida:
            return False
        firma_esperada = hmac.new(
            self._webhook_secret,
            payload_bytes,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(firma_recibida.lower(), firma_esperada.lower())

    def solicitar_reembolso(
        self,
        *,
        referencia_pago: str,
        valor: Decimal | int,
        motivo: str,
    ) -> ResultadoSolicitudReembolso:
        referencia_rem = f"SIM-REM-{secrets.token_hex(4).upper()}"
        estado = "fallido" if self._reembolso_fallar else "aprobado"
        payload = sanitizar_respuesta_pasarela(
            {
                "provider": "simulador",
                "referencia_pago": referencia_pago,
                "referencia_reembolso": referencia_rem,
                "valor": str(valor),
                "motivo": motivo,
                "estado": estado,
            }
        )
        return ResultadoSolicitudReembolso(
            referencia_externa=referencia_rem,
            estado=estado,
            respuesta_pasarela=payload,
        )
