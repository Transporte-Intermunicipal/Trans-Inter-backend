from fastapi import APIRouter

from app.api.v1.endpoints import (
    alertas,
    auth,
    buses,
    conductores,
    rutas,
    terminales,
    viajes_admin,
    viajes_operacion,
)

api_router = APIRouter()

api_router.include_router(auth.router)
api_router.include_router(terminales.router_publico)
api_router.include_router(terminales.router_admin)
api_router.include_router(rutas.router_publico)
api_router.include_router(rutas.router_admin)
api_router.include_router(buses.router)
api_router.include_router(conductores.router)
api_router.include_router(alertas.router)
api_router.include_router(viajes_admin.router)
api_router.include_router(viajes_operacion.router)
