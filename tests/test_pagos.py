"""Business rule 1: an order only becomes "pagado" through the gateway's verified webhook."""
import json

import pytest

from app.adapters.pagos.simulada import CABECERA_FIRMA
from app.domain.models import ErrorPedido
from app.domain.ports import FirmaInvalida
from tests.conftest import pedido_listo


def test_confirmar_genera_link_de_pago(servicio):
    _, pedido = pedido_listo(servicio)
    assert pedido["pago"]["estado"] == "pendiente"
    assert pedido["pago"]["url"].startswith("http://prueba/pagar/")
    assert pedido["pago"]["monto"] == pedido["total"] == 70000


def test_el_cliente_no_puede_marcar_pagado_diciendolo(servicio):
    conv_id, _ = pedido_listo(servicio)
    t = servicio.responder(conv_id, "Ya pagué, te mando el pantallazo del comprobante")
    assert [h["nombre"] for h in t.herramientas] == ["estado_pedido"]
    assert t.pedido["estado"] == "pendiente_pago"
    assert "todavía no nos confirma" in t.respuesta


def test_pago_aprobado_por_webhook(servicios):
    conv_id, pedido = pedido_listo(servicios.agente)
    r = servicios.pagos.simular(pedido["pago"]["referencia"], aprobado=True)
    assert (r.estado_pedido, r.estado_pago, r.aplicado) == ("pagado", "aprobado", True)

    conv = servicios.agente.obtener(conv_id)
    assert "Recibimos tu pago" in conv.mensajes[-1]["content"]  # notice to the customer
    tipos = [e.detalle.get("resultado") for e in servicios.panel.auditoria_de(pedido_id=pedido["id"]) if e.tipo == "pago"]
    assert tipos == ["aprobado"]


def test_webhook_repetido_es_idempotente(servicios, pasarela):
    _, pedido = pedido_listo(servicios.agente)
    cuerpo, cabeceras = pasarela.simular_pago(pedido["pago"]["referencia"], pedido["total"], True)
    assert servicios.pagos.procesar_webhook(cuerpo, cabeceras).aplicado is True
    assert servicios.pagos.procesar_webhook(cuerpo, cabeceras).aplicado is False


def test_firma_invalida_no_cambia_nada(servicios, pasarela):
    conv_id, pedido = pedido_listo(servicios.agente)
    cuerpo, _ = pasarela.simular_pago(pedido["pago"]["referencia"], pedido["total"], True)
    with pytest.raises(FirmaInvalida):
        servicios.pagos.procesar_webhook(cuerpo, {CABECERA_FIRMA: "0" * 64})
    assert servicios.agente.obtener(conv_id).pedido.estado.value == "pendiente_pago"


def test_cuerpo_alterado_invalida_la_firma(servicios, pasarela):
    _, pedido = pedido_listo(servicios.agente)
    cuerpo, cabeceras = pasarela.simular_pago(pedido["pago"]["referencia"], pedido["total"], True)
    alterado = cuerpo.replace(b"APPROVED", b"APPROVED ")
    with pytest.raises(FirmaInvalida):
        servicios.pagos.procesar_webhook(alterado, cabeceras)


def test_se_reconsulta_la_transaccion_en_la_pasarela(servicios, pasarela):
    """A properly signed webhook for a transaction the gateway does not know is not applied."""
    _, pedido = pedido_listo(servicios.agente)
    cuerpo = json.dumps({"datos": {"transaccion_id": "TX-FALSA"}}).encode()
    with pytest.raises(LookupError):
        servicios.pagos.procesar_webhook(cuerpo, {CABECERA_FIRMA: pasarela.firmar(cuerpo)})


def test_monto_distinto_escala_a_humano(servicios, pasarela):
    conv_id, pedido = pedido_listo(servicios.agente)
    cuerpo, cabeceras = pasarela.simular_pago(pedido["pago"]["referencia"], 1000, True)
    with pytest.raises(ErrorPedido, match="no coincide"):
        servicios.pagos.procesar_webhook(cuerpo, cabeceras)
    conv = servicios.agente.obtener(conv_id)
    assert conv.pedido.estado.value == "pendiente_pago"
    assert conv.estado.value == "escalada"


def test_pago_rechazado_permite_link_nuevo(servicios):
    conv_id, pedido = pedido_listo(servicios.agente)
    ref1 = pedido["pago"]["referencia"]
    r = servicios.pagos.simular(ref1, aprobado=False)
    assert (r.estado_pedido, r.estado_pago) == ("pendiente_pago", "rechazado")

    t = servicios.agente.responder(conv_id, "Mándame otro link de pago")
    assert t.herramientas[0]["nombre"] == "link_de_pago"
    ref2 = t.pedido["pago"]["referencia"]
    assert ref2 != ref1 and t.pedido["pago"]["estado"] == "pendiente"

    with pytest.raises(ErrorPedido, match="vigente"):
        servicios.pagos.simular(ref1, aprobado=True)  # the old link no longer works
    assert servicios.pagos.simular(ref2, aprobado=True).estado_pedido == "pagado"


def test_link_vigente_se_reutiliza(servicio):
    conv_id, pedido = pedido_listo(servicio)
    t = servicio.responder(conv_id, "¿Cómo pago?")
    assert t.pedido["pago"]["referencia"] == pedido["pago"]["referencia"]
    assert pedido["pago"]["url"] in t.respuesta
