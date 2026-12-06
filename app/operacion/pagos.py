"""Payment confirmation. The ONLY way for an order to become "pagado" (business rule 1)."""
from __future__ import annotations

from dataclasses import dataclass

from app.agent.service import NoEncontrado
from app.agent.tools import pesos
from app.concurrencia import Candados
from app.domain.models import Conversacion, ErrorPedido, EstadoPago, Pedido
from app.domain.ports import (
    EventoAuditoria,
    FirmaInvalida,
    PasarelaPago,
    RegistroAuditoria,
    RepositorioConversaciones,
)
from app.operacion.avisos import Notificador


class SimulacionNoDisponible(RuntimeError):
    """The configured gateway is real: payments cannot be simulated."""


@dataclass
class ResultadoWebhook:
    pedido_id: str
    estado_pedido: str
    estado_pago: str
    aplicado: bool  # False = repeated event, nothing changed


def pedido_de_referencia(referencia: str) -> str:
    """References have the form <pedido_id>-<suffix>."""
    return referencia.split("-", 1)[0]


class ServicioPagos:
    def __init__(
        self,
        pasarela: PasarelaPago,
        conversaciones: RepositorioConversaciones,
        auditoria: RegistroAuditoria,
        notificador: Notificador,
        candados: Candados,
    ):
        self.pasarela = pasarela
        self.conversaciones = conversaciones
        self.auditoria = auditoria
        self.notificador = notificador
        self.candados = candados

    # --- webhook ---------------------------------------------------------
    def procesar_webhook(self, cuerpo: bytes, cabeceras: dict[str, str]) -> ResultadoWebhook:
        """1) validates the signature, 2) re-checks the transaction, 3) applies the result to the order."""
        try:
            transaccion_id = self.pasarela.verificar_evento(cuerpo, cabeceras)
        except FirmaInvalida as e:
            self.auditoria.registrar(EventoAuditoria("pago", {"resultado": "firma_invalida", "error": str(e)}))
            raise
        tx = self.pasarela.consultar_transaccion(transaccion_id)  # the webhook body is not trusted

        conv = self.conversaciones.por_pedido(pedido_de_referencia(tx.referencia))
        if not conv:
            self.auditoria.registrar(EventoAuditoria("pago", {"resultado": "pedido_desconocido", "referencia": tx.referencia}))
            raise NoEncontrado(f"No hay pedido para la referencia {tx.referencia}")

        with self.candados.de(conv.id):
            conv = self.conversaciones.obtener(conv.id) or conv  # re-read while holding the lock
            pedido = self._pedido(conv, tx.referencia)
            detalle = {"transaccion_id": tx.id, "referencia": tx.referencia, "monto": tx.monto, "estado": tx.estado}
            try:
                aplicado = pedido.registrar_pago(tx.referencia, tx.id, tx.monto, tx.aprobada)
            except ErrorPedido as e:
                # Payment that does not add up (different amount, double payment...): a person reviews it.
                self.auditoria.registrar(EventoAuditoria(
                    "pago", {**detalle, "resultado": "inconsistente", "error": str(e)},
                    conversacion_id=conv.id, pedido_id=pedido.id,
                ))
                conv.escalar(f"Revisar pago {tx.id}: {e}")
                self.conversaciones.guardar(conv)
                raise

            if aplicado:
                self.auditoria.registrar(EventoAuditoria(
                    "pago", {**detalle, "resultado": "aprobado" if tx.aprobada else "rechazado"},
                    conversacion_id=conv.id, pedido_id=pedido.id,
                ))
                if pedido is conv.pedido:
                    self._avisar_resultado(conv, pedido, tx.aprobada)
                self.conversaciones.guardar(conv)
            return ResultadoWebhook(pedido.id, pedido.estado.value, pedido.pago.estado.value, aplicado)

    def _avisar_resultado(self, conv: Conversacion, pedido: Pedido, aprobado: bool) -> None:
        if aprobado:
            texto = (f"¡Recibimos tu pago de {pesos(pedido.total)} para el pedido #{pedido.id}! "
                     "Te avisaremos por aquí cuando agendemos la entrega.")
        else:
            texto = f"El pago del pedido #{pedido.id} fue rechazado. Si quieres, pídeme un link nuevo para intentarlo otra vez."
        self.notificador.avisar(conv, texto)

    @staticmethod
    def _pedido(conv: Conversacion, referencia: str) -> Pedido:
        pedido_id = pedido_de_referencia(referencia)
        pedido = next((p for p in conv.todos_los_pedidos() if p.id == pedido_id), None)
        if not pedido:
            raise NoEncontrado(f"No hay pedido para la referencia {referencia}")
        return pedido

    # --- simulated checkout ---------------------------------------------
    def info_checkout(self, referencia: str) -> dict:
        conv, pedido = self._buscar_referencia(referencia)
        return {
            "referencia": referencia,
            "pedido_id": pedido.id,
            "monto": pedido.pago.monto,
            "estado_pago": pedido.pago.estado.value if pedido.pago.referencia == referencia else "reemplazado",
            "estado_pedido": pedido.estado.value,
            "lineas": [{"nombre": l.producto.nombre, "cantidad": l.cantidad, "subtotal": l.subtotal} for l in pedido.lineas],
            "cliente": pedido.cliente.nombre,
        }

    def simular(self, referencia: str, aprobado: bool) -> ResultadoWebhook:
        """The simulated checkout builds the same signed webhook as the gateway and processes it the same way."""
        simular = getattr(self.pasarela, "simular_pago", None)
        if not simular:
            raise SimulacionNoDisponible("La pasarela configurada no permite simular pagos.")
        _, pedido = self._buscar_referencia(referencia)
        if pedido.pago.referencia != referencia or pedido.pago.estado != EstadoPago.PENDIENTE:
            raise ErrorPedido("Este link de pago ya no está vigente.")
        cuerpo, cabeceras = simular(referencia, pedido.pago.monto, aprobado)
        return self.procesar_webhook(cuerpo, cabeceras)

    def _buscar_referencia(self, referencia: str) -> tuple[Conversacion, Pedido]:
        conv = self.conversaciones.por_pedido(pedido_de_referencia(referencia))
        if not conv:
            raise NoEncontrado("Link de pago no encontrado")
        pedido = self._pedido(conv, referencia)
        if not pedido.pago:
            raise NoEncontrado("Link de pago no encontrado")
        return conv, pedido
