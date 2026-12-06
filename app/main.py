"""FastAPI application: API + static pages (simulated chat, team panel and simulated checkout)."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import chat, errores, pagos, panel
from app.config import Settings
from app.container import Servicios, crear_servicios

STATIC = Path(__file__).resolve().parent / "static"


def crear_app(servicios: Servicios | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.desde_entorno()
    app = FastAPI(title="Agente de pedidos", version="0.2.0")
    app.state.settings = settings
    app.state.servicios = servicios or crear_servicios(settings)

    errores.registrar(app)
    app.include_router(chat.router)
    app.include_router(pagos.router)
    app.include_router(panel.router_sesion)
    app.include_router(panel.router)

    @app.get("/", include_in_schema=False)
    def inicio():
        return FileResponse(STATIC / "index.html")

    @app.get("/panel", include_in_schema=False)
    def pagina_panel():
        return FileResponse(STATIC / "panel.html")

    @app.get("/pagar/{referencia}", include_in_schema=False)
    def pagina_pago(referencia: str):
        return FileResponse(STATIC / "pagar.html")  # the JS reads the reference from the URL

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = crear_app()
