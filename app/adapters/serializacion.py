"""Conversation <-> JSON to store it in full (history, current order and previous ones).

It lives in the adapters because it is a persistence detail: the domain knows nothing about JSON.
"""
from __future__ import annotations

from datetime import datetime

from app.domain.models import (
    CambioEstado,
    Cliente,
    Conversacion,
    Despacho,
    Entrega,
    EstadoConversacion,
    EstadoPago,
    EstadoPedido,
    LineaPedido,
    Pago,
    Pedido,
    Producto,
    TipoEntrega,
)


def _fecha(valor: str | None) -> datetime | None:
    return datetime.fromisoformat(valor) if valor else None


def pedido_a_json(p: Pedido) -> dict:
    return {
        "id": p.id,
        "estado": p.estado.value,
        "lineas": [
            {"producto": {"id": l.producto.id, "nombre": l.producto.nombre, "precio": l.producto.precio,
                          "stock": l.producto.stock, "descripcion": l.producto.descripcion},
             "cantidad": l.cantidad}
            for l in p.lineas
        ],
        "cliente": {"nombre": p.cliente.nombre, "telefono": p.cliente.telefono},
        "entrega": None if not p.entrega else {
            "tipo": p.entrega.tipo.value, "direccion": p.entrega.direccion,
            "ciudad": p.entrega.ciudad, "franja": p.entrega.franja,
        },
        "pago": None if not p.pago else {
            "referencia": p.pago.referencia, "monto": p.pago.monto, "url": p.pago.url,
            "estado": p.pago.estado.value, "transaccion_id": p.pago.transaccion_id,
        },
        "despacho": None if not p.despacho else {
            "fecha": p.despacho.fecha, "franja": p.despacho.franja,
            "responsable": p.despacho.responsable, "guia": p.despacho.guia,
        },
        "historial": [{"estado": c.estado.value, "momento": c.momento.isoformat(), "nota": c.nota} for c in p.historial],
    }


def pedido_desde_json(d: dict) -> Pedido:
    e, pg, de = d.get("entrega"), d.get("pago"), d.get("despacho")
    return Pedido(
        id=d["id"],
        estado=EstadoPedido(d["estado"]),
        lineas=[LineaPedido(Producto(**l["producto"]), l["cantidad"]) for l in d["lineas"]],
        cliente=Cliente(**d["cliente"]),
        entrega=Entrega(TipoEntrega(e["tipo"]), e["direccion"], e["ciudad"], e.get("franja")) if e else None,
        pago=Pago(pg["referencia"], pg["monto"], pg["url"], EstadoPago(pg["estado"]), pg.get("transaccion_id")) if pg else None,
        despacho=Despacho(**de) if de else None,
        historial=[CambioEstado(EstadoPedido(c["estado"]), _fecha(c["momento"]), c.get("nota", "")) for c in d["historial"]],
    )


def conversacion_a_json(c: Conversacion) -> dict:
    return {
        "id": c.id,
        "asesor_id": c.asesor_id,
        "estado": c.estado.value,
        "motivo_escalamiento": c.motivo_escalamiento,
        "operador": c.operador,
        "creada": c.creada.isoformat(),
        "ultimo_mensaje_cliente": c.ultimo_mensaje_cliente.isoformat() if c.ultimo_mensaje_cliente else None,
        "mensajes": c.mensajes,
        "pedido": pedido_a_json(c.pedido),
        "pedidos_anteriores": [pedido_a_json(p) for p in c.pedidos_anteriores],
    }


def conversacion_desde_json(d: dict, version: int = 0) -> Conversacion:
    return Conversacion(
        id=d["id"],
        asesor_id=d["asesor_id"],
        estado=EstadoConversacion(d["estado"]),
        motivo_escalamiento=d.get("motivo_escalamiento"),
        operador=d.get("operador"),
        creada=_fecha(d["creada"]),
        ultimo_mensaje_cliente=_fecha(d.get("ultimo_mensaje_cliente")),
        mensajes=d["mensajes"],
        pedido=pedido_desde_json(d["pedido"]),
        pedidos_anteriores=[pedido_desde_json(p) for p in d.get("pedidos_anteriores", [])],
        version=version,
    )
