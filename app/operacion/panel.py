"""Team panel use cases: deliveries, cancellations and escalated conversations."""
from __future__ import annotations

from datetime import date, timedelta, timezone

from app.agent.service import NoEncontrado
from app.agent.tools import pesos
from app.concurrencia import Candados
from app.domain.models import (
    Conversacion,
    ErrorPedido,
    EstadoConversacion,
    EstadoPedido,
    Pedido,
    TipoEntrega,
    ahora,
)
from app.domain.ports import EventoAuditoria, RegistroAuditoria, RepositorioConversaciones
from app.operacion.acceso import SinPermiso
from app.operacion.avisos import Notificador

ZONA_COLOMBIA = timezone(timedelta(hours=-5), "COT")  # Colombia has no daylight saving time


def hoy_colombia() -> date:
    return ahora().astimezone(ZONA_COLOMBIA).date()


class ServicioPanel:
    def __init__(
        self,
        conversaciones: RepositorioConversaciones,
        repartidores,
        auditoria: RegistroAuditoria,
        notificador: Notificador,
        candados: Candados,
    ):
        self.conversaciones = conversaciones
        self.repartidores = repartidores
        self.auditoria = auditoria
        self.notificador = notificador
        self.candados = candados

    # --- queries ---------------------------------------------------------
    def pedidos(self, estado: str | None = None) -> list[tuple[Conversacion, Pedido]]:
        """Orders with products (empty drafts are of no interest to the team)."""
        filas = []
        for conv in self.conversaciones.listar():
            for pedido in conv.todos_los_pedidos():
                if not pedido.lineas:
                    continue
                if estado and pedido.estado.value != estado:
                    continue
                filas.append((conv, pedido))
        return filas

    def pedido(self, pedido_id: str) -> tuple[Conversacion, Pedido]:
        conv = self.conversaciones.por_pedido(pedido_id)
        pedido = next((p for p in conv.todos_los_pedidos() if p.id == pedido_id), None) if conv else None
        if not pedido:
            raise NoEncontrado("Pedido no encontrado")
        return conv, pedido

    def conversaciones_por_estado(self, estado: str | None = None) -> list[Conversacion]:
        convs = self.conversaciones.listar()
        if estado:
            convs = [c for c in convs if c.estado.value == estado]
        # those waiting for a person first
        orden = {EstadoConversacion.ESCALADA: 0, EstadoConversacion.HUMANO: 1, EstadoConversacion.AGENTE: 2}
        return sorted(convs, key=lambda c: orden[c.estado])

    def conversacion(self, conv_id: str) -> Conversacion:
        conv = self.conversaciones.obtener(conv_id)
        if not conv:
            raise NoEncontrado("Conversación no encontrada")
        return conv

    def auditoria_de(self, pedido_id: str | None = None, conversacion_id: str | None = None) -> list[EventoAuditoria]:
        return self.auditoria.listar(pedido_id=pedido_id, conversacion_id=conversacion_id)

    # --- deliveries ------------------------------------------------------
    def agendar(self, pedido_id: str, fecha: str, franja: str, responsable: str, operador: str) -> Pedido:
        try:
            dia = date.fromisoformat(fecha)
        except ValueError as e:
            raise ErrorPedido("La fecha debe tener el formato AAAA-MM-DD.") from e
        if dia < hoy_colombia():
            raise ErrorPedido("No se puede agendar en una fecha pasada.")

        def accion(conv: Conversacion, p: Pedido) -> str:
            if p.entrega and p.entrega.tipo == TipoEntrega.LOCAL:
                nombres = {r.nombre for r in self.repartidores.listar()}
                if responsable not in nombres:
                    raise ErrorPedido("Las entregas locales se asignan a un repartidor de la lista.")
            p.agendar(fecha, franja.strip(), responsable.strip())
            via = "nuestro repartidor " + responsable if p.entrega and p.entrega.tipo == TipoEntrega.LOCAL else responsable
            return f"Tu pedido #{p.id} quedó agendado para el {fecha} ({franja}) con {via}."

        detalle = {"fecha": fecha, "franja": franja, "responsable": responsable}
        return self._operar(pedido_id, operador, "agendar", accion, detalle)

    def despachar(self, pedido_id: str, guia: str | None, operador: str) -> Pedido:
        def accion(conv: Conversacion, p: Pedido) -> str:
            p.despachar(guia)
            if p.despacho.guia:
                return f"¡Tu pedido #{p.id} va en camino con {p.despacho.responsable}! Número de guía: {p.despacho.guia}."
            return f"¡Tu pedido #{p.id} va en camino! Nuestro repartidor {p.despacho.responsable} te lo lleva hoy."

        return self._operar(pedido_id, operador, "despachar", accion, {"guia": guia})

    def entregar(self, pedido_id: str, operador: str) -> Pedido:
        def accion(conv: Conversacion, p: Pedido) -> str:
            p.marcar_entregado()
            return f"¡Tu pedido #{p.id} fue entregado! Gracias por tu compra."

        return self._operar(pedido_id, operador, "entregar", accion, {})

    def cancelar(self, pedido_id: str, motivo: str, operador: str, permitir_pagados: bool = True) -> Pedido:
        """`permitir_pagados=False` (roles without refund permission): unpaid orders only.
        Checked inside the lock, with the freshly read state: if the payment webhook arrives
        just before, the cancellation is rejected instead of leaving an unauthorized refund."""
        if not motivo.strip():
            raise ErrorPedido("Indica el motivo de la cancelación.")

        def accion(conv: Conversacion, p: Pedido) -> str:
            pagado = p.pagado
            if pagado and not permitir_pagados:
                raise SinPermiso("El pedido ya está pagado: cancelarlo implica un reembolso y lo autoriza un administrador.")
            p.cancelar(motivo.strip())
            texto = f"Tu pedido #{p.id} fue cancelado: {motivo.strip()}."
            if pagado:
                texto += f" Te contactaremos para el reembolso de {pesos(p.total)}."
            return texto

        return self._operar(pedido_id, operador, "cancelar", accion, {"motivo": motivo})

    def _operar(self, pedido_id: str, operador: str, nombre: str, accion, detalle: dict) -> Pedido:
        operador = self._exigir_operador(operador)
        conv, _ = self.pedido(pedido_id)
        with self.candados.de(conv.id):
            conv, pedido = self.pedido(pedido_id)  # re-read while holding the lock
            anterior = pedido.estado.value
            aviso = accion(conv, pedido)
            self.auditoria.registrar(EventoAuditoria(
                "estado_pedido",
                {"accion": nombre, "de": anterior, "a": pedido.estado.value, "operador": operador, **detalle},
                conversacion_id=conv.id, pedido_id=pedido.id,
            ))
            self.notificador.avisar(conv, aviso)
            self.conversaciones.guardar(conv)
            return pedido

    # --- escalated conversations ----------------------------------------
    def tomar(self, conv_id: str, operador: str) -> Conversacion:
        operador = self._exigir_operador(operador)
        with self.candados.de(conv_id):
            conv = self.conversacion(conv_id)
            conv.tomar(operador)
            self._auditar_conv(conv, "conversacion", {"accion": "tomar", "operador": operador})
            self.conversaciones.guardar(conv)
            return conv

    def responder(self, conv_id: str, texto: str, operador: str) -> Conversacion:
        operador = self._exigir_operador(operador)
        if not texto.strip():
            raise ErrorPedido("El mensaje está vacío.")
        with self.candados.de(conv_id):
            conv = self.conversacion(conv_id)
            if not conv.ventana_abierta():
                raise ErrorPedido(
                    "Pasaron más de 24 h desde el último mensaje del cliente: Messenger no permite "
                    "responder normalmente. Contáctalo por teléfono o espera a que escriba."
                )
            if conv.estado != EstadoConversacion.HUMANO or conv.operador != operador:
                conv.tomar(operador)  # replying implies taking over the conversation
            self.notificador.avisar(conv, texto.strip(), autor="humano", operador=operador)
            self.conversaciones.guardar(conv)
            return conv

    def devolver(self, conv_id: str, operador: str) -> Conversacion:
        operador = self._exigir_operador(operador)
        with self.candados.de(conv_id):
            conv = self.conversacion(conv_id)
            conv.devolver_al_agente()
            self._auditar_conv(conv, "conversacion", {"accion": "devolver_al_agente", "operador": operador})
            self.conversaciones.guardar(conv)
            return conv

    def _auditar_conv(self, conv: Conversacion, tipo: str, detalle: dict) -> None:
        self.auditoria.registrar(EventoAuditoria(tipo, detalle, conversacion_id=conv.id, pedido_id=conv.pedido.id))

    @staticmethod
    def _exigir_operador(operador: str) -> str:
        if not (operador or "").strip():
            raise ErrorPedido("Indica quién realiza la acción.")
        return operador.strip()


def resumen_pedido(conv: Conversacion, pedido: Pedido) -> dict:
    """Row of the panel's orders table."""
    return {
        "id": pedido.id,
        "conversacion_id": conv.id,
        "estado": pedido.estado.value,
        "total": pedido.total,
        "cliente": pedido.cliente.nombre,
        "ciudad": pedido.entrega.ciudad if pedido.entrega else None,
        "tipo_entrega": pedido.entrega.tipo.value if pedido.entrega else None,
        "pago": pedido.pago.estado.value if pedido.pago else None,
        "fecha_entrega": pedido.despacho.fecha if pedido.despacho else None,
        "actualizado": (pedido.historial[-1].momento if pedido.historial else conv.creada).isoformat(),
    }


ESTADOS_ACTIVOS = [e.value for e in EstadoPedido if e != EstadoPedido.BORRADOR]
