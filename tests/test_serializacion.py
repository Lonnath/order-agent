from datetime import timedelta

from app.adapters.serializacion import conversacion_a_json, conversacion_desde_json
from app.operacion.panel import hoy_colombia
from tests.conftest import pedido_listo


def test_ida_y_vuelta_conserva_todo(servicios):
    conv_id, pedido = pedido_listo(servicios.agente, ciudad="Bucaramanga")
    servicios.pagos.simular(pedido["pago"]["referencia"], aprobado=True)
    manana = (hoy_colombia() + timedelta(days=1)).isoformat()
    servicios.panel.agendar(pedido["id"], manana, "Tarde", "Transportadora por definir", "Laura")
    servicios.agente.responder(conv_id, "Quiero hacer un reclamo")

    original = servicios.agente.obtener(conv_id)
    copia = conversacion_desde_json(conversacion_a_json(original))
    assert copia.pedido.a_dict() == original.pedido.a_dict()
    assert copia.mensajes == original.mensajes
    assert copia.estado == original.estado and copia.motivo_escalamiento == original.motivo_escalamiento
    assert copia.ultimo_mensaje_cliente == original.ultimo_mensaje_cliente
