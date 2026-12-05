import logging
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Conductor, DocumentoBus
from app.services.flota_validaciones import (
    categoria_habilitada,
    documento_vigente,
    parsear_categorias,
)
from app.services.parametros import obtener_parametro
from app.utils.fechas import fecha_bogota

logger = logging.getLogger(__name__)

TIPOS_DOCUMENTO_BUS = ("soat", "revision_tecnomecanica", "tarjeta_operacion")
_LICENCIAS_FALLBACK = "C2,C3"


@dataclass(frozen=True)
class ProblemaDocumentoBus:
    tipo: str
    motivo: str  # "SIN_REGISTRO" | "VENCIDO"
    fecha_vencimiento: date | None = None


@dataclass(frozen=True)
class ResultadoVigenciaBus:
    vigente: bool
    problemas: list[ProblemaDocumentoBus]


@dataclass(frozen=True)
class ResultadoAptitudConductor:
    apto: bool
    motivos: list[str]


def obtener_categorias_habilitadas(db: Session) -> set[str]:
    """Lee PAR-21 (licencias_habilitadas) con fallback controlado si no está sembrado."""
    try:
        raw = obtener_parametro(db, "licencias_habilitadas", str)
        return parsear_categorias(raw)
    except ValueError:
        logger.warning(
            "Parámetro licencias_habilitadas no encontrado; se usa valor semilla (%s).",
            _LICENCIAS_FALLBACK,
        )
        return parsear_categorias(_LICENCIAS_FALLBACK)


def bus_documentos_vigentes(
    db: Session,
    bus_id: int,
    hasta: datetime,
) -> ResultadoVigenciaBus:
    """Comprueba que los tres tipos de documento del bus estén vigentes hasta `hasta`."""
    fecha_limite = fecha_bogota(hasta)

    filas = db.scalars(
        select(DocumentoBus)
        .where(DocumentoBus.bus_id == bus_id)
        .order_by(DocumentoBus.fecha_vencimiento.desc(), DocumentoBus.id.desc())
    ).all()

    ultimo_por_tipo: dict[str, DocumentoBus] = {}
    for doc in filas:
        if doc.tipo not in ultimo_por_tipo:
            ultimo_por_tipo[doc.tipo] = doc

    problemas: list[ProblemaDocumentoBus] = []
    for tipo in TIPOS_DOCUMENTO_BUS:
        doc = ultimo_por_tipo.get(tipo)
        if doc is None:
            problemas.append(ProblemaDocumentoBus(tipo=tipo, motivo="SIN_REGISTRO"))
        elif not documento_vigente(doc.fecha_vencimiento, fecha_limite):
            problemas.append(
                ProblemaDocumentoBus(
                    tipo=tipo,
                    motivo="VENCIDO",
                    fecha_vencimiento=doc.fecha_vencimiento,
                )
            )

    return ResultadoVigenciaBus(vigente=len(problemas) == 0, problemas=problemas)


def conductor_apto(
    db: Session,
    conductor_id: int,
    hasta: datetime,
) -> ResultadoAptitudConductor:
    """Evalúa estado activo, vigencia de licencia hasta `hasta` y categoría PAR-21."""
    conductor = db.get(Conductor, conductor_id)
    if conductor is None:
        return ResultadoAptitudConductor(apto=False, motivos=["INACTIVO"])

    motivos: list[str] = []
    if conductor.estado == "inactivo":
        motivos.append("INACTIVO")
    elif conductor.estado == "suspendido":
        motivos.append("SUSPENDIDO")

    fecha_limite = fecha_bogota(hasta)
    if not documento_vigente(conductor.vencimiento_licencia, fecha_limite):
        motivos.append("LICENCIA_VENCIDA")

    habilitadas = obtener_categorias_habilitadas(db)
    if not categoria_habilitada(conductor.categoria_licencia, habilitadas):
        motivos.append("CATEGORIA_NO_HABILITADA")

    return ResultadoAptitudConductor(apto=len(motivos) == 0, motivos=motivos)
