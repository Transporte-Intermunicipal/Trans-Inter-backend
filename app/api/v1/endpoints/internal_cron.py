import hmac

from fastapi import APIRouter, Depends, Header, Query, Response
from pydantic import BaseModel

from app.core.config import get_settings
from app.core.errors import ErrorNegocio
from app.schemas.comun import ErrorOut
from app.workers.runner import ejecutar_ciclo_jobs


class CronTickOut(BaseModel):
    ejecutado: bool
    jobs: dict[str, str]


def _cache_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/internal/cron",
    tags=["Cron interno"],
    dependencies=[Depends(_cache_no_store)],
)


@router.post(
    "/tick",
    response_model=CronTickOut,
    responses={
        401: {"model": ErrorOut},
        404: {"model": ErrorOut},
        503: {"model": ErrorOut},
    },
)
def ejecutar_tick_cron(
    x_cron_secret: str | None = Header(default=None, alias="X-Cron-Secret"),
    job: str | None = Query(
        default=None,
        description="Nombre opcional de un único job a ejecutar.",
    ),
):
    """Permite disparar los jobs del worker desde un cron externo con X-Cron-Secret."""
    settings = get_settings()
    esperado = (settings.cron_secret or "").strip()
    if not esperado:
        raise ErrorNegocio(
            codigo="CRON_NO_CONFIGURADO",
            detail="El endpoint de cron interno requiere configurar CRON_SECRET.",
            status=503,
        )

    recibido = (x_cron_secret or "").strip()
    if not recibido or not hmac.compare_digest(recibido, esperado):
        raise ErrorNegocio(
            codigo="CRON_SECRET_INVALIDO",
            detail="Cabecera X-Cron-Secret ausente o inválida.",
            status=401,
        )

    try:
        resultados = ejecutar_ciclo_jobs(
            nombres=[job.strip()] if job and job.strip() else None
        )
    except ValueError as exc:
        raise ErrorNegocio(
            codigo="JOB_NO_ENCONTRADO",
            detail=str(exc),
            status=404,
        ) from exc

    return CronTickOut(ejecutado=True, jobs=resultados)
