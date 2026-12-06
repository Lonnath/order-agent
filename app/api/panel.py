"""Team panel routes: session, orders, deliveries and escalated conversations.

All of /api/panel/* requires a session, except starting one. Who performs each action comes from
the session (never from the request body), so the audit log cannot be forged from the browser.
"""
from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.agent.service import mensajes_visibles
from app.domain.models import Conversacion, Operador, Pedido
from app.operacion.acceso import Permiso, ServicioAcceso, exigir_permiso, permisos_de
from app.operacion.panel import ServicioPanel, resumen_pedido

COOKIE_SESION = "sesion_panel"
METODOS_SEGUROS = {"GET", "HEAD", "OPTIONS"}


def acceso(request: Request) -> ServicioAcceso:
    return request.app.state.servicios.acceso


def panel(request: Request) -> ServicioPanel:
    return request.app.state.servicios.panel


def mismo_origen(request: Request) -> None:
    """Extra CSRF defense (on top of SameSite=Strict): if the browser sends Origin, it must be this site."""
    origen = request.headers.get("origin")
    if request.method not in METODOS_SEGUROS and origen and urlsplit(origen).netloc != request.headers.get("host"):
        raise HTTPException(403, "Origen no permitido.")


def operador_actual(request: Request) -> Operador:
    return acceso(request).validar(request.cookies.get(COOKIE_SESION))


OperadorActual = Annotated[Operador, Depends(operador_actual)]


def _requiere(permiso: Permiso):
    """Dependency: logged-in operator whose role includes `permiso` (otherwise 403)."""
    def dependencia(op: OperadorActual) -> Operador:
        exigir_permiso(op, permiso)
        return op

    return dependencia


# Created only once: FastAPI caches each dependency per function within a request.
_ver = _requiere(Permiso.VER)
PuedeEntregar = Annotated[Operador, Depends(_requiere(Permiso.ENTREGAS))]
PuedeConversar = Annotated[Operador, Depends(_requiere(Permiso.CONVERSACIONES))]
PuedeCancelar = Annotated[Operador, Depends(_requiere(Permiso.CANCELAR))]

# Session: no prior session required (but same origin is).
router_sesion = APIRouter(prefix="/api/panel", tags=["panel"], dependencies=[Depends(mismo_origen)])
# Everything else: session with view permission; actions also require their own permission.
router = APIRouter(prefix="/api/panel", tags=["panel"], dependencies=[Depends(mismo_origen), Depends(_ver)])


class Credenciales(BaseModel):
    usuario: str = Field(min_length=1, max_length=40)
    clave: str = Field(min_length=1, max_length=200)


class Agendar(BaseModel):
    fecha: str = Field(description="AAAA-MM-DD")
    franja: str = Field(min_length=1, max_length=60)
    responsable: str = Field(min_length=1, max_length=80)


class Despachar(BaseModel):
    guia: str | None = Field(default=None, max_length=60)


class Cancelar(BaseModel):
    motivo: str = Field(min_length=1, max_length=300)


class Responder(BaseModel):
    texto: str = Field(min_length=1, max_length=2000)


def _operador(op: Operador) -> dict:
    """The UI uses `permisos` to hide what cannot be done; the server is the one that decides."""
    return {"usuario": op.usuario, "nombre": op.nombre, "rol": op.rol,
            "permisos": sorted(p.value for p in permisos_de(op))}


# --- session --------------------------------------------------------------------
@router_sesion.post("/sesion")
def iniciar_sesion(datos: Credenciales, request: Request, response: Response):
    token, op = acceso(request).iniciar_sesion(datos.usuario, datos.clave)
    settings = request.app.state.settings
    response.set_cookie(
        COOKIE_SESION, token,
        max_age=settings.panel_sesion_horas * 3600,
        httponly=True,                                    # JS cannot read it
        samesite="strict",                                # not sent on requests from other sites
        secure=settings.url_publica.startswith("https"),  # HTTPS only when the site uses it
        path="/api/panel",
    )
    return _operador(op)


@router_sesion.get("/sesion")
def sesion_actual(request: Request):
    return _operador(operador_actual(request))


@router_sesion.delete("/sesion", status_code=204)
def cerrar_sesion(response: Response):
    response.delete_cookie(COOKIE_SESION, path="/api/panel")


# --- response helpers ----------------------------------------------------------
def _auditoria(eventos) -> list[dict]:
    return [
        {"tipo": e.tipo, "detalle": e.detalle, "momento": e.momento.isoformat() if e.momento else None,
         "pedido_id": e.pedido_id, "conversacion_id": e.conversacion_id}
        for e in eventos
    ]


