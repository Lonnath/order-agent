"""Composition root: picks the adapters based on configuration and builds the services."""
from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import timedelta

from app.adapters.memoria import (
    AsesoresJSON,
    AuditoriaEnMemoria,
    CatalogoJSON,
    ConversacionesEnMemoria,
    OperadoresJSON,
    RepartidoresJSON,
)
from app.agent.service import AgenteService
from app.concurrencia import Candados
from app.config import Settings
from app.domain.ports import RegistroAuditoria, RepositorioConversaciones, RepositorioOperadores
from app.operacion.acceso import ServicioAcceso
from app.operacion.avisos import Notificador
from app.operacion.pagos import ServicioPagos
from app.operacion.panel import ServicioPanel


def crear_llm(s: Settings):
    if s.llm_provider == "ollama":
        from app.adapters.llm.ollama import LLMOllama  # lazy import: httpx only if used

        return LLMOllama(s.ollama_url, s.ollama_model)
    if s.llm_provider == "fake":
        from app.adapters.llm.fake import LLMFalso

        return LLMFalso()
    raise ValueError(f"LLM_PROVIDER no soportado: {s.llm_provider}")


def crear_buscador(s: Settings):
    if s.search_provider == "google":
        from app.adapters.search.google_gemini import BuscadorGoogleGemini

        return BuscadorGoogleGemini(s.gemini_api_key, s.gemini_model)
    if s.search_provider == "fake":
        from app.adapters.search.fake import BuscadorFalso

        return BuscadorFalso()
    raise ValueError(f"SEARCH_PROVIDER no soportado: {s.search_provider}")


def crear_pasarela(s: Settings):
    if s.pasarela == "simulada":
        from app.adapters.pagos.simulada import PasarelaSimulada

        return PasarelaSimulada(s.pagos_secreto or secrets.token_hex(32), s.url_publica)
    raise ValueError(f"PASARELA no soportada: {s.pasarela}")


@dataclass
class Persistencia:
    conversaciones: RepositorioConversaciones
    auditoria: RegistroAuditoria
    operadores: RepositorioOperadores


def crear_persistencia(s: Settings) -> Persistencia:
    if s.persistencia == "postgres":
        if not s.database_url:
            raise ValueError("PERSISTENCIA=postgres necesita DATABASE_URL")
        from app.adapters.postgres import (
            AuditoriaPostgres,
            ConversacionesPostgres,
            OperadoresPostgres,
            aplicar_esquema,
            crear_pool,
        )

        pool = crear_pool(s.database_url)
        aplicar_esquema(pool)  # idempotente (CREATE ... IF NOT EXISTS)
        return Persistencia(ConversacionesPostgres(pool), AuditoriaPostgres(pool), OperadoresPostgres(pool))
    if s.persistencia == "memoria":
        # team accounts are stored in a local file so they are not recreated on every startup
        return Persistencia(ConversacionesEnMemoria(), AuditoriaEnMemoria(), OperadoresJSON())
    raise ValueError(f"PERSISTENCIA no soportada: {s.persistencia}")


@dataclass
class Servicios:
    agente: AgenteService
    pagos: ServicioPagos
    panel: ServicioPanel
    acceso: ServicioAcceso


def crear_servicios(s: Settings, llm=None, buscador=None, pasarela=None, persistencia: Persistencia | None = None) -> Servicios:
    persistencia = persistencia or crear_persistencia(s)
    conversaciones, auditoria = persistencia.conversaciones, persistencia.auditoria
    pasarela = pasarela or crear_pasarela(s)
    candados = Candados()
    notificador = Notificador(auditoria)
    agente = AgenteService(
        llm=llm or crear_llm(s),
        buscador=buscador or crear_buscador(s),
        pasarela=pasarela,
        catalogo=CatalogoJSON(),
        asesores=AsesoresJSON(),
        conversaciones=conversaciones,
        auditoria=auditoria,
        candados=candados,
        ciudad_base=s.ciudad_base,
    )
    return Servicios(
        agente=agente,
        pagos=ServicioPagos(pasarela, conversaciones, auditoria, notificador, candados),
        panel=ServicioPanel(conversaciones, RepartidoresJSON(), auditoria, notificador, candados),
        acceso=ServicioAcceso(
            persistencia.operadores, auditoria,
            secreto=s.panel_secreto or secrets.token_hex(32),  # random = sessions are closed on restart
            duracion=timedelta(hours=s.panel_sesion_horas),
        ),
    )


def crear_servicio(s: Settings, llm=None, buscador=None) -> AgenteService:
    """Shortcut for tests that only need the agent."""
    return crear_servicios(s, llm=llm, buscador=buscador).agente
