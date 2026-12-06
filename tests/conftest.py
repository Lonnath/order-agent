import os

# Before importing the app: even if the local .env points to Ollama, Google or PostgreSQL,
# tests always use the fake adapters and memory (.env does not override variables already set).
os.environ.update({"LLM_PROVIDER": "fake", "SEARCH_PROVIDER": "fake", "PERSISTENCIA": "memoria", "PASARELA": "simulada"})

import pytest  # noqa: E402

from app.adapters.llm.fake import LLMFalso  # noqa: E402
from app.adapters.memoria import AuditoriaEnMemoria, ConversacionesEnMemoria, OperadoresJSON  # noqa: E402
from app.adapters.pagos.simulada import PasarelaSimulada  # noqa: E402
from app.adapters.search.fake import BuscadorFalso  # noqa: E402
from app.config import Settings  # noqa: E402
from app.container import Persistencia, crear_servicios  # noqa: E402

# Tests NEVER use Ollama, Google or real gateways: always fake/simulated adapters.
SETTINGS_PRUEBA = Settings(llm_provider="fake", search_provider="fake", ciudad_base="Cúcuta", persistencia="memoria")
SECRETO_PRUEBA = "secreto-de-prueba"


@pytest.fixture
def buscador():
    return BuscadorFalso()


@pytest.fixture
def pasarela():
    return PasarelaSimulada(SECRETO_PRUEBA, "http://prueba")


def persistencia_en_memoria() -> Persistencia:
    # OperadoresJSON(ruta=None): tests never read or write app/data/operadores.local.json
    return Persistencia(ConversacionesEnMemoria(), AuditoriaEnMemoria(), OperadoresJSON(ruta=None))


@pytest.fixture
def servicios(buscador, pasarela):
    return crear_servicios(
        SETTINGS_PRUEBA, llm=LLMFalso(), buscador=buscador, pasarela=pasarela, persistencia=persistencia_en_memoria()
    )


@pytest.fixture
def servicio(servicios):
    return servicios.agente


def pedido_listo(servicio, asesor="valentina", ciudad="Cúcuta"):
    """Conversation with a complete, confirmed order (pending payment). Returns (conv_id, pedido)."""
    conv, _ = servicio.iniciar(asesor)
    servicio.responder(conv.id, "Quiero 2 camisetas")
    servicio.responder(conv.id, "Me llamo Ana Gómez, mi teléfono es 3220000000")
    servicio.responder(conv.id, f"Mi dirección es Calle 10 # 5-20, {ciudad}")
    t = servicio.responder(conv.id, "Confirmo el pedido")
    assert t.pedido["estado"] == "pendiente_pago", t.respuesta
    return conv.id, t.pedido
