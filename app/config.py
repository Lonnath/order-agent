"""Configuration from environment variables (optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _cargar_env(ruta: Path) -> None:
    """Minimal .env reader to avoid depending on extra libraries."""
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            clave, valor = linea.split("=", 1)
            os.environ.setdefault(clave.strip(), valor.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "fake"           # fake | ollama
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    search_provider: str = "fake"        # fake | google
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    ciudad_base: str = "Cúcuta"
    persistencia: str = "memoria"        # memoria | postgres
    database_url: str = ""               # postgresql://user:password@localhost:5432/agente_pedidos
    pasarela: str = "simulada"           # simulated (Wompi will come as another adapter)
    pagos_secreto: str = ""              # webhook signing; empty = a random one per startup
    url_publica: str = "http://127.0.0.1:8000"  # base URL of the simulated payment links
    panel_secreto: str = ""              # panel session signing; empty = a random one per startup
    panel_sesion_horas: int = 12

    @classmethod
    def desde_entorno(cls) -> Settings:
        _cargar_env(Path(__file__).resolve().parent.parent / ".env")
        e = os.environ.get
        return cls(
            llm_provider=e("LLM_PROVIDER", cls.llm_provider).lower(),
            ollama_url=e("OLLAMA_URL", cls.ollama_url),
            ollama_model=e("OLLAMA_MODEL", cls.ollama_model),
            search_provider=e("SEARCH_PROVIDER", cls.search_provider).lower(),
            gemini_api_key=e("GEMINI_API_KEY", cls.gemini_api_key),
            gemini_model=e("GEMINI_MODEL", cls.gemini_model),
            ciudad_base=e("CIUDAD_BASE", cls.ciudad_base),
            persistencia=e("PERSISTENCIA", cls.persistencia).lower(),
            database_url=e("DATABASE_URL", cls.database_url),
            pasarela=e("PASARELA", cls.pasarela).lower(),
            pagos_secreto=e("PAGOS_SECRETO", cls.pagos_secreto),
            url_publica=e("URL_PUBLICA", cls.url_publica),
            panel_secreto=e("PANEL_SECRETO", cls.panel_secreto),
            panel_sesion_horas=int(e("PANEL_SESION_HORAS", str(cls.panel_sesion_horas))),
        )
