from app.adapters.llm.fake import LLMFalso
from app.config import Settings


def test_por_defecto_no_se_usa_ollama(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert Settings().llm_provider == "fake"


def test_saludo_depende_del_asesor(servicio):
    _, saludo_v = servicio.iniciar("valentina")
    _, saludo_a = servicio.iniciar("andres")
    assert "Valentina" in saludo_v
    assert "le ayudo" in saludo_a  # Andrés uses the formal "usted"


def test_flujo_completo_de_pedido(servicio):
    conv, _ = servicio.iniciar("valentina")
    t = servicio.responder(conv.id, "Quiero 2 camisetas y una gorra")
    assert [h["nombre"] for h in t.herramientas] == ["agregar_producto", "agregar_producto"]
    assert t.pedido["total"] == 2 * 35000 + 28000

    t = servicio.responder(conv.id, "Me llamo Ana Gómez, mi teléfono es 3220000000")
    assert t.pedido["cliente"] == {"nombre": "Ana Gómez", "telefono": "3220000000"}

    t = servicio.responder(conv.id, "Mi dirección es Calle 10 # 5-20 barrio Centro, Cúcuta")
    assert t.pedido["entrega"]["tipo"] == "local"
    assert t.pedido["faltantes"] == []

    t = servicio.responder(conv.id, "Confirmo el pedido")
    assert t.pedido["estado"] == "pendiente_pago"


def test_entrega_fuera_de_la_ciudad_va_por_transportadora(servicio):
    conv, _ = servicio.iniciar("camila")
    t = servicio.responder(conv.id, "Envíalo a Carrera 7 # 12-30, Bucaramanga")
    assert t.pedido["entrega"]["tipo"] == "nacional"
    assert "transportadora" in t.respuesta


def test_personalidad_cambia_con_el_asesor(servicio):
    conv, _ = servicio.iniciar("valentina")
    t1 = servicio.responder(conv.id, "Quiero un termo")
    assert "¡Con mucho gusto!" in t1.respuesta

    servicio.cambiar_asesor(conv.id, "andres")
    t2 = servicio.responder(conv.id, "Quiero una gorra")
    assert "Quedo atento." in t2.respuesta
    assert "🙌" not in t2.respuesta  # Andrés does not use emojis
    assert "Para continuar necesito" in t2.respuesta  # formal "usted"


def test_consulta_en_google(servicio, buscador):
    conv, _ = servicio.iniciar("camila")
    t = servicio.responder(conv.id, "Busca en Google dónde queda el barrio La Riviera")
    assert t.herramientas[0]["nombre"] == "buscar_en_google"
    assert buscador.consultas == ["dónde queda el barrio La Riviera"]
    assert t.herramientas[0]["resultado"]["fuentes"]


def test_producto_inexistente_no_rompe(servicio):
    conv, _ = servicio.iniciar("andres")
    t = servicio.responder(conv.id, "Quiero un televisor")
    assert t.herramientas[0]["resultado"]["ok"] is False
    assert t.pedido["lineas"] == []


def test_el_prompt_incluye_la_personalidad_del_asesor(servicio):
    capturados = []

    class Espia(LLMFalso):
        def chat(self, mensajes, herramientas):
            capturados.append(mensajes[0]["content"])
            return super().chat(mensajes, herramientas)

    servicio.llm = Espia()
    conv, _ = servicio.iniciar("andres")
    servicio.responder(conv.id, "hola")
    assert "Trata al cliente de usted" in capturados[0]
    assert "No uses emojis" in capturados[0]
