import re
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.errors import ErrorNegocio
from app.services.catalogo_validaciones import normalizar_texto
from app.services.flota_validaciones import normalizar_telefono

_REGEX_ENTERO = re.compile(r"^-?[0-9]+$")
_REGEX_DECIMAL = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
_REGEX_CATEGORIA_LICENCIA = re.compile(r"^[A-Z0-9]{1,10}$")


def normalizar_correo(correo: str) -> str:
    """Quita espacios extremos y convierte el correo a minúsculas."""
    limpio = correo.strip().lower()
    if not limpio:
        raise ValueError("El correo es obligatorio.")
    return limpio


def normalizar_documento(numero_documento: str) -> str:
    """Elimina espacios internos/extremos del documento y lo pasa a mayúsculas."""
    limpio = "".join(numero_documento.split()).upper()
    if not limpio:
        raise ValueError("El número de documento es obligatorio.")
    return limpio


def normalizar_nombre_usuario(nombre: str) -> str:
    """Colapsa espacios del nombre de usuario y valida longitud mínima/máxima."""
    limpio = normalizar_texto(nombre)
    if len(limpio) < 2 or len(limpio) > 150:
        raise ValueError("El nombre debe tener entre 2 y 150 caracteres.")
    return limpio


def validar_telefono_usuario(telefono: str | None) -> str | None:
    """Normaliza y valida teléfono opcional reutilizando la regla de flota."""
    return normalizar_telefono(telefono)


def normalizar_licencias(raw: str) -> str:
    """Normaliza lista de categorías de licencia separadas por coma (PAR-21)."""
    if raw is None or not isinstance(raw, str):
        raise ErrorNegocio(
            codigo="PARAMETRO_VALOR_INVALIDO",
            detail="licencias_habilitadas debe contener al menos una categoría alfanumérica.",
            status=422,
        )

    tokens = [item.strip().upper() for item in raw.split(",") if item.strip()]
    if not tokens:
        raise ErrorNegocio(
            codigo="PARAMETRO_VALOR_INVALIDO",
            detail="licencias_habilitadas debe contener al menos una categoría alfanumérica.",
            status=422,
        )

    for token in tokens:
        if not _REGEX_CATEGORIA_LICENCIA.fullmatch(token):
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail=(
                    f"Categoría de licencia inválida '{token}'. "
                    "Solo se permiten caracteres alfanuméricos."
                ),
                status=422,
            )

    unicas = list(dict.fromkeys(tokens))
    return ",".join(unicas)


def validar_valor_parametro(
    clave: str,
    tipo_dato: str,
    valor: str | None,
) -> str | None:
    """Valida tipo, nulabilidad y rangos de negocio para un parámetro del sistema."""
    limpio = None if valor is None else valor.strip()
    if limpio is None or limpio == "":
        if clave == "conduccion_max_horas_24h":
            return None
        raise ErrorNegocio(
            codigo="PARAMETRO_VALOR_REQUERIDO",
            detail=f"El parámetro '{clave}' no admite valor nulo ni vacío.",
            status=422,
        )

    if tipo_dato == "entero":
        if not _REGEX_ENTERO.fullmatch(limpio):
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail=f"El parámetro '{clave}' requiere un número entero.",
                status=422,
            )
        entero = int(limpio)
        if entero <= 0:
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail=f"El parámetro '{clave}' debe ser un entero mayor a 0.",
                status=422,
            )
        if clave == "password_longitud_min" and not (8 <= entero <= 128):
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail="password_longitud_min debe estar entre 8 y 128.",
                status=422,
            )
        if clave == "compra_max_pasajeros" and not (1 <= entero <= 50):
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail="compra_max_pasajeros debe estar entre 1 y 50.",
                status=422,
            )
        return str(entero)

    if tipo_dato == "decimal":
        if not _REGEX_DECIMAL.fullmatch(limpio):
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail=f"El parámetro '{clave}' requiere un número decimal válido.",
                status=422,
            )
        try:
            numero = Decimal(limpio)
        except InvalidOperation as exc:
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail=f"El parámetro '{clave}' requiere un número decimal válido.",
                status=422,
            ) from exc

        if clave == "conduccion_max_horas_24h":
            if numero <= Decimal(0) or numero > Decimal(24):
                raise ErrorNegocio(
                    codigo="PARAMETRO_VALOR_INVALIDO",
                    detail="conduccion_max_horas_24h debe ser mayor a 0 y menor o igual a 24.",
                    status=422,
                )
        elif numero <= Decimal(0):
            raise ErrorNegocio(
                codigo="PARAMETRO_VALOR_INVALIDO",
                detail=f"El parámetro '{clave}' debe ser mayor a 0.",
                status=422,
            )
        return limpio

    if tipo_dato == "texto":
        if clave == "licencias_habilitadas":
            return normalizar_licencias(limpio)
        return limpio

    raise ErrorNegocio(
        codigo="PARAMETRO_VALOR_INVALIDO",
        detail=f"Tipo de dato no soportado: {tipo_dato}.",
        status=422,
    )


