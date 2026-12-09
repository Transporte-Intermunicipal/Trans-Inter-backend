import hashlib
import hmac
import secrets
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.core.errors import ErrorNegocio
from app.gateways.base import (
    EstadoConsultaPasarela,
    ResultadoConsultaPago,
    ResultadoInicioPago,
    ResultadoSolicitudReembolso,
)
from app.services.pago_validaciones import sanitizar_respuesta_pasarela
from app.utils.fechas import ahora_utc


def _normalizar_notification_url(url: str | None) -> str | None:
    """Fuerza source_news=webhooks en URLs HTTPS para recibir formato Webhook v2 con x-signature."""
    if not url:
        return None
    limpia = url.strip()
    if not limpia.startswith("https://"):
        return None
    partes = urlsplit(limpia)
    query = parse_qsl(partes.query, keep_blank_values=True)
    if not any(k.lower() == "source_news" for k, _ in query):
        query.append(("source_news", "webhooks"))
    return urlunsplit(
        (partes.scheme, partes.netloc, partes.path, urlencode(query), partes.fragment)
    )


def _mapear_estado_mercadopago(status_mp: str | None) -> EstadoConsultaPasarela:
    estado = (status_mp or "").strip().lower()
    if estado == "approved":
        return "aprobado"
    if estado in {"rejected", "cancelled", "refunded", "charged_back"}:
        return "rechazado"
    if estado in {"pending", "in_process", "authorized", "in_mediation"}:
        return "pendiente"
    return "no_aprobado"


