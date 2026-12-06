from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ErrorNegocio
from app.gateways import obtener_pasarela
from app.schemas.comun import ErrorOut
from app.schemas.pagos import WebhookPasarelaIn, WebhookResultadoOut
from app.services import pago_service

DbSession = Annotated[Session, Depends(get_db)]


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
