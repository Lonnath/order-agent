"""Customer chat routes (used by the simulator today; by the Messenger webhook later)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.agent.service import AgenteService, mensajes_visibles
from app.concurrencia import ConflictoConcurrencia

router = APIRouter(prefix="/api", tags=["chat"])


class NuevaConversacion(BaseModel):
    asesor_id: str


class CambioAsesor(BaseModel):
    asesor_id: str


class MensajeCliente(BaseModel):
    texto: str = Field(min_length=1, max_length=2000)


def agente(request: Request) -> AgenteService:
    return request.app.state.servicios.agente


@router.get("/salud")
def salud(request: Request):
    s = agente(request)
    return {
        "ok": True,
        "llm": s.llm.nombre,
        "busqueda": s.ejecutor.buscador.nombre,
        "pasarela": s.ejecutor.pasarela.nombre,
        "persistencia": request.app.state.settings.persistencia,
        "ciudad_base": s.ciudad_base,
    }


@router.get("/asesores")
def asesores(request: Request):
    return [
        {"id": a.id, "nombre": a.nombre, "tono": a.tono, "muletilla": a.muletilla, "genero": a.genero}
        for a in agente(request).asesores.listar()
    ]


@router.post("/conversaciones", status_code=201)
def nueva(datos: NuevaConversacion, request: Request):
    conv, saludo = agente(request).iniciar(datos.asesor_id)
    return {
        "id": conv.id,
        "asesor_id": conv.asesor_id,
        "saludo": saludo,
        "pedido": conv.pedido.a_dict(),
        "estado": conv.estado.value,
        "ultimo_n": len(conv.mensajes) - 1,
    }


@router.get("/conversaciones/{conv_id}")
def ver(conv_id: str, request: Request, desde: int = Query(0, ge=0)):
    """Visible history. With `desde`, only new messages (the simulator polls this every few seconds)."""
    conv = agente(request).obtener(conv_id)
    return {
        "id": conv.id,
        "asesor_id": conv.asesor_id,
        "estado": conv.estado.value,
        "mensajes": mensajes_visibles(conv, desde),
        "pedido": conv.pedido.a_dict(),
        "ultimo_n": len(conv.mensajes) - 1,
    }


@router.put("/conversaciones/{conv_id}/asesor")
def cambiar_asesor(conv_id: str, datos: CambioAsesor, request: Request):
    conv = agente(request).cambiar_asesor(conv_id, datos.asesor_id)
    return {"id": conv.id, "asesor_id": conv.asesor_id}


@router.post("/conversaciones/{conv_id}/mensajes")
def mensaje(conv_id: str, datos: MensajeCliente, request: Request):
    try:
        turno = agente(request).responder(conv_id, datos.texto)
    except (LookupError, ConflictoConcurrencia):
        raise  # translated by app/api/errores.py
    except RuntimeError as e:  # LLM provider down, etc.
        raise HTTPException(502, str(e)) from e
    return {
        "respuesta": turno.respuesta,
        "herramientas": turno.herramientas,
        "pedido": turno.pedido,
        "asesor_id": turno.asesor_id,
        "estado": turno.conversacion_estado,
        "ultimo_n": turno.ultimo_n,
    }
