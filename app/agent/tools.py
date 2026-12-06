"""Tools the LLM can call. Schemas in tool-calling format (Ollama / OpenAI)."""
from __future__ import annotations

from collections.abc import Callable

from app.domain.models import (
    Conversacion,
    Entrega,
    ErrorPedido,
    EstadoPago,
    EstadoPedido,
    Pago,
    TipoEntrega,
    normalizar,
)
from app.domain.ports import BuscadorWeb, Catalogo, PasarelaPago


def _esquema(nombre: str, descripcion: str, propiedades: dict, requeridas: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": nombre,
            "description": descripcion,
            "parameters": {"type": "object", "properties": propiedades, "required": requeridas},
        },
    }


ESQUEMAS: list[dict] = [
    _esquema("ver_catalogo", "Lista los productos disponibles con precio y stock.", {}, []),
    _esquema(
        "agregar_producto",
        "Agrega un producto al pedido.",
        {
            "producto": {"type": "string", "description": "Nombre o id del producto"},
            "cantidad": {"type": "integer", "description": "Unidades, mínimo 1"},
        },
        ["producto"],
    ),
    _esquema(
        "quitar_producto",
        "Quita un producto del pedido (todo, o la cantidad indicada).",
        {"producto": {"type": "string"}, "cantidad": {"type": "integer"}},
        ["producto"],
    ),
    _esquema(
        "definir_cliente",
        "Guarda nombre y/o teléfono del cliente.",
        {"nombre": {"type": "string"}, "telefono": {"type": "string"}},
        [],
    ),
    _esquema(
        "definir_entrega",
        "Guarda la dirección y ciudad de entrega. El tipo (local o transportadora) se calcula solo.",
        {
            "direccion": {"type": "string"},
            "ciudad": {"type": "string"},
            "franja": {"type": "string", "description": "Franja horaria preferida, opcional"},
        },
        ["direccion", "ciudad"],
    ),
    _esquema(
        "buscar_en_google",
        "Consulta información pública en Google (barrios, municipios, datos generales). No usar para precios de la tienda.",
        {"consulta": {"type": "string"}},
        ["consulta"],
    ),
    _esquema("resumen_pedido", "Devuelve el estado actual del pedido y lo que falta.", {}, []),
    _esquema(
        "confirmar_pedido",
        "Cierra el pedido cuando el cliente confirma y genera el link de pago. Falla si faltan datos.",
        {},
        [],
    ),
    _esquema(
        "link_de_pago",
        "Devuelve el link de pago vigente, o genera uno nuevo si el anterior fue rechazado.",
        {},
        [],
    ),
    _esquema(
        "estado_pedido",
        "Informa el estado del pedido: pago (según la pasarela), agendamiento, despacho y guía.",
        {},
        [],
    ),
    _esquema(
        "cancelar_pedido",
        "Cancela un pedido que aún no está pagado. Si ya se pagó, hay que escalar a una persona.",
        {"motivo": {"type": "string"}},
        [],
    ),
    _esquema(
        "escalar_a_humano",
        "Pasa la conversación a una persona del equipo (reclamos, reembolsos, casos raros o si el cliente lo pide).",
        {"motivo": {"type": "string", "description": "Resumen corto del caso"}},
        ["motivo"],
    ),
]

NOMBRES_ESTADO = {
    EstadoPedido.BORRADOR: "en construcción",
    EstadoPedido.PENDIENTE_PAGO: "pendiente de pago",
    EstadoPedido.PAGADO: "pagado, pendiente de agendar la entrega",
    EstadoPedido.AGENDADO: "agendado",
    EstadoPedido.EN_CAMINO: "en camino",
    EstadoPedido.ENTREGADO: "entregado",
    EstadoPedido.CANCELADO: "cancelado",
}


def pesos(valor: int) -> str:
    return "$" + f"{valor:,}".replace(",", ".")


