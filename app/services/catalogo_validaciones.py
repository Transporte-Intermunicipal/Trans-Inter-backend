from collections.abc import Mapping, Sequence
from typing import Any

from app.core.errors import ErrorNegocio

MAX_PARADAS_POR_RUTA = 50
TIPOS_PARADA_VALIDOS = frozenset({"planilla", "descanso"})


def normalizar_texto(texto: str) -> str:
    """Elimina espacios sobrantes en extremos y colapsa espacios internos."""
    return " ".join(texto.split())


def _extraer_campo(item: Any, campo: str) -> Any:
    if isinstance(item, Mapping):
        return item[campo]
    return getattr(item, campo)


def duracion_minima_para_paradas(
    paradas: Sequence[Any],
    parada_duracion_min: int,
) -> int:
    """Devuelve la duración mínima de ruta compatible con las paradas dadas."""
    if not paradas:
        return 1
    ultimo_minuto = max(_extraer_campo(p, "minutos_desde_origen") for p in paradas)
    return int(ultimo_minuto) + parada_duracion_min + 1


def validar_paradas(
    paradas: Sequence[Any],
    duracion_ruta_min: int,
    parada_duracion_min: int,
    terminal_origen_id: int,
    terminal_destino_id: int,
    terminales_por_id: Mapping[int, str],
) -> None:
    """Valida todas las reglas de paradas (RN-RUT-11, 15, 16 y decisiones técnicas)."""
    if not paradas:
        return

    errores: list[dict[str, Any]] = []

    if len(paradas) > MAX_PARADAS_POR_RUTA:
        errores.append(
            {
                "posicion": MAX_PARADAS_POR_RUTA + 1,
                "campo": "paradas",
                "motivo": "MAXIMO_PARADAS_EXCEDIDO",
            }
        )

    minutos_previo: int | None = None
    terminales_vistas: set[int] = set()

    for posicion, parada in enumerate(paradas, start=1):
        tipo = _extraer_campo(parada, "tipo")
        nombre_raw = _extraer_campo(parada, "nombre")
        terminal_id = _extraer_campo(parada, "terminal_id")
        minutos = _extraer_campo(parada, "minutos_desde_origen")

        if tipo not in TIPOS_PARADA_VALIDOS:
            errores.append(
                {
                    "posicion": posicion,
                    "campo": "tipo",
                    "motivo": "TIPO_INVALIDO",
                }
            )

        nombre = normalizar_texto(nombre_raw) if isinstance(nombre_raw, str) else ""
        if not nombre or len(nombre) > 150:
            errores.append(
                {
                    "posicion": posicion,
                    "campo": "nombre",
                    "motivo": "NOMBRE_VACIO",
                }
            )

        if isinstance(minutos, bool) or not isinstance(minutos, int) or minutos <= 0:
            errores.append(
                {
                    "posicion": posicion,
                    "campo": "minutos_desde_origen",
                    "motivo": "MINUTOS_INVALIDOS",
                }
            )
        else:
            if minutos_previo is not None:
                if minutos <= minutos_previo + parada_duracion_min:
                    errores.append(
                        {
                            "posicion": posicion,
                            "campo": "minutos_desde_origen",
                            "motivo": "SEPARACION_INSUFICIENTE",
                        }
                    )
                minutos_previo = max(minutos_previo, minutos)
            else:
                minutos_previo = minutos

            if minutos + parada_duracion_min >= duracion_ruta_min:
                errores.append(
                    {
                        "posicion": posicion,
                        "campo": "minutos_desde_origen",
                        "motivo": "EXCEDE_DURACION",
                    }
                )

        if terminal_id is not None:
            if terminal_id in (terminal_origen_id, terminal_destino_id):
                errores.append(
                    {
                        "posicion": posicion,
                        "campo": "terminal_id",
                        "motivo": "TERMINAL_ES_ORIGEN_O_DESTINO",
                    }
                )
            elif terminal_id not in terminales_por_id:
                errores.append(
                    {
                        "posicion": posicion,
                        "campo": "terminal_id",
                        "motivo": "TERMINAL_NO_EXISTE",
                    }
                )
            elif terminales_por_id[terminal_id] != "activa":
                errores.append(
                    {
                        "posicion": posicion,
                        "campo": "terminal_id",
                        "motivo": "TERMINAL_INACTIVA",
                    }
                )

            if terminal_id in terminales_vistas:
                errores.append(
                    {
                        "posicion": posicion,
                        "campo": "terminal_id",
                        "motivo": "TERMINAL_REPETIDA",
                    }
                )
            else:
                terminales_vistas.add(terminal_id)

    if errores:
        raise ErrorNegocio(
            codigo="PARADAS_INVALIDAS",
            detail="La lista de paradas contiene errores de validación.",
            status=422,
            detalles=errores,
        )