def _conversacion(conv: Conversacion, con_mensajes: bool = False) -> dict:
    ultimo = next((m["content"] for m in reversed(conv.mensajes) if m["role"] == "user"), None)
    datos = {
        "id": conv.id,
        "estado": conv.estado.value,
        "asesor_id": conv.asesor_id,
        "operador": conv.operador,
        "motivo_escalamiento": conv.motivo_escalamiento,
        "cliente": conv.pedido.cliente.nombre,
        "pedido_id": conv.pedido.id,
        "pedido_estado": conv.pedido.estado.value,
        "ultimo_mensaje": ultimo,
        "ultimo_mensaje_cliente": conv.ultimo_mensaje_cliente.isoformat() if conv.ultimo_mensaje_cliente else None,
        "ventana_abierta": conv.ventana_abierta(),
        "creada": conv.creada.isoformat(),
    }
    if con_mensajes:
        datos["mensajes"] = mensajes_visibles(conv)
    return datos


def _pedido(conv: Conversacion, pedido: Pedido, s: ServicioPanel) -> dict:
    return {
        **pedido.a_dict(),
        "conversacion": _conversacion(conv),
        "auditoria": _auditoria(s.auditoria_de(pedido_id=pedido.id)),
    }


# --- orders ------------------------------------------------------------------
@router.get("/resumen")
def resumen(request: Request):
    s = panel(request)
    conteo: dict[str, int] = {}
    for _, p in s.pedidos():
        conteo[p.estado.value] = conteo.get(p.estado.value, 0) + 1
    escaladas = sum(1 for c in s.conversaciones_por_estado("escalada"))
    return {"pedidos_por_estado": conteo, "conversaciones_escaladas": escaladas}


@router.get("/pedidos")
def pedidos(request: Request, estado: str | None = Query(None)):
    return [resumen_pedido(c, p) for c, p in panel(request).pedidos(estado)]


@router.get("/pedidos/{pedido_id}")
def pedido(pedido_id: str, request: Request):
    s = panel(request)
    conv, p = s.pedido(pedido_id)
    return _pedido(conv, p, s)


@router.post("/pedidos/{pedido_id}/agendar")
def agendar(pedido_id: str, datos: Agendar, request: Request, op: PuedeEntregar):
    s = panel(request)
    s.agendar(pedido_id, datos.fecha, datos.franja, datos.responsable, op.nombre)
    return _pedido(*s.pedido(pedido_id), s)


@router.post("/pedidos/{pedido_id}/despachar")
def despachar(pedido_id: str, datos: Despachar, request: Request, op: PuedeEntregar):
    s = panel(request)
    s.despachar(pedido_id, datos.guia, op.nombre)
    return _pedido(*s.pedido(pedido_id), s)


@router.post("/pedidos/{pedido_id}/entregar")
def entregar(pedido_id: str, request: Request, op: PuedeEntregar):
    s = panel(request)
    s.entregar(pedido_id, op.nombre)
    return _pedido(*s.pedido(pedido_id), s)


@router.post("/pedidos/{pedido_id}/cancelar")
def cancelar(pedido_id: str, datos: Cancelar, request: Request, op: PuedeCancelar):
    s = panel(request)
    s.cancelar(pedido_id, datos.motivo, op.nombre, permitir_pagados=Permiso.CANCELAR_PAGADOS in permisos_de(op))
    return _pedido(*s.pedido(pedido_id), s)


@router.get("/repartidores")
def repartidores(request: Request):
    r = panel(request).repartidores
    return {
        "repartidores": [{"id": x.id, "nombre": x.nombre, "telefono": x.telefono} for x in r.listar()],
        "transportadoras": r.transportadoras,
    }


# --- conversations -----------------------------------------------------------
@router.get("/conversaciones")
def conversaciones(request: Request, estado: str | None = Query(None)):
    return [_conversacion(c) for c in panel(request).conversaciones_por_estado(estado)]


@router.get("/conversaciones/{conv_id}")
def conversacion(conv_id: str, request: Request):
    s = panel(request)
    conv = s.conversacion(conv_id)
    return {
        **_conversacion(conv, con_mensajes=True),
        "pedido": conv.pedido.a_dict(),
        "auditoria": _auditoria(s.auditoria_de(conversacion_id=conv.id)),
    }


@router.post("/conversaciones/{conv_id}/tomar")
def tomar(conv_id: str, request: Request, op: PuedeConversar):
    return _conversacion(panel(request).tomar(conv_id, op.nombre), con_mensajes=True)


@router.post("/conversaciones/{conv_id}/responder")
def responder(conv_id: str, datos: Responder, request: Request, op: PuedeConversar):
    return _conversacion(panel(request).responder(conv_id, datos.texto, op.nombre), con_mensajes=True)


@router.post("/conversaciones/{conv_id}/devolver")
def devolver(conv_id: str, request: Request, op: PuedeConversar):
    return _conversacion(panel(request).devolver(conv_id, op.nombre), con_mensajes=True)