def _extraer_par_rango(item: Any) -> tuple[Any, Any]:
    if isinstance(item, tuple) and len(item) == 2:
        return item[0], item[1]
    if isinstance(item, dict):
        if "minutos_minimos" not in item or "porcentaje" not in item:
            raise ErrorNegocio(
                codigo="VALIDACION",
                detail="Cada rango debe incluir minutos_minimos y porcentaje.",
                status=422,
            )
        return item["minutos_minimos"], item["porcentaje"]
    if hasattr(item, "minutos_minimos") and hasattr(item, "porcentaje"):
        return item.minutos_minimos, item.porcentaje
    raise ErrorNegocio(
        codigo="VALIDACION",
        detail="Formato de rango de política inválido.",
        status=422,
    )


def validar_rangos_politica(
    rangos: Sequence[Any],
) -> list[tuple[int, Decimal]]:
    """Valida cobertura (rango 0), unicidad, cotas y monotonicidad de la política."""
    if not rangos or len(rangos) > 20:
        raise ErrorNegocio(
            codigo="VALIDACION",
            detail="La política de reembolso debe contener entre 1 y 20 rangos.",
            status=422,
        )

    vistos: set[int] = set()
    normalizados: list[tuple[int, Decimal]] = []

    for item in rangos:
        raw_minutos, raw_porcentaje = _extraer_par_rango(item)

        if isinstance(raw_minutos, bool) or not isinstance(raw_minutos, int):
            raise ErrorNegocio(
                codigo="VALIDACION",
                detail="minutos_minimos debe ser un número entero.",
                status=422,
            )
        if raw_minutos < 0:
            raise ErrorNegocio(
                codigo="VALIDACION",
                detail="minutos_minimos no puede ser negativo.",
                status=422,
            )

        if isinstance(raw_porcentaje, bool):
            raise ErrorNegocio(
                codigo="VALIDACION",
                detail="porcentaje debe ser numérico.",
                status=422,
            )
        try:
            porcentaje = Decimal(str(raw_porcentaje))
        except (InvalidOperation, ValueError) as exc:
            raise ErrorNegocio(
                codigo="VALIDACION",
                detail="porcentaje debe ser un decimal válido.",
                status=422,
            ) from exc

        if not porcentaje.is_finite() or porcentaje < Decimal(0) or porcentaje > Decimal(100):
            raise ErrorNegocio(
                codigo="VALIDACION",
                detail="porcentaje debe estar entre 0 y 100.",
                status=422,
            )

        if raw_minutos in vistos:
            raise ErrorNegocio(
                codigo="POLITICA_RANGOS_DUPLICADOS",
                detail=f"Existe más de un rango con minutos_minimos = {raw_minutos}.",
                status=422,
            )

        vistos.add(raw_minutos)
        normalizados.append((raw_minutos, porcentaje.quantize(Decimal("0.01"))))

    if 0 not in vistos:
        raise ErrorNegocio(
            codigo="POLITICA_SIN_RANGO_CERO",
            detail="La política vigente debe incluir un rango con minutos_minimos = 0.",
            status=422,
        )

    ascendente = sorted(normalizados, key=lambda par: par[0])
    for idx in range(1, len(ascendente)):
        if ascendente[idx][1] < ascendente[idx - 1][1]:
            raise ErrorNegocio(
                codigo="POLITICA_NO_MONOTONA",
                detail=(
                    "Un rango con mayor minutos_minimos no puede tener un porcentaje menor "
                    "que un rango más cercano a la salida."
                ),
                status=422,
            )

    return sorted(normalizados, key=lambda par: par[0], reverse=True)
