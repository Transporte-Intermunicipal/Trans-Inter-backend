from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

RecursoConflictoLiteral = Literal["bus", "conductor"]


class VentaRutaDiaOut(BaseModel):
    ruta_id: int
    ruta_nombre: str
    fecha: date
    tiquetes_emitidos: int
    valor_bruto: int


class VentasPorRutaTotalesOut(BaseModel):
    tiquetes_emitidos: int
    valor_bruto: int


class VentasPorRutaOut(BaseModel):
    fecha_desde: date
    fecha_hasta: date
    moneda: str = "COP"
    items: list[VentaRutaDiaOut]
    total: int
    pagina: int
    tamano: int
    totales: VentasPorRutaTotalesOut


class OcupacionViajeOut(BaseModel):
    viaje_id: int
    ruta_id: int
    ruta_nombre: str
    estado: str
    salida_programada: datetime
    capacidad: int
    ocupadas: int
    porcentaje_ocupacion: float


class OcupacionResumenOut(BaseModel):
    total_viajes: int
    capacidad_total: int
    ocupadas_total: int
    ocupacion_promedio_pct: float


class OcupacionOut(BaseModel):
    fecha_desde: date
    fecha_hasta: date
    items: list[OcupacionViajeOut]
    total: int
    pagina: int
    tamano: int
    resumen: OcupacionResumenOut


class IngresoDiarioOut(BaseModel):
    fecha: date
    ingresos_brutos: int
    reembolsos_aprobados: int
    ingresos_netos: int


class IngresosOut(BaseModel):
    fecha_desde: date
    fecha_hasta: date
    moneda: str = "COP"
    ingresos_brutos: int
    reembolsos_aprobados: int
    ingresos_netos: int
    cantidad_pagos_aprobados: int
    desglose_diario: list[IngresoDiarioOut]


class CancelacionGrupoOut(BaseModel):
    origen: str
    regla_aplicada: str
    cantidad: int
    monto_total: int


class ReembolsoGrupoOut(BaseModel):
    estado: str
    motivo: str
    cantidad: int
    monto_total: int


class CancelacionesReembolsosOut(BaseModel):
    fecha_desde: date
    fecha_hasta: date
    moneda: str = "COP"
    total_cancelaciones: int
    monto_total_cancelaciones: int
    total_reembolsos: int
    monto_total_reembolsos: int
    cancelaciones_por_origen_regla: list[CancelacionGrupoOut]
    reembolsos_por_estado_motivo: list[ReembolsoGrupoOut]


class PuntualidadOut(BaseModel):
    fecha_desde: date
    fecha_hasta: date
    total_viajes: int
    viajes_finalizados: int
    viajes_a_tiempo: int
    viajes_retrasados: int
    porcentaje_a_tiempo: float
    retraso_promedio_min: float
    retraso_maximo_min: int
    viajes_cancelados: int
    porcentaje_cancelados: float


class ConflictoViajeEnRiesgoOut(BaseModel):
    recurso: RecursoConflictoLiteral
    recurso_id: int
    referencia: str
    viaje_afectado_id: int
    salida_programada_afectado: datetime
    solapamiento_min: int


class ViajeEnRiesgoOut(BaseModel):
    viaje_id: int
    estado: str
    ruta_nombre: str
    salida_programada: datetime
    bloqueo_hasta_proyectado: datetime
    retraso_min: int
    conflictos: list[ConflictoViajeEnRiesgoOut]


class ResumenKpisOut(BaseModel):
    ingresos_netos: int
    tiquetes_emitidos: int
    ocupacion_promedio_pct: float
    viajes_finalizados: int
    viajes_cancelados: int


class ResumenAlertasPendientesOut(BaseModel):
    documentos_por_vencer: int
    viajes_en_riesgo: int
    pagos_en_revision: int
    reembolsos_en_revision: int


class ResumenAdminOut(BaseModel):
    fecha_desde: date
    fecha_hasta: date
    kpis: ResumenKpisOut
    alertas_pendientes: ResumenAlertasPendientesOut
