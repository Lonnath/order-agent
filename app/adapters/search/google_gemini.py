"""Queries Google through the Gemini API with the `google_search` tool (grounding).

This route is used because Google's Custom Search JSON API is closed to new
customers and shuts down on January 1, 2027.
Enabled with SEARCH_PROVIDER=google and GEMINI_API_KEY.
"""
from __future__ import annotations

import httpx

from app.domain.ports import Fuente, ResultadoBusqueda

URL_BASE = "https://generativelanguage.googleapis.com/v1beta"


class ErrorBusqueda(RuntimeError):
    pass


class BuscadorGoogleGemini:
    nombre = "google"

    def __init__(self, api_key: str, modelo: str, timeout: float = 30.0, cliente: httpx.Client | None = None):
        if not api_key:
            raise ErrorBusqueda("Falta GEMINI_API_KEY para usar la búsqueda en Google.")
        self.modelo = modelo
        self._http = cliente or httpx.Client(base_url=URL_BASE, timeout=timeout, headers={"x-goog-api-key": api_key})

    def buscar(self, consulta: str) -> ResultadoBusqueda:
        cuerpo = {
            "contents": [{"parts": [{"text": (
                "Responde en español de Colombia, en máximo 3 frases, usando Google Search: " + consulta
            )}]}],
            "tools": [{"google_search": {}}],
        }
        try:
            r = self._http.post(f"/models/{self.modelo}:generateContent", json=cuerpo)
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise ErrorBusqueda(f"No se pudo consultar Google: {e}") from e
        return self.parsear(r.json())

    @staticmethod
    def parsear(datos: dict) -> ResultadoBusqueda:
        candidato = (datos.get("candidates") or [{}])[0]
        partes = (candidato.get("content") or {}).get("parts") or []
        texto = "".join(p.get("text", "") for p in partes).strip()
        meta = candidato.get("groundingMetadata") or {}
        fuentes = [
            Fuente(titulo=c["web"].get("title", ""), url=c["web"].get("uri", ""))
            for c in meta.get("groundingChunks") or []
            if c.get("web")
        ]
        return ResultadoBusqueda(
            resumen=texto or "No encontré información sobre eso.",
            fuentes=fuentes,
            consultas=meta.get("webSearchQueries") or [],
        )
