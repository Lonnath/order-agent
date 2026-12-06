"""Ollama adapter (/api/chat API with tool calling).

Integrated but NOT used in the automated tests: tests use LLMFalso.
Enable with LLM_PROVIDER=ollama.
"""
from __future__ import annotations

import json

import httpx

from app.domain.ports import LlamadaHerramienta, RespuestaLLM


class ErrorLLM(RuntimeError):
    pass


class LLMOllama:
    nombre = "ollama"

    def __init__(self, url: str, modelo: str, timeout: float = 120.0, cliente: httpx.Client | None = None):
        self.modelo = modelo
        self._http = cliente or httpx.Client(base_url=url.rstrip("/"), timeout=timeout)

    def chat(self, mensajes: list[dict], herramientas: list[dict]) -> RespuestaLLM:
        cuerpo = {
            "model": self.modelo,
            "messages": [self._a_ollama(m) for m in mensajes],
            "tools": herramientas,
            "stream": False,
            "options": {"temperature": 0.3},
        }
        try:
            r = self._http.post("/api/chat", json=cuerpo)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise ErrorLLM(f"No se pudo consultar Ollama: {e}") from e
        return self.parsear(r.json())

    @staticmethod
    def parsear(datos: dict) -> RespuestaLLM:
        mensaje = datos.get("message") or {}
        llamadas = []
        for tc in mensaje.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):  # some models return the arguments as JSON text
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            if fn.get("name"):
                llamadas.append(LlamadaHerramienta(fn["name"], args))
        return RespuestaLLM(contenido=mensaje.get("content") or "", llamadas=llamadas)

    @staticmethod
    def _a_ollama(m: dict) -> dict:
        salida = {"role": m["role"], "content": m.get("content", "")}
        if m.get("tool_calls"):
            salida["tool_calls"] = m["tool_calls"]
        if m["role"] == "tool" and m.get("tool_name"):
            salida["tool_name"] = m["tool_name"]
        return salida
