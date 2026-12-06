"""Messages the system or a person writes to the customer outside the agent's turn."""
from __future__ import annotations

from app.domain.models import Conversacion
from app.domain.ports import EventoAuditoria, RegistroAuditoria


class Notificador:
    """Writes into the customer's conversation, honoring Messenger's 24-hour window.

    Today "sending" means appending the message to the history (the simulator shows it).
    With Messenger, the channel adapter will be called here. Outside the window nothing is
    sent: it is recorded in the audit log so the team can decide (e.g. call the customer).
    """

    def __init__(self, auditoria: RegistroAuditoria):
        self.auditoria = auditoria

    def avisar(self, conv: Conversacion, texto: str, autor: str = "sistema", operador: str | None = None) -> bool:
        evento = {"texto": texto, "autor": autor, "operador": operador}
        if not conv.ventana_abierta():
            self.auditoria.registrar(EventoAuditoria(
                "aviso_no_enviado", {**evento, "razon": "ventana de 24 h cerrada"},
                conversacion_id=conv.id, pedido_id=conv.pedido.id,
            ))
            return False
        mensaje = {"role": "assistant", "content": texto, "autor": autor}
        if operador:
            mensaje["operador"] = operador
        conv.mensajes.append(mensaje)
        self.auditoria.registrar(EventoAuditoria("aviso", evento, conversacion_id=conv.id, pedido_id=conv.pedido.id))
        return True
