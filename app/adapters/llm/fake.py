"""Fake, deterministic LLM for tests and development without a model.

It is not smart: it recognizes intents with regular expressions and produces the
same tool calls a real LLM would. It lets the whole flow be exercised
(tools, order, advisor persona) without Ollama or network access.
"""
from __future__ import annotations

import json
import re

from app.domain.models import normalizar
from app.domain.ports import LlamadaHerramienta, RespuestaLLM

NUMEROS = {"un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
           "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10}

R_ESCALAR = re.compile(
    r"\b(reclamo|queja|reembolso|devolucion|devolver|garantia|hablar con (una )?persona|asesor humano|un humano)\b"
)
R_CANCELAR = re.compile(r"\b(cancela|cancelar|cancelen|anula|anular)\b.*\bpedido\b|\bya no (lo|la|los|las) quiero\b")
R_ESTADO = re.compile(
    r"\b(ya pague|ya transferi|ya consigne|comprobante|pantallazo|donde (esta|va) mi pedido|"
    r"estado de mi pedido|cuando llega|numero de guia|mi guia)\b"
)
R_LINK = re.compile(r"\b(link|enlace)\b.*\bpago\b|\bcomo (pago|puedo pagar)\b|\b(otro|nuevo) link\b")
R_CONFIRMAR = re.compile(r"\b(confirmo|confirmar|confirma|asi esta bien|listo asi)\b")
R_BUSCAR = re.compile(r"\b(busca(?:r)?(?: en google)?|google|consulta(?:r)?)\b[:,]?\s*", re.I)
R_CATALOGO = re.compile(r"(catalogo|que (tienen|venden|hay)|productos|precios)")
R_QUITAR = re.compile(r"\b(quita|quitar|elimina|eliminar|saca|sacar)\b\s*", re.I)
R_AGREGAR = re.compile(r"\b(quiero|agrega|agregar|añade|anade|dame|necesito|llevo|me das|me regalas)\b\s*", re.I)
R_NOMBRE = re.compile(r"(?:me llamo|mi nombre es)\s+([a-záéíóúñ]+(?:\s+[a-záéíóúñ]+)?)", re.I)
R_TELEFONO = re.compile(r"(\+?\d[\d\s-]{6,}\d)")
R_DIRECCION = re.compile(r"(?:mi direcci[oó]n es|direcci[oó]n:?|env[ií]alo a|entr[eé]galo en|entrega en)\s*(.+)", re.I)


class LLMFalso:
    nombre = "fake"

    def chat(self, mensajes: list[dict], herramientas: list[dict]) -> RespuestaLLM:
        sistema = mensajes[0]["content"] if mensajes and mensajes[0]["role"] == "system" else ""
        estilo = _Estilo(sistema)
        ultimo = mensajes[-1]

        if ultimo["role"] == "tool":
            return RespuestaLLM(contenido=estilo.redactar(_resultados_recientes(mensajes), _estado(sistema)))

        llamadas = self._intenciones(ultimo.get("content", ""))
        if llamadas:
            return RespuestaLLM(llamadas=llamadas)
        return RespuestaLLM(contenido=estilo.redactar([], _estado(sistema), sin_accion=True))

    # ------------------------------------------------------------------
    def _intenciones(self, texto: str) -> list[LlamadaHerramienta]:
        norm = normalizar(texto)
        # Order matters: "quiero hacer un reclamo" is an escalation, not adding a product.
        if R_ESCALAR.search(norm):
            return [LlamadaHerramienta("escalar_a_humano", {"motivo": texto.strip()})]
        if R_CANCELAR.search(norm):
            return [LlamadaHerramienta("cancelar_pedido", {"motivo": texto.strip()})]
        if R_ESTADO.search(norm):
            return [LlamadaHerramienta("estado_pedido", {})]
        if R_LINK.search(norm):
            return [LlamadaHerramienta("link_de_pago", {})]
        if R_CONFIRMAR.search(norm):
            return [LlamadaHerramienta("confirmar_pedido", {})]
        m = R_BUSCAR.search(texto)
        if m:
            return [LlamadaHerramienta("buscar_en_google", {"consulta": texto[m.end():].strip() or texto})]
        if R_CATALOGO.search(norm):
            return [LlamadaHerramienta("ver_catalogo", {})]

        llamadas: list[LlamadaHerramienta] = []
        cliente = {}
        if (m := R_NOMBRE.search(texto)):
            cliente["nombre"] = m.group(1)
        if (m := R_TELEFONO.search(texto)):
            cliente["telefono"] = m.group(1)
        m_dir = R_DIRECCION.search(texto)
        if m_dir and "telefono" in cliente and cliente["telefono"] in m_dir.group(1):
            cliente.pop("telefono")  # the numbers belonged to the address
        if cliente:
            llamadas.append(LlamadaHerramienta("definir_cliente", cliente))
        if m_dir:
            partes = [p.strip() for p in m_dir.group(1).rstrip(".").split(",") if p.strip()]
            ciudad = partes[-1] if len(partes) > 1 else ""
            direccion = ", ".join(partes[:-1]) if len(partes) > 1 else partes[0] if partes else ""
            llamadas.append(LlamadaHerramienta("definir_entrega", {"direccion": direccion, "ciudad": ciudad}))
        if (m := R_QUITAR.search(texto)):
            cantidad, producto = _cantidad_y_producto(texto[m.end():])
            args = {"producto": producto}
            if cantidad:
                args["cantidad"] = cantidad
            llamadas.append(LlamadaHerramienta("quitar_producto", args))
        elif (m := R_AGREGAR.search(texto)) and not m_dir:
            for fragmento in re.split(r"\s+y\s+|,", texto[m.end():]):
                cantidad, producto = _cantidad_y_producto(fragmento)
                if producto:
                    llamadas.append(LlamadaHerramienta("agregar_producto", {"producto": producto, "cantidad": cantidad or 1}))
        return llamadas


def _cantidad_y_producto(fragmento: str) -> tuple[int | None, str]:
    palabras = fragmento.strip().rstrip(".!?").split()
    cantidad = None
    if palabras:
        primera = normalizar(palabras[0])
        if primera.isdigit():
            cantidad, palabras = int(primera), palabras[1:]
        elif primera in NUMEROS:
            cantidad, palabras = NUMEROS[primera], palabras[1:]
    return cantidad, " ".join(palabras).strip()


def _resultados_recientes(mensajes: list[dict]) -> list[dict]:
    resultados = []
    for m in reversed(mensajes):
        if m["role"] != "tool":
            break
        resultados.insert(0, json.loads(m["content"]))
    return resultados


def _estado(sistema: str) -> dict:
    m = re.search(r"ESTADO ACTUAL DEL PEDIDO \(JSON\):\s*(\{.*\})", sistema, re.S)
    return json.loads(m.group(1)) if m else {}


class _Estilo:
    """Reads the advisor persona from the system prompt to write in their voice."""

    def __init__(self, sistema: str):
        m = re.search(r'muletilla de vez en cuando: "(.+?)"', sistema)
        self.muletilla = m.group(1) if m else ""
        self.formal = "usted" in sistema.split("TU TRABAJO")[0].lower()
        self.emojis = "No uses emojis" not in sistema

    def redactar(self, resultados: list[dict], estado: dict, sin_accion: bool = False) -> str:
        partes = [r.get("mensaje", "") for r in resultados]
        if sin_accion:
            partes.append(
                "¿Qué producto le interesa? Si desea, le comparto el catálogo." if self.formal
                else "¿Qué producto te interesa? Si quieres, te paso el catálogo."
            )
        faltan = estado.get("faltantes") or []
        if any(r.get("escalada") for r in resultados):
            pass  # the case goes to a person: stop asking for details
        elif resultados and faltan and estado.get("estado") == "borrador":
            pedir = "Para continuar necesito" if self.formal else "Para seguir me falta"
            partes.append(f"{pedir}: {', '.join(faltan)}.")
        elif resultados and not faltan and estado.get("estado") == "borrador":
            partes.append("¿Desea que confirme el pedido?" if self.formal else "¿Confirmo tu pedido?")
        texto = " ".join(p for p in partes if p)
        cierre = self.muletilla + (" 🙌" if self.emojis else "")
        return f"{texto} {cierre}".strip()
