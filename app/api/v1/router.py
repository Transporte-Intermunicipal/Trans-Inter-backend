from fastapi import APIRouter

from app.api.v1.endpoints import (
    admin_parametros,
    admin_usuarios,
    alertas,
    auth,
    buses,
    compras,
    conductores,
    consulta_viajes,
    politica_reembolso,
    reportes,
    reservas,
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
api_router.include_router(consulta_viajes.router)
api_router.include_router(viajes_admin.router)
api_router.include_router(viajes_operacion.router)
api_router.include_router(reservas.router)
api_router.include_router(compras.router_usuario)
api_router.include_router(compras.router_admin)
api_router.include_router(admin_usuarios.router)
api_router.include_router(admin_parametros.router)
api_router.include_router(politica_reembolso.router_publico)
api_router.include_router(politica_reembolso.router_admin)
api_router.include_router(reportes.router)
