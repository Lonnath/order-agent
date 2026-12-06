"""Ports: what the core needs from the outside world. Each provider is an adapter."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from .models import Asesor, Conversacion, Operador, Producto, Repartidor


# --- language model ----------------------------------------------------------
@dataclass
class LlamadaHerramienta:
    nombre: str
    argumentos: dict


@dataclass
class RespuestaLLM:
    contenido: str = ""
    llamadas: list[LlamadaHerramienta] = field(default_factory=list)


class ClienteLLM(Protocol):
    """Language model with tool-calling support."""

    nombre: str

    def chat(self, mensajes: list[dict], herramientas: list[dict]) -> RespuestaLLM: ...


# --- web search --------------------------------------------------------------
@dataclass
class Fuente:
    titulo: str
    url: str


@dataclass
class ResultadoBusqueda:
    resumen: str
    fuentes: list[Fuente] = field(default_factory=list)
    consultas: list[str] = field(default_factory=list)


class BuscadorWeb(Protocol):
    nombre: str

    def buscar(self, consulta: str) -> ResultadoBusqueda: ...


# --- payment gateway ---------------------------------------------------------
@dataclass
class LinkPago:
    referencia: str
    url: str
    monto: int


@dataclass
class Transaccion:
    """State of a transaction as reported by the gateway."""

    id: str
    referencia: str
    monto: int
    aprobada: bool
    estado: str  # raw status text from the gateway (APPROVED, DECLINED, ...)


class FirmaInvalida(Exception):
    """The webhook does not come from the gateway (wrong signature or checksum)."""


class PasarelaPago(Protocol):
    """Payment gateway (simulated today; Wompi and Bre-B later)."""

    nombre: str

    def crear_link(self, pedido_id: str, monto: int, descripcion: str) -> LinkPago: ...

    def verificar_evento(self, cuerpo: bytes, cabeceras: dict[str, str]) -> str:
        """Validates the webhook signature and returns the transaction id. Raises FirmaInvalida."""
        ...

    def consultar_transaccion(self, transaccion_id: str) -> Transaccion:
        """Second check: the gateway is asked about the transaction instead of trusting the webhook."""
        ...


# --- persistence -------------------------------------------------------------
class Catalogo(Protocol):
    def listar(self) -> list[Producto]: ...

    def buscar(self, texto: str) -> Producto | None: ...


class RepositorioAsesores(Protocol):
    def listar(self) -> list[Asesor]: ...

    def obtener(self, asesor_id: str) -> Asesor | None: ...


class RepositorioRepartidores(Protocol):
    def listar(self) -> list[Repartidor]: ...


class RepositorioOperadores(Protocol):
    """Team accounts for the panel."""

    def obtener(self, usuario: str) -> Operador | None: ...

    def guardar(self, operador: Operador) -> None:
        """Creates or replaces (by username)."""
        ...

    def listar(self) -> list[Operador]: ...


class RepositorioConversaciones(Protocol):
    def guardar(self, conversacion: Conversacion) -> None: ...

    def obtener(self, conversacion_id: str) -> Conversacion | None: ...

    def por_pedido(self, pedido_id: str) -> Conversacion | None: ...

    def listar(self) -> list[Conversacion]:
        """All of them, newest first."""
        ...


@dataclass
class EventoAuditoria:
    tipo: str                         # herramienta, pago, estado_pedido, escalamiento, mensaje_humano, aviso...
    detalle: dict
    conversacion_id: str | None = None
    pedido_id: str | None = None
    momento: datetime | None = None   # set by the repository if empty


class RegistroAuditoria(Protocol):
    """Append-only log of what the agent, the gateway and the team do."""

    def registrar(self, evento: EventoAuditoria) -> None: ...

    def listar(
        self, pedido_id: str | None = None, conversacion_id: str | None = None, limite: int = 200
    ) -> list[EventoAuditoria]: ...