class PasarelaMercadoPago:
    """Integración Checkout Pro, consulta de pagos y reembolsos de Mercado Pago."""

    def __init__(
        self,
        *,
        access_token: str,
        frontend_url: str = "http://localhost:5173",
        webhook_secret: str | None = None,
        sandbox: bool = True,
        currency_id: str = "COP",
        notification_url: str | None = None,
        api_base_url: str = "https://api.mercadopago.com",
        timeout: float = 15.0,
    ) -> None:
        if not access_token or not access_token.strip():
            raise ValueError(
                "MERCADOPAGO_ACCESS_TOKEN es obligatorio para PasarelaMercadoPago."
            )
        self._access_token = access_token.strip()
        self._frontend_url = frontend_url.rstrip("/")
        self._webhook_secret = (webhook_secret or "").strip()
        self._sandbox = bool(sandbox)
        self._currency_id = currency_id.strip().upper() or "COP"
        self._notification_url = (notification_url or "").strip() or None
        self._api_base_url = api_base_url.rstrip("/")
        self._timeout = float(timeout)

    def _headers(self, *, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if idempotency_key:
            headers["X-Idempotency-Key"] = idempotency_key
        return headers

    def _convertir_pago_mp(
        self,
        elegido: dict[str, Any],
        referencia_fallback: str = "",
    ) -> ResultadoConsultaPago:
        mp_payment_id = str(elegido.get("id") or "").strip()
        referencia = str(
            elegido.get("external_reference") or referencia_fallback
        ).strip()
        estado_mp = str(elegido.get("status") or "").strip()
        estado_local = _mapear_estado_mercadopago(estado_mp)

        monto_raw = elegido.get("transaction_amount")
        monto_decimal = Decimal(str(monto_raw)) if monto_raw is not None else None
        cod_aut = str(
            elegido.get("authorization_code") or mp_payment_id or ""
        ).strip()

        payload_limpio = sanitizar_respuesta_pasarela(
            {
                "provider": "mercadopago",
                "referencia_externa": referencia,
                "mp_payment_id": mp_payment_id,
                "mp_status": estado_mp,
                "mp_status_detail": str(elegido.get("status_detail") or ""),
                "mp_payment_method_id": str(elegido.get("payment_method_id") or ""),
                "estado": estado_local,
            }
        )
        return ResultadoConsultaPago(
            referencia_externa=referencia,
            estado=estado_local,
            monto_pasarela=monto_decimal,
            codigo_autorizacion=cod_aut or None,
            respuesta_pasarela=payload_limpio,
        )

    def _buscar_pagos_por_referencia(self, referencia_externa: str) -> list[dict[str, Any]]:
        url = f"{self._api_base_url}/v1/payments/search"
        params = {
            "external_reference": referencia_externa,
            "sort": "date_created",
            "criteria": "desc",
        }
        try:
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.get(url, params=params, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ErrorNegocio(
                codigo="PASARELA_ERROR",
                detail="No fue posible comunicarse con Mercado Pago.",
                status=502,
            ) from exc

        if resp.status_code >= 400:
            raise ErrorNegocio(
                codigo="PASARELA_ERROR",
                detail=f"Mercado Pago respondió HTTP {resp.status_code} al consultar el pago.",
                status=502,
            )
        data = resp.json() if resp.content else {}
        resultados = data.get("results")
        return list(resultados) if isinstance(resultados, list) else []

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
            else f"MP-{fecha_tag}-{secrets.token_hex(4).upper()}"
        )
        retorno_base = f"{self._frontend_url}/reservas/{int(compra_id)}"
        back_urls = {
            "success": f"{retorno_base}?mp_status=approved&ref={referencia}",
            "pending": f"{retorno_base}?mp_status=pending&ref={referencia}",
            "failure": f"{retorno_base}?mp_status=failure&ref={referencia}",
        }
        cuerpo: dict[str, Any] = {
            "items": [
                {
                    "id": str(compra_id),
                    "title": f"Pasaje VÍA · Trans-Inter (Compra #{int(compra_id)})",
                    "quantity": 1,
                    "currency_id": self._currency_id,
                    "unit_price": int(valor),
                }
            ],
            "external_reference": referencia,
            "back_urls": back_urls,
            "statement_descriptor": "VIA TRANS-INTER",
            "metadata": {
                "compra_id": int(compra_id),
                "metodo_seleccionado": metodo,
            },
        }
        if back_urls["success"].startswith("https://"):
            cuerpo["auto_return"] = "approved"
        notif_url = _normalizar_notification_url(self._notification_url)
        if notif_url:
            cuerpo["notification_url"] = notif_url

        url = f"{self._api_base_url}/checkout/preferences"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.post(
                    url,
                    json=cuerpo,
                    headers=self._headers(idempotency_key=f"pref-{referencia}"),
                )
        except httpx.HTTPError as exc:
            raise ErrorNegocio(
                codigo="PASARELA_ERROR",
                detail="No fue posible conectar con Mercado Pago para iniciar el pago.",
                status=502,
            ) from exc

        if resp.status_code >= 400:
            raise ErrorNegocio(
                codigo="PASARELA_ERROR",
                detail=f"Mercado Pago rechazó la creación de preferencia (HTTP {resp.status_code}).",
                status=502,
            )

        data = resp.json() if resp.content else {}
        preference_id = str(data.get("id") or "").strip()
        sandbox_url = str(data.get("sandbox_init_point") or "").strip()
        prod_url = str(data.get("init_point") or "").strip()
        url_pago = (sandbox_url or prod_url) if self._sandbox else (prod_url or sandbox_url)
        if not url_pago:
            raise ErrorNegocio(
                codigo="PASARELA_ERROR",
                detail="Mercado Pago no devolvió una URL de checkout válida.",
                status=502,
            )

        payload_limpio = sanitizar_respuesta_pasarela(
            {
                "provider": "mercadopago",
                "compra_id": int(compra_id),
                "referencia_externa": referencia,
                "preference_id": preference_id,
                "metodo": metodo,
                "valor": int(valor),
                "estado": "pendiente",
                "sandbox": self._sandbox,
                "url_pago": url_pago,
            }
        )
        return ResultadoInicioPago(
            referencia_externa=referencia,
            url_pago=url_pago,
            estado="pendiente",
            respuesta_pasarela=payload_limpio,
        )

    def consultar_pago(self, referencia_externa: str) -> ResultadoConsultaPago:
        resultados = self._buscar_pagos_por_referencia(referencia_externa)
        if not resultados:
            return ResultadoConsultaPago(
                referencia_externa=referencia_externa,
                estado="no_aprobado",
                respuesta_pasarela={
                    "provider": "mercadopago",
                    "referencia_externa": referencia_externa,
                    "estado": "no_aprobado",
                },
            )

        aprobado = next(
            (r for r in resultados if str(r.get("status") or "").lower() == "approved"),
            None,
        )
        elegido = aprobado if aprobado is not None else resultados[0]
        return self._convertir_pago_mp(elegido, referencia_fallback=referencia_externa)

    def consultar_pago_por_id(self, payment_id: str) -> ResultadoConsultaPago:
        url = f"{self._api_base_url}/v1/payments/{payment_id.strip()}"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise ErrorNegocio(
                codigo="PASARELA_ERROR",
                detail="No fue posible consultar el pago en Mercado Pago.",
                status=502,
            ) from exc

        if resp.status_code == 404:
            raise ErrorNegocio(
                codigo="PAGO_NO_ENCONTRADO",
                detail="Pago no encontrado en Mercado Pago.",
                status=404,
            )
        if resp.status_code >= 400:
            raise ErrorNegocio(
                codigo="PASARELA_ERROR",
                detail=f"Mercado Pago respondió HTTP {resp.status_code} al consultar el pago.",
                status=502,
            )
        data = resp.json() if resp.content else {}
        return self._convertir_pago_mp(data)

    def verificar_firma_notificacion_mp(
        self,
        *,
        data_id: str,
        request_id: str | None,
        signature_header: str | None,
    ) -> bool:
        """Verifica la cabecera x-signature (`ts=...,v1=...`) de Mercado Pago."""
        if not self._webhook_secret:
            return False
        if not signature_header or not data_id:
            return False

        partes: dict[str, str] = {}
        for segmento in signature_header.split(","):
            clave, sep, valor = segmento.strip().partition("=")
            if sep == "=" and clave and valor:
                partes[clave.strip().lower()] = valor.strip()

        ts = partes.get("ts")
        v1 = partes.get("v1")
        if not ts or not v1:
            return False

        segmentos_manifest = [f"id:{data_id.strip().lower()}"]
        if request_id and request_id.strip():
            segmentos_manifest.append(f"request-id:{request_id.strip()}")
        segmentos_manifest.append(f"ts:{ts}")
        manifest = ";".join(segmentos_manifest) + ";"
        firma_esperada = hmac.new(
            self._webhook_secret.encode("utf-8"),
            manifest.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(v1.lower(), firma_esperada.lower())

    def verificar_firma_webhook(
        self,
        payload_bytes: bytes,
        signature_header: str | None,
    ) -> bool:
        """Verifica firma HMAC genérica si se usa el endpoint estándar."""
        if not self._webhook_secret or not signature_header:
            return False
        prefijo, sep, firma_recibida = signature_header.strip().partition("=")
        if sep != "=" or prefijo.lower() != "sha256" or not firma_recibida:
            return False
        firma_esperada = hmac.new(
            self._webhook_secret.encode("utf-8"),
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
        ref_limpia = str(referencia_pago or "").strip()
        payment_id: str | None = ref_limpia if ref_limpia.isdigit() else None
        if payment_id is None:
            resultados = self._buscar_pagos_por_referencia(ref_limpia)
            aprobado = next(
                (r for r in resultados if str(r.get("status") or "").lower() == "approved"),
                None,
            )
            if aprobado is not None and aprobado.get("id") is not None:
                payment_id = str(aprobado["id"])

        if not payment_id:
            referencia_fallo = f"MP-REM-ERR-{secrets.token_hex(4).upper()}"
            return ResultadoSolicitudReembolso(
                referencia_externa=referencia_fallo,
                estado="fallido",
                respuesta_pasarela={
                    "provider": "mercadopago",
                    "referencia_pago": ref_limpia,
                    "estado": "fallido",
                    "detalle": "payment_id_no_encontrado",
                },
            )

        dec_valor = Decimal(valor)
        monto_json: int | float = (
            int(dec_valor) if dec_valor == int(dec_valor) else float(dec_valor)
        )
        url = f"{self._api_base_url}/v1/payments/{payment_id}/refunds"
        idem_key = f"refund-{payment_id}-{dec_valor}-{secrets.token_hex(3)}"

        try:
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.post(
                    url,
                    json={"amount": monto_json},
                    headers=self._headers(idempotency_key=idem_key),
                )
        except httpx.HTTPError:
            referencia_fallo = f"MP-REM-ERR-{secrets.token_hex(4).upper()}"
            return ResultadoSolicitudReembolso(
                referencia_externa=referencia_fallo,
                estado="fallido",
                respuesta_pasarela={
                    "provider": "mercadopago",
                    "mp_payment_id": payment_id,
                    "valor": str(dec_valor),
                    "estado": "fallido",
                },
            )

        data = resp.json() if resp.content else {}
        estado_mp = str(data.get("status") or "").strip().lower()
        if resp.status_code < 400 and estado_mp in {
            "approved",
            "authorized",
            "in_process",
            "pending",
        }:
            refund_id = str(data.get("id") or secrets.token_hex(4).upper())
            referencia_rem = f"MP-REM-{refund_id}"
            payload = sanitizar_respuesta_pasarela(
                {
                    "provider": "mercadopago",
                    "mp_payment_id": payment_id,
                    "mp_refund_id": refund_id,
                    "valor": str(dec_valor),
                    "motivo": motivo,
                    "estado": "aprobado",
                }
            )
            return ResultadoSolicitudReembolso(
                referencia_externa=referencia_rem,
                estado="aprobado",
                respuesta_pasarela=payload,
            )

        referencia_fallo = f"MP-REM-ERR-{secrets.token_hex(4).upper()}"
        return ResultadoSolicitudReembolso(
            referencia_externa=referencia_fallo,
            estado="fallido",
            respuesta_pasarela=sanitizar_respuesta_pasarela(
                {
                    "provider": "mercadopago",
                    "mp_payment_id": payment_id,
                    "http_status": resp.status_code,
                    "mp_status": estado_mp,
                    "estado": "fallido",
                }
            ),
        )
