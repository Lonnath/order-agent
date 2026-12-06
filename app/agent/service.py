"""Agent service: orchestrates LLM + tools + order. It is the core of the architecture."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from app.agent.prompts import prompt_sistema
from app.agent.tools import ESQUEMAS, EjecutorHerramientas
from app.concurrencia import Candados
from app.domain.models import Conversacion, EstadoConversacion
from app.domain.ports import (
    BuscadorWeb,
    Catalogo,
    ClienteLLM,
    EventoAuditoria,
    PasarelaPago,
    RegistroAuditoria,
    RepositorioAsesores,
    RepositorioConversaciones,
)

MAX_PASOS = 5          # max LLM -> tools rounds per customer message
MAX_HISTORIAL = 30     # messages sent to the model


class NoEncontrado(LookupError):
    pass


@dataclass
class Turno:
    respuesta: str                      # empty if a person is handling the conversation
    herramientas: list[dict] = field(default_factory=list)
    pedido: dict = field(default_factory=dict)
    asesor_id: str = ""
    conversacion_estado: str = EstadoConversacion.AGENTE.value
    ultimo_n: int = 0                   # index of the last stored message (to keep the UI in sync)


def mensajes_visibles(conv: Conversacion, desde: int = 0) -> list[dict]:
    """Messages the customer sees (no tool calls), with their index `n` in the history."""
    return [
        {
            "n": n,
            "role": m["role"],
            "content": m["content"],
            "autor": m.get("autor", "agente" if m["role"] == "assistant" else "cliente"),
        }
        for n, m in enumerate(conv.mensajes)
        if n >= desde and m["role"] in ("user", "assistant") and m.get("content")
    ]


class AgenteService:
    def __init__(
        self,
        llm: ClienteLLM,
        buscador: BuscadorWeb,
        pasarela: PasarelaPago,
        catalogo: Catalogo,
        asesores: RepositorioAsesores,
        conversaciones: RepositorioConversaciones,
        auditoria: RegistroAuditoria,
        candados: Candados,
        ciudad_base: str,
    ):
        self.llm = llm
        self.asesores = asesores
        self.conversaciones = conversaciones
        self.auditoria = auditoria
        self.candados = candados
        self.ciudad_base = ciudad_base
        self.ejecutor = EjecutorHerramientas(catalogo, buscador, pasarela, ciudad_base)

    # --- sessions -----------------------------------------------------
    def iniciar(self, asesor_id: str) -> tuple[Conversacion, str]:
        asesor = self._asesor(asesor_id)
        conv = Conversacion(asesor_id=asesor.id)
        saludo = asesor.saludo
        conv.mensajes.append({"role": "assistant", "content": saludo})
        self.conversaciones.guardar(conv)
        return conv, saludo

    def cambiar_asesor(self, conversacion_id: str, asesor_id: str) -> Conversacion:
        """The change applies from the next turn: the system prompt is built on every message."""
        with self.candados.de(conversacion_id):
            conv = self.obtener(conversacion_id)
            conv.asesor_id = self._asesor(asesor_id).id
            self.conversaciones.guardar(conv)
            return conv

    def obtener(self, conversacion_id: str) -> Conversacion:
        conv = self.conversaciones.obtener(conversacion_id)
        if not conv:
            raise NoEncontrado("Conversación no encontrada")
        return conv

    # --- turn -----------------------------------------------------------
    def responder(self, conversacion_id: str, texto: str) -> Turno:
        with self.candados.de(conversacion_id):
            conv = self.obtener(conversacion_id)
            asesor = self._asesor(conv.asesor_id)
            conv.registrar_mensaje_cliente(texto.strip())

            if conv.estado != EstadoConversacion.AGENTE:
                # A person is (or will be) handling it: the agent does not reply.
                self.conversaciones.guardar(conv)
                return self._turno(conv, "", [])

            usadas: list[dict] = []
            respuesta = ""
            for _ in range(MAX_PASOS):
                sistema = {"role": "system", "content": prompt_sistema(asesor, conv.pedido, self.ciudad_base)}
                salida = self.llm.chat([sistema, *conv.mensajes[-MAX_HISTORIAL:]], ESQUEMAS)

                if not salida.llamadas:
                    respuesta = salida.contenido.strip()
                    break

                conv.mensajes.append(
                    {
                        "role": "assistant",
                        "content": salida.contenido or "",
                        "tool_calls": [
                            {"function": {"name": l.nombre, "arguments": l.argumentos}} for l in salida.llamadas
                        ],
                    }
                )
                for llamada in salida.llamadas:
                    resultado = self.ejecutor.ejecutar(conv, llamada.nombre, llamada.argumentos)
                    usadas.append({"nombre": llamada.nombre, "argumentos": llamada.argumentos, "resultado": resultado})
                    self._auditar(conv, "herramienta", {
                        "nombre": llamada.nombre,
                        "argumentos": llamada.argumentos,
                        "ok": resultado.get("ok"),
                        "mensaje": resultado.get("mensaje"),
                    })
                    if llamada.nombre == "escalar_a_humano" and resultado.get("ok"):
                        self._auditar(conv, "escalamiento", {"motivo": conv.motivo_escalamiento})
                    conv.mensajes.append(
                        {"role": "tool", "tool_name": llamada.nombre, "content": json.dumps(resultado, ensure_ascii=False)}
                    )
            else:
                respuesta = "Disculpa, me enredé con tu solicitud. ¿Me la repites con otras palabras?"

            if not respuesta:
                respuesta = "¿Me confirmas qué necesitas?"
            conv.mensajes.append({"role": "assistant", "content": respuesta})
            self.conversaciones.guardar(conv)
            return self._turno(conv, respuesta, usadas)

    # --- helpers ------------------------------------------------------
    def _turno(self, conv: Conversacion, respuesta: str, usadas: list[dict]) -> Turno:
        return Turno(
            respuesta=respuesta,
            herramientas=usadas,
            pedido=conv.pedido.a_dict(),
            asesor_id=conv.asesor_id,
            conversacion_estado=conv.estado.value,
            ultimo_n=len(conv.mensajes) - 1,
        )

    def _auditar(self, conv: Conversacion, tipo: str, detalle: dict) -> None:
        self.auditoria.registrar(EventoAuditoria(tipo, detalle, conversacion_id=conv.id, pedido_id=conv.pedido.id))

    def _asesor(self, asesor_id: str):
        asesor = self.asesores.obtener(asesor_id)
        if not asesor:
            raise NoEncontrado(f"Asesor '{asesor_id}' no existe")
        return asesor
