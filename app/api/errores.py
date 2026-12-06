"""Translates core errors into HTTP responses."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.concurrencia import ConflictoConcurrencia
from app.domain.models import ErrorPedido
from app.domain.ports import FirmaInvalida
from app.operacion.acceso import DemasiadosIntentos, NoAutenticado, SinPermiso
from app.operacion.pagos import SimulacionNoDisponible


def _respuesta(estado: int):
    async def manejador(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=estado)

    return manejador


async def _no_encontrado(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, (KeyError, IndexError)):  # programming bug, not "not found"
        return JSONResponse({"detail": "Error interno"}, status_code=500)
    return JSONResponse({"detail": str(exc)}, status_code=404)


def registrar(app: FastAPI) -> None:
    app.add_exception_handler(LookupError, _no_encontrado)             # NoEncontrado and unknown transactions
    app.add_exception_handler(ErrorPedido, _respuesta(409))            # business rule: the message is safe to display
    app.add_exception_handler(ConflictoConcurrencia, _respuesta(409))  # another process saved first
    app.add_exception_handler(FirmaInvalida, _respuesta(401))          # webhook that does not come from the gateway
    app.add_exception_handler(SimulacionNoDisponible, _respuesta(404))
    app.add_exception_handler(NoAutenticado, _respuesta(401))          # panel without a valid session
    app.add_exception_handler(DemasiadosIntentos, _respuesta(429))     # temporary lock after wrong passwords
    app.add_exception_handler(SinPermiso, _respuesta(403))             # the role does not allow the action