class EjecutorHerramientas:
    """Runs a tool against the conversation (and its order) and returns a serializable result."""

    def __init__(self, catalogo: Catalogo, buscador: BuscadorWeb, pasarela: PasarelaPago, ciudad_base: str):
        self.catalogo = catalogo
        self.buscador = buscador
        self.pasarela = pasarela
        self.ciudad_base = ciudad_base
        self._tabla: dict[str, Callable[..., dict]] = {
            "ver_catalogo": self._ver_catalogo,
            "agregar_producto": self._agregar,
            "quitar_producto": self._quitar,
            "definir_cliente": self._cliente,
            "definir_entrega": self._entrega,
            "buscar_en_google": self._buscar,
            "resumen_pedido": self._resumen,
            "confirmar_pedido": self._confirmar,
            "link_de_pago": self._link_pago,
            "estado_pedido": self._estado,
            "cancelar_pedido": self._cancelar,
            "escalar_a_humano": self._escalar,
        }

    def ejecutar(self, conv: Conversacion, nombre: str, argumentos: dict) -> dict:
        funcion = self._tabla.get(nombre)
        if not funcion:
            return {"ok": False, "mensaje": f"Herramienta desconocida: {nombre}"}
        try:
            return funcion(conv, **(argumentos or {}))
        except ErrorPedido as e:
            return {"ok": False, "mensaje": str(e)}
        except (TypeError, ValueError) as e:  # arguments malformed by the model
            return {"ok": False, "mensaje": f"Argumentos inválidos para {nombre}: {e}"}

    # --- catalog and order building --------------------------------------
    def _ver_catalogo(self, conv: Conversacion) -> dict:
        productos = [
            {"id": p.id, "nombre": p.nombre, "precio": p.precio, "stock": p.stock} for p in self.catalogo.listar()
        ]
        lista = "; ".join(f"{p['nombre']} {pesos(p['precio'])}" for p in productos)
        return {"ok": True, "mensaje": f"Tenemos: {lista}.", "productos": productos}

    def _producto(self, texto: str):
        producto = self.catalogo.buscar(texto)
        if not producto:
            raise ErrorPedido(f"No encontré '{texto}' en el catálogo.")
        return producto

    def _agregar(self, conv: Conversacion, producto: str, cantidad: int = 1) -> dict:
        p = self._producto(producto)
        nuevo = conv.nuevo_pedido_si_cerrado()  # the customer buys again through the same chat
        pedido = conv.pedido
        linea = pedido.agregar(p, int(cantidad))
        mensaje = (f"Agregué {cantidad} × {p.nombre} ({pesos(p.precio)} c/u). "
                   f"Llevas {linea.cantidad}. Total: {pesos(pedido.total)}.")
        if nuevo:
            mensaje = f"Abrí un pedido nuevo (#{pedido.id}). " + mensaje
        return {"ok": True, "mensaje": mensaje}

    def _quitar(self, conv: Conversacion, producto: str, cantidad: int | None = None) -> dict:
        p = self._producto(producto)
        conv.pedido.quitar(p.id, int(cantidad) if cantidad else None)
        return {"ok": True, "mensaje": f"Quité {p.nombre}. Total: {pesos(conv.pedido.total)}."}

    def _cliente(self, conv: Conversacion, nombre: str | None = None, telefono: str | None = None) -> dict:
        conv.nuevo_pedido_si_cerrado()
        pedido = conv.pedido
        pedido.definir_cliente(nombre, telefono)
        datos = ", ".join(x for x in [pedido.cliente.nombre, pedido.cliente.telefono] if x)
        return {"ok": True, "mensaje": f"Datos del cliente guardados: {datos}."}

    def _entrega(self, conv: Conversacion, direccion: str, ciudad: str, franja: str | None = None) -> dict:
        conv.nuevo_pedido_si_cerrado()
        if not (ciudad or "").strip():
            raise ErrorPedido("¿En qué ciudad es la entrega?")
        tipo = TipoEntrega.LOCAL if normalizar(ciudad) == normalizar(self.ciudad_base) else TipoEntrega.NACIONAL
        conv.pedido.definir_entrega(
            Entrega(tipo=tipo, direccion=direccion.strip(), ciudad=ciudad.strip().title(), franja=franja)
        )
        via = "con nuestro repartidor" if tipo == TipoEntrega.LOCAL else "por transportadora"
        return {"ok": True, "mensaje": f"Entrega en {direccion.strip()}, {ciudad.strip().title()}, {via}."}

    def _buscar(self, conv: Conversacion, consulta: str) -> dict:
        try:
            r = self.buscador.buscar(consulta)
        except Exception as e:  # search is auxiliary: if it fails, the order carries on
            return {"ok": False, "mensaje": f"No pude consultar Google en este momento ({e.__class__.__name__})."}
        return {
            "ok": True,
            "mensaje": r.resumen,
            "fuentes": [{"titulo": f.titulo, "url": f.url} for f in r.fuentes],
            "consultas": r.consultas,
        }

    def _resumen(self, conv: Conversacion) -> dict:
        pedido = conv.pedido
        faltan = pedido.faltantes()
        texto = f"Total {pesos(pedido.total)}."
        texto += " Falta: " + ", ".join(faltan) + "." if faltan else " El pedido está completo."
        return {"ok": True, "mensaje": texto}

    # --- payment ---------------------------------------------------------
    def _confirmar(self, conv: Conversacion) -> dict:
        pedido = conv.pedido
        pedido.confirmar()
        texto = f"Pedido {pedido.id} confirmado por {pesos(pedido.total)}."
        try:
            pago = self._generar_link(conv)
        except Exception as e:  # the gateway failed: the order stays confirmed and the link is requested later
            falla = f"No pude generar el link de pago ahora ({e.__class__.__name__}); pídemelo en un momento."
            return {"ok": True, "mensaje": f"{texto} {falla}"}
        return {"ok": True, "mensaje": f"{texto} Puedes pagar aquí: {pago.url}", "link_pago": pago.url}

    def _link_pago(self, conv: Conversacion) -> dict:
        pedido = conv.pedido
        if pedido.estado == EstadoPedido.BORRADOR:
            raise ErrorPedido("Primero hay que confirmar el pedido.")
        if pedido.estado != EstadoPedido.PENDIENTE_PAGO:
            raise ErrorPedido(f"El pedido está {NOMBRES_ESTADO[pedido.estado]}; no necesita link de pago.")
        if pedido.pago and pedido.pago.estado == EstadoPago.PENDIENTE:
            pago = pedido.pago
        else:
            pago = self._generar_link(conv)
        return {"ok": True, "mensaje": f"Link de pago por {pesos(pago.monto)}: {pago.url}", "link_pago": pago.url}

    def _generar_link(self, conv: Conversacion) -> Pago:
        pedido = conv.pedido
        link = self.pasarela.crear_link(pedido.id, pedido.total, f"Pedido {pedido.id}")
        pago = Pago(referencia=link.referencia, monto=link.monto, url=link.url)
        pedido.asignar_pago(pago)
        return pago

    # --- tracking --------------------------------------------------------
    def _estado(self, conv: Conversacion) -> dict:
        p = conv.pedido
        partes = [f"Pedido {p.id}: {NOMBRES_ESTADO[p.estado]}."]
        if p.estado == EstadoPedido.PENDIENTE_PAGO:
            if p.pago and p.pago.estado == EstadoPago.RECHAZADO:
                partes.append("El último intento de pago fue rechazado; puedo generar un link nuevo.")
            else:
                # Rule 1: what the customer says or a screenshot does not count; only the gateway does.
                partes.append("La pasarela todavía no nos confirma el pago. Apenas llegue la confirmación te aviso.")
        if p.despacho and p.estado in (EstadoPedido.AGENDADO, EstadoPedido.EN_CAMINO):
            d = p.despacho
            partes.append(f"Entrega programada el {d.fecha} ({d.franja}) con {d.responsable}.")
            if d.guia:
                partes.append(f"Número de guía: {d.guia}.")
        return {"ok": True, "mensaje": " ".join(partes), "estado": p.estado.value}

    def _cancelar(self, conv: Conversacion, motivo: str = "") -> dict:
        p = conv.pedido
        if p.pagado:
            raise ErrorPedido("Como el pedido ya está pagado, la cancelación y el reembolso los revisa una persona del equipo.")
        p.cancelar(motivo.strip() or "Cancelado por el cliente")
        return {"ok": True, "mensaje": f"Pedido {p.id} cancelado."}

    def _escalar(self, conv: Conversacion, motivo: str) -> dict:
        conv.escalar(motivo)
        return {
            "ok": True,
            "mensaje": "Le paso tu caso a una persona del equipo; te responderá por este mismo chat.",
            "escalada": True,
        }
