from fastapi import APIRouter

from app.api.v1.endpoints import (
    abordaje,
    admin_auditoria,
    admin_conciliacion,
    admin_parametros,
    admin_reembolsos,
    admin_usuarios,
    alertas,
    auth,
    buses,
    compras,
    conductores,
    consulta_viajes,
    internal_cron,
    pagos,
    politica_reembolso,
    reportes,
    reservas,
    rutas,
    terminales,
    tiquetes,
    viajes_admin,
    viajes_operacion,
    webhooks,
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
api_router.include_router(tiquetes.router)
api_router.include_router(abordaje.router)
api_router.include_router(pagos.router_usuario)
api_router.include_router(pagos.router_admin)
api_router.include_router(admin_reembolsos.router)
api_router.include_router(webhooks.router)
api_router.include_router(admin_usuarios.router)
api_router.include_router(admin_parametros.router)
api_router.include_router(politica_reembolso.router_publico)
api_router.include_router(politica_reembolso.router_admin)
api_router.include_router(reportes.router)
api_router.include_router(admin_auditoria.router)
api_router.include_router(admin_conciliacion.router)
api_router.include_router(internal_cron.router)
