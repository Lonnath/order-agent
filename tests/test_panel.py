"""Team panel: deliveries, cancellations, escalated conversations and the 24-hour window."""
from datetime import timedelta

import pytest

from app.domain import models
from app.domain.models import ErrorPedido
from app.operacion.panel import hoy_colombia
from tests.conftest import pedido_listo

MANANA = (hoy_colombia() + timedelta(days=1)).isoformat()


def pedido_pagado(servicios, ciudad="Cúcuta"):
    conv_id, pedido = pedido_listo(servicios.agente, ciudad=ciudad)
    servicios.pagos.simular(pedido["pago"]["referencia"], aprobado=True)
    return conv_id, pedido["id"]


def test_ciclo_completo_de_entrega_local(servicios):
    conv_id, pid = pedido_pagado(servicios)
    panel = servicios.panel
    panel.agendar(pid, MANANA, "Mañana (8–12)", "Jhon Pérez", "Laura")
    panel.despachar(pid, None, "Laura")
    p = panel.entregar(pid, "Laura")
    assert p.estado.value == "entregado"
    assert [c.estado.value for c in p.historial] == ["pendiente_pago", "pagado", "agendado", "en_camino", "entregado"]

    avisos = [m["content"] for m in servicios.agente.obtener(conv_id).mensajes if m.get("autor") == "sistema"]
    assert any("agendado" in a for a in avisos) and any("entregado" in a for a in avisos)

    pregunta = servicios.agente.responder(conv_id, "¿Dónde está mi pedido?")
    assert "entregado" in pregunta.respuesta


def test_no_se_agenda_sin_pago(servicios):
    _, pedido = pedido_listo(servicios.agente)
    with pytest.raises(ErrorPedido):
        servicios.panel.agendar(pedido["id"], MANANA, "Tarde", "Jhon Pérez", "Laura")


def test_entrega_local_exige_repartidor_de_la_lista(servicios):
    _, pid = pedido_pagado(servicios)
    with pytest.raises(ErrorPedido, match="repartidor"):
        servicios.panel.agendar(pid, MANANA, "Tarde", "Alguien", "Laura")


def test_no_se_agenda_en_el_pasado(servicios):
    _, pid = pedido_pagado(servicios)
    ayer = (hoy_colombia() - timedelta(days=1)).isoformat()
    with pytest.raises(ErrorPedido, match="pasada"):
        servicios.panel.agendar(pid, ayer, "Tarde", "Jhon Pérez", "Laura")


def test_transportadora_exige_guia(servicios):
    conv_id, pid = pedido_pagado(servicios, ciudad="Bucaramanga")
    servicios.panel.agendar(pid, MANANA, "Recogida", "Transportadora por definir", "Laura")
    with pytest.raises(ErrorPedido, match="guía"):
        servicios.panel.despachar(pid, "", "Laura")
    servicios.panel.despachar(pid, "GUIA-123", "Laura")
    t = servicios.agente.responder(conv_id, "¿Cuál es mi número de guía?")
    assert "GUIA-123" in t.respuesta


def test_cancelar_pagado_avisa_reembolso(servicios):
    conv_id, pid = pedido_pagado(servicios)
    servicios.panel.cancelar(pid, "Sin stock real", "Laura")
    ultimo = servicios.agente.obtener(conv_id).mensajes[-1]["content"]
    assert "reembolso" in ultimo


def test_acciones_exigen_operador(servicios):
    _, pid = pedido_pagado(servicios)
    with pytest.raises(ErrorPedido, match="quién"):
        servicios.panel.entregar(pid, " ")


def test_escalamiento_y_atencion_humana(servicios):
    agente, panel = servicios.agente, servicios.panel
    conv, _ = agente.iniciar("andres")
    t = agente.responder(conv.id, "Quiero hacer un reclamo, me llegó dañada la gorra")
    assert t.herramientas[0]["nombre"] == "escalar_a_humano"
    assert t.conversacion_estado == "escalada"
    assert "Para continuar necesito" not in t.respuesta  # no sigue pidiendo datos

    assert [c.id for c in panel.conversaciones_por_estado("escalada")] == [conv.id]

    silencio = agente.responder(conv.id, "¿Hola?")
    assert silencio.respuesta == "" and silencio.herramientas == []  # the agent no longer replies

    panel.responder(conv.id, "Hola, soy Laura. ¿Me envías foto de la gorra?", "Laura")
    c = agente.obtener(conv.id)
    assert c.estado.value == "humano" and c.operador == "Laura"
    assert c.mensajes[-1]["autor"] == "humano"

    panel.devolver(conv.id, "Laura")
    assert agente.responder(conv.id, "Quiero un termo").herramientas[0]["nombre"] == "agregar_producto"


def test_ventana_de_24_horas(servicios, monkeypatch):
    agente, panel = servicios.agente, servicios.panel
    conv, _ = agente.iniciar("camila")
    agente.responder(conv.id, "Necesito hablar con una persona")

    mas_tarde = models.ahora() + timedelta(hours=25)
    monkeypatch.setattr(models, "ahora", lambda: mas_tarde)
    with pytest.raises(ErrorPedido, match="24 h"):
        panel.responder(conv.id, "Hola", "Laura")


def test_aviso_fuera_de_ventana_queda_en_auditoria(servicios, monkeypatch):
    conv_id, pid = pedido_pagado(servicios)
    mas_tarde = models.ahora() + timedelta(hours=30)
    monkeypatch.setattr(models, "ahora", lambda: mas_tarde)
    import app.operacion.panel as modulo_panel
    monkeypatch.setattr(modulo_panel, "ahora", lambda: mas_tarde)

    antes = len(servicios.agente.obtener(conv_id).mensajes)
    servicios.panel.agendar(pid, (mas_tarde.date() + timedelta(days=1)).isoformat(), "Tarde", "Jhon Pérez", "Laura")
    assert len(servicios.agente.obtener(conv_id).mensajes) == antes  # nothing was written to the customer
    assert any(e.tipo == "aviso_no_enviado" for e in servicios.panel.auditoria_de(pedido_id=pid))


def test_cliente_vuelve_a_comprar_por_el_mismo_chat(servicios):
    conv_id, pid = pedido_pagado(servicios)
    panel = servicios.panel
    panel.agendar(pid, MANANA, "Tarde", "Luisa Díaz", "Laura")
    panel.despachar(pid, None, "Laura")
    panel.entregar(pid, "Laura")

    t = servicios.agente.responder(conv_id, "Quiero una gorra")
    assert t.pedido["id"] != pid and t.pedido["estado"] == "borrador"
    assert t.pedido["cliente"]["nombre"] == "Ana Gómez"  # keeps the customer's details
    assert {p.id for _, p in panel.pedidos()} >= {pid, t.pedido["id"]}
    assert panel.pedido(pid)[1].estado.value == "entregado"


def test_cliente_cancela_pedido_sin_pagar(servicio):
    conv_id, _ = pedido_listo(servicio)
    t = servicio.responder(conv_id, "Cancela mi pedido por favor")
    assert t.pedido["estado"] == "cancelado"


def test_cliente_no_cancela_pedido_pagado(servicios):
    conv_id, _ = pedido_pagado(servicios)
    t = servicios.agente.responder(conv_id, "Cancela mi pedido")
    assert t.herramientas[0]["resultado"]["ok"] is False
    assert t.pedido["estado"] == "pagado"
