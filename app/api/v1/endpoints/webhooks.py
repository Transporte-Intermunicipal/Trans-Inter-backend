import json
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ErrorNegocio
from app.gateways import PasarelaMercadoPago, obtener_pasarela
from app.schemas.comun import ErrorOut
from app.schemas.pagos import WebhookPasarelaIn, WebhookResultadoOut
from app.services import pago_service

DbSession = Annotated[Session, Depends(get_db)]
logger = logging.getLogger(__name__)


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/webhooks",
    tags=["Webhooks"],
    dependencies=[Depends(_cache_no_store)],
)


@router.post(
    "/pasarela",
    response_model=WebhookResultadoOut,
    responses={
        401: {"model": ErrorOut},
        404: {"model": ErrorOut},
        422: {"model": ErrorOut},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": WebhookPasarelaIn.model_json_schema(),
                }
            },
        }
    },
)
async def recibir_webhook_pasarela(
    request: Request,
    db: DbSession,
    x_pasarela_signature: str | None = Header(
        default=None,
        alias="X-Pasarela-Signature",
    ),
):
    raw_body = await request.body()
    gateway = obtener_pasarela()
    if not gateway.verificar_firma_webhook(raw_body, x_pasarela_signature):
        raise ErrorNegocio(
            codigo="FIRMA_INVALIDA",
            detail="Firma HMAC de webhook ausente o inválida.",
            status=401,
        )

    try:
        datos = WebhookPasarelaIn.model_validate_json(raw_body)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc

    return pago_service.procesar_confirmacion_pasarela(
        db,
        referencia_externa=datos.referencia_externa,
        estado_reportado=datos.estado,
        monto_pasarela=datos.monto_pasarela,
        payload_crudo=datos,
    )


@router.post(
    "/mercadopago",
    response_model=WebhookResultadoOut,
    responses={
        400: {"model": ErrorOut},
        401: {"model": ErrorOut},
        404: {"model": ErrorOut},
        502: {"model": ErrorOut},
    },
)
async def recibir_webhook_mercadopago(
    request: Request,
    db: DbSession,
    data_id_query: str | None = Query(default=None, alias="data.id"),
    id_query: str | None = Query(default=None, alias="id"),
    type_query: str | None = Query(default=None, alias="type"),
    topic_query: str | None = Query(default=None, alias="topic"),
    x_signature: str | None = Header(default=None, alias="x-signature"),
    x_request_id: str | None = Header(default=None, alias="x-request-id"),
):
    gateway = obtener_pasarela()
    if not isinstance(gateway, PasarelaMercadoPago):
        raise ErrorNegocio(
            codigo="PASARELA_NO_CONFIGURADA",
            detail="El proveedor activo no es Mercado Pago.",
            status=400,
        )

    raw_body = await request.body()
    payload: dict = {}
    if raw_body:
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
            if isinstance(parsed, dict):
                payload = parsed
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {}

    data_obj = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    data_id = str(data_id_query or id_query or data_obj.get("id") or "").strip()
    evento_tipo = str(
        type_query or topic_query or payload.get("type") or payload.get("topic") or ""
    ).strip().lower()

    if not gateway.verificar_firma_notificacion_mp(
        data_id=data_id,
        request_id=x_request_id,
        signature_header=x_signature,
    ):
        sig_keys = (
            ",".join(
                seg.strip().partition("=")[0].strip()
                for seg in x_signature.split(",")
                if "=" in seg
            )
            if x_signature
            else "none"
        )
        logger.warning(
            "Webhook Mercado Pago rechazado por firma inválida "
            "(type=%s, data_id=%s, has_sig=%s, sig_keys=%s, has_req_id=%s).",
            evento_tipo,
            data_id,
            bool(x_signature),
            sig_keys,
            bool(x_request_id),
        )
        raise ErrorNegocio(
            codigo="FIRMA_INVALIDA",
            detail="Firma x-signature de Mercado Pago ausente o inválida.",
            status=401,
        )

    logger.info(
        "Webhook Mercado Pago validado (type=%s, data_id=%s, action=%s).",
        evento_tipo,
        data_id,
        payload.get("action"),
    )

    if evento_tipo and evento_tipo != "payment":
        return WebhookResultadoOut(
            procesado=False,
            idempotente=True,
            accion="EVENTO_IGNORADO",
            pago_estado="pendiente",
            tiquetes_emitidos=0,
            reembolso_id=None,
        )

    consulta = gateway.consultar_pago_por_id(data_id)
    if consulta.estado in ("aprobado", "rechazado") and consulta.referencia_externa:
        return pago_service.procesar_confirmacion_pasarela(
            db,
            referencia_externa=consulta.referencia_externa,
            estado_reportado=consulta.estado,
            monto_pasarela=consulta.monto_pasarela or 0,
            payload_crudo=consulta.respuesta_pasarela,
        )

    return WebhookResultadoOut(
        procesado=False,
        idempotente=True,
        accion="PENDIENTE_PASARELA",
        pago_estado="pendiente",
        tiquetes_emitidos=0,
        reembolso_id=None,
    )
