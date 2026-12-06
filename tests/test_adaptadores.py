"""Tests for the real adapters WITHOUT network: a simulated httpx transport is used."""
import json

import pytest

httpx = pytest.importorskip("httpx")

from app.adapters.llm.ollama import LLMOllama  # noqa: E402
from app.adapters.search.google_gemini import BuscadorGoogleGemini  # noqa: E402


def test_ollama_traduce_tool_calls():
    def responder(request):
        cuerpo = json.loads(request.content)
        assert cuerpo["tools"] and cuerpo["stream"] is False
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": "agregar_producto", "arguments": {"producto": "gorra", "cantidad": 2}}}
        ]}})

    cliente = httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(responder))
    r = LLMOllama("http://ollama", "llama3.1", cliente=cliente).chat([{"role": "user", "content": "x"}], [{"type": "function"}])
    assert r.llamadas[0].nombre == "agregar_producto"
    assert r.llamadas[0].argumentos == {"producto": "gorra", "cantidad": 2}


def test_ollama_argumentos_como_texto():
    r = LLMOllama.parsear({"message": {"tool_calls": [{"function": {"name": "ver_catalogo", "arguments": "{}"}}]}})
    assert r.llamadas[0].argumentos == {}


def test_gemini_extrae_resumen_y_fuentes():
    datos = {"candidates": [{
        "content": {"parts": [{"text": "El barrio queda al oriente."}]},
        "groundingMetadata": {
            "webSearchQueries": ["barrio la riviera cucuta"],
            "groundingChunks": [{"web": {"uri": "https://ejemplo.co", "title": "ejemplo.co"}}],
        },
    }]}
    r = BuscadorGoogleGemini.parsear(datos)
    assert r.resumen == "El barrio queda al oriente."
    assert r.fuentes[0].url == "https://ejemplo.co"
    assert r.consultas == ["barrio la riviera cucuta"]
