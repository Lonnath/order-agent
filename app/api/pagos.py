"""Gateway webhook and simulated checkout."""
from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.operacion.pagos import ServicioPagos

router = APIRouter(prefix="/api", tags=["pagos"])


class ResultadoSimulado(BaseModel):
    aprobado: bool


def pagos(request: Request) -> ServicioPagos:
    return request.app.state.servicios.pagos


@router.post("/pagos/webhook")
async def webhook(request: Request):
    """The gateway notifies here. The RAW body is read: the signature is computed over the exact bytes."""
    cuerpo = await request.body()
    resultado = await run_in_threadpool(pagos(request).procesar_webhook, cuerpo, dict(request.headers))
    return asdict(resultado)


@router.get("/simulador/pagos/{referencia}")
def info_checkout(referencia: str, request: Request):
    return pagos(request).info_checkout(referencia)


@router.post("/simulador/pagos/{referencia}")
def pagar_simulado(referencia: str, datos: ResultadoSimulado, request: Request):
    return asdict(pagos(request).simular(referencia, datos.aprobado))
