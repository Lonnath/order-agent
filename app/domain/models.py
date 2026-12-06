"""Order domain model. Does not depend on FastAPI or external providers."""
from __future__ import annotations

import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum

VENTANA_MENSAJERIA = timedelta(hours=24)  # Messenger: normal replies only within 24 h of the customer's last message


def ahora() -> datetime:
    """Current time in UTC. Tests replace it with monkeypatch."""
    return datetime.now(timezone.utc)


def normalizar(texto: str) -> str:
    """Lowercase and without accents, to compare names typed by customers."""
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sin_tildes.lower().split())


class EstadoPedido(str, Enum):
    BORRADOR = "borrador"
    PENDIENTE_PAGO = "pendiente_pago"
    PAGADO = "pagado"
    AGENDADO = "agendado"
    EN_CAMINO = "en_camino"
    ENTREGADO = "entregado"
    CANCELADO = "cancelado"


# Allowed transitions. Any other raises ErrorPedido.
TRANSICIONES: dict[EstadoPedido, set[EstadoPedido]] = {
    EstadoPedido.BORRADOR: {EstadoPedido.PENDIENTE_PAGO, EstadoPedido.CANCELADO},
    EstadoPedido.PENDIENTE_PAGO: {EstadoPedido.PAGADO, EstadoPedido.CANCELADO},
    EstadoPedido.PAGADO: {EstadoPedido.AGENDADO, EstadoPedido.CANCELADO},
    EstadoPedido.AGENDADO: {EstadoPedido.AGENDADO, EstadoPedido.EN_CAMINO, EstadoPedido.CANCELADO},
    EstadoPedido.EN_CAMINO: {EstadoPedido.ENTREGADO},
    EstadoPedido.ENTREGADO: set(),
    EstadoPedido.CANCELADO: set(),
}

# States where the customer already paid: cancelling implies a refund → a person decides.
ESTADOS_PAGADOS = {EstadoPedido.PAGADO, EstadoPedido.AGENDADO, EstadoPedido.EN_CAMINO, EstadoPedido.ENTREGADO}


class TipoEntrega(str, Enum):
    LOCAL = "local"          # own courier
    NACIONAL = "nacional"    # shipping carrier


class EstadoPago(str, Enum):
    PENDIENTE = "pendiente"
    APROBADO = "aprobado"
    RECHAZADO = "rechazado"


class EstadoConversacion(str, Enum):
    AGENTE = "agente"        # the agent replies
    ESCALADA = "escalada"    # waiting for a person to take it; the agent no longer replies
    HUMANO = "humano"        # a team member is handling it


@dataclass(frozen=True)
class Producto:
    id: str
    nombre: str
    precio: int  # COP, no decimals
    stock: int
    descripcion: str = ""


@dataclass
class LineaPedido:
    producto: Producto  # copy of the product at order time: the price is locked in
    cantidad: int

    @property
    def subtotal(self) -> int:
        return self.producto.precio * self.cantidad


@dataclass
class Cliente:
    nombre: str | None = None
    telefono: str | None = None


@dataclass
class Entrega:
    tipo: TipoEntrega
    direccion: str
    ciudad: str
    franja: str | None = None


@dataclass
class Pago:
    """Payment attempt at the gateway. Only the verified webhook marks it as approved."""

    referencia: str
    monto: int
    url: str
    estado: EstadoPago = EstadoPago.PENDIENTE
    transaccion_id: str | None = None


@dataclass
class Despacho:
    """Delivery schedule, set by the team after payment."""

    fecha: str                     # YYYY-MM-DD
    franja: str
    responsable: str               # courier (local) or shipping carrier (national)
    guia: str | None = None        # shipping carrier tracking number


@dataclass
class CambioEstado:
    estado: EstadoPedido
    momento: datetime
    nota: str = ""


class ErrorPedido(ValueError):
    """Broken business rule; the message can be shown to the customer."""


@dataclass
class Pedido:
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    lineas: list[LineaPedido] = field(default_factory=list)
    cliente: Cliente = field(default_factory=Cliente)
    entrega: Entrega | None = None
    estado: EstadoPedido = EstadoPedido.BORRADOR
    pago: Pago | None = None
    despacho: Despacho | None = None
    historial: list[CambioEstado] = field(default_factory=list)

    # --- draft editing --------------------------------------------------
    def _exigir(self, *estados: EstadoPedido) -> None:
        if self.estado not in estados:
            raise ErrorPedido(f"El pedido está en estado '{self.estado.value}' y no permite esa acción.")

    def _exigir_borrador(self) -> None:
        if self.estado != EstadoPedido.BORRADOR:
            raise ErrorPedido(f"El pedido ya está en estado '{self.estado.value}' y no se puede modificar.")

    def agregar(self, producto: Producto, cantidad: int) -> LineaPedido:
        self._exigir_borrador()
        if cantidad <= 0:
            raise ErrorPedido("La cantidad debe ser mayor que cero.")
        linea = self._linea(producto.id)
        nueva_cantidad = cantidad + (linea.cantidad if linea else 0)
        if nueva_cantidad > producto.stock:
            raise ErrorPedido(f"Solo hay {producto.stock} unidades de {producto.nombre}.")
        if linea:
            linea.cantidad = nueva_cantidad
            return linea
        linea = LineaPedido(producto, cantidad)
        self.lineas.append(linea)
        return linea

    def quitar(self, producto_id: str, cantidad: int | None = None) -> None:
        self._exigir_borrador()
        linea = self._linea(producto_id)
        if not linea:
            raise ErrorPedido("Ese producto no está en el pedido.")
        if cantidad is None or cantidad >= linea.cantidad:
            self.lineas.remove(linea)
        else:
            linea.cantidad -= cantidad

    def definir_cliente(self, nombre: str | None, telefono: str | None) -> None:
        self._exigir_borrador()
        if nombre:
            self.cliente.nombre = nombre.strip().title()
        if telefono:
            digitos = "".join(c for c in telefono if c.isdigit())
            if len(digitos) < 7:
                raise ErrorPedido("El teléfono no parece válido.")
            self.cliente.telefono = digitos

    def definir_entrega(self, entrega: Entrega) -> None:
        self._exigir_borrador()
        if not entrega.direccion.strip():
            raise ErrorPedido("Falta la dirección de entrega.")
        if not entrega.ciudad.strip():
            raise ErrorPedido("Falta la ciudad de entrega.")
        self.entrega = entrega

    def faltantes(self) -> list[str]:
        faltan = []
        if not self.lineas:
            faltan.append("productos")
        if not self.cliente.nombre:
            faltan.append("nombre del cliente")
        if not self.cliente.telefono:
            faltan.append("teléfono")
        if not self.entrega:
            faltan.append("dirección de entrega")
        return faltan

    # --- lifecycle -------------------------------------------------------
    def _mover(self, nuevo: EstadoPedido, nota: str = "") -> None:
        if nuevo not in TRANSICIONES[self.estado]:
            raise ErrorPedido(f"No se puede pasar de '{self.estado.value}' a '{nuevo.value}'.")
        self.estado = nuevo
        self.historial.append(CambioEstado(nuevo, ahora(), nota))

    def confirmar(self) -> None:
        """Closes the draft. Moving to PAGADO is done only by the gateway webhook."""
        self._exigir_borrador()
        faltan = self.faltantes()
        if faltan:
            raise ErrorPedido("Falta: " + ", ".join(faltan) + ".")
        self._mover(EstadoPedido.PENDIENTE_PAGO, "Confirmado por el cliente")

    def asignar_pago(self, pago: Pago) -> None:
        """Stores the current payment link. It is only replaced if the previous one was declined."""
        self._exigir(EstadoPedido.PENDIENTE_PAGO)
        if self.pago and self.pago.estado == EstadoPago.PENDIENTE:
            raise ErrorPedido("El pedido ya tiene un link de pago vigente.")
        if pago.monto != self.total:
            raise ErrorPedido("El monto del link no coincide con el total del pedido.")
        self.pago = pago

    def registrar_pago(self, referencia: str, transaccion_id: str, monto: int, aprobado: bool) -> bool:
        """Applies the gateway result, ALREADY VERIFIED. Returns False if the event was already applied.

        This is the only way to reach PAGADO (business rule 1).
        """
        if not self.pago or self.pago.referencia != referencia:
            raise ErrorPedido("La referencia de pago no corresponde a este pedido.")
        if self.pago.transaccion_id == transaccion_id and self.pago.estado != EstadoPago.PENDIENTE:
            return False  # repeated webhook: idempotent
        if self.pago.estado == EstadoPago.APROBADO:
            raise ErrorPedido("Este pedido ya tiene un pago aprobado.")
        if not aprobado:
            self.pago.estado = EstadoPago.RECHAZADO
            self.pago.transaccion_id = transaccion_id
            return True
        if monto != self.pago.monto or monto != self.total:
            raise ErrorPedido(f"El monto pagado ({monto}) no coincide con el total ({self.total}).")
        self._exigir(EstadoPedido.PENDIENTE_PAGO)
        self.pago.estado = EstadoPago.APROBADO
        self.pago.transaccion_id = transaccion_id
        self._mover(EstadoPedido.PAGADO, f"Pago aprobado ({transaccion_id})")
        return True

    def agendar(self, fecha: str, franja: str, responsable: str) -> None:
        """Schedules (or reschedules) the delivery of a paid order."""
        if not (fecha and franja and responsable):
            raise ErrorPedido("Para agendar se necesitan fecha, franja y responsable.")
        guia = self.despacho.guia if self.despacho else None
        nota = "Reprogramado" if self.estado == EstadoPedido.AGENDADO else "Agendado"
        self._mover(EstadoPedido.AGENDADO, f"{nota}: {fecha} {franja} · {responsable}")
        self.despacho = Despacho(fecha=fecha, franja=franja, responsable=responsable, guia=guia)

    def despachar(self, guia: str | None = None) -> None:
        """Goes out for delivery. Carrier shipments require a tracking number."""
        self._exigir(EstadoPedido.AGENDADO)
        guia = (guia or "").strip() or None
        if self.entrega and self.entrega.tipo == TipoEntrega.NACIONAL and not guia:
            raise ErrorPedido("Los envíos por transportadora necesitan el número de guía.")
        assert self.despacho is not None
        self.despacho.guia = guia
        self._mover(EstadoPedido.EN_CAMINO, f"Guía {guia}" if guia else "Salió con el repartidor")

    def marcar_entregado(self) -> None:
        self._mover(EstadoPedido.ENTREGADO, "Entregado")

    def cancelar(self, motivo: str) -> None:
        self._mover(EstadoPedido.CANCELADO, motivo or "Cancelado")

    # --- queries -------------------------------------------------------
    @property
    def total(self) -> int:
        return sum(l.subtotal for l in self.lineas)

    @property
    def pagado(self) -> bool:
        return self.estado in ESTADOS_PAGADOS

    def _linea(self, producto_id: str) -> LineaPedido | None:
        return next((l for l in self.lineas if l.producto.id == producto_id), None)

    def a_dict(self) -> dict:
        """Public view of the order (API and UI)."""
        return {
            "id": self.id,
            "estado": self.estado.value,
            "lineas": [
                {
                    "producto_id": l.producto.id,
                    "nombre": l.producto.nombre,
                    "precio": l.producto.precio,
                    "cantidad": l.cantidad,
                    "subtotal": l.subtotal,
                }
                for l in self.lineas
            ],
            "total": self.total,
            "cliente": {"nombre": self.cliente.nombre, "telefono": self.cliente.telefono},
            "entrega": None
            if not self.entrega
            else {
                "tipo": self.entrega.tipo.value,
                "direccion": self.entrega.direccion,
                "ciudad": self.entrega.ciudad,
                "franja": self.entrega.franja,
            },
            "pago": None
            if not self.pago
            else {
                "referencia": self.pago.referencia,
                "monto": self.pago.monto,
                "url": self.pago.url,
                "estado": self.pago.estado.value,
            },
            "despacho": None
            if not self.despacho
            else {
                "fecha": self.despacho.fecha,
                "franja": self.despacho.franja,
                "responsable": self.despacho.responsable,
                "guia": self.despacho.guia,
            },
            "historial": [
                {"estado": c.estado.value, "momento": c.momento.isoformat(), "nota": c.nota} for c in self.historial
            ],
            "faltantes": self.faltantes(),
        }


@dataclass(frozen=True)
class Asesor:
    id: str
    nombre: str
    tono: str                 # short summary for the UI
    personalidad: str         # style instructions for the LLM
    muletilla: str            # signature phrase
    saludo: str               # first message of the conversation
    usa_emojis: bool = False
    genero: str = ""          # "femenino" | "masculino": grammatical agreement in the UI ("la agente", "el agente")


@dataclass(frozen=True)
class Repartidor:
    id: str
    nombre: str
    telefono: str = ""


@dataclass
class Operador:
    """Team member who logs into the panel. The password is never stored: only its hash (scrypt)."""

    usuario: str              # login identifier, lowercase
    nombre: str               # what is shown to the customer and stored in the audit log
    hash_clave: str
    activo: bool = True
    rol: str = "atencion"     # administrador | logistica | atencion (see ROLES in operacion/acceso.py)


@dataclass
class Conversacion:
    asesor_id: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    pedido: Pedido = field(default_factory=Pedido)
    mensajes: list[dict] = field(default_factory=list)  # history in chat format (user/assistant/tool)
    estado: EstadoConversacion = EstadoConversacion.AGENTE
    motivo_escalamiento: str | None = None
    operador: str | None = None                          # person handling it
    creada: datetime = field(default_factory=ahora)
    ultimo_mensaje_cliente: datetime | None = None
    pedidos_anteriores: list[Pedido] = field(default_factory=list)  # delivered or cancelled
    version: int = 0                                                  # optimistic concurrency control

    def todos_los_pedidos(self) -> list[Pedido]:
        return [self.pedido, *self.pedidos_anteriores]

    def nuevo_pedido_si_cerrado(self) -> bool:
        """If the current order is finished (delivered/cancelled), opens a new one with the customer's details."""
        if self.pedido.estado not in (EstadoPedido.ENTREGADO, EstadoPedido.CANCELADO):
            return False
        anterior = self.pedido
        self.pedidos_anteriores.insert(0, anterior)
        self.pedido = Pedido(cliente=Cliente(anterior.cliente.nombre, anterior.cliente.telefono))
        return True

    def registrar_mensaje_cliente(self, texto: str) -> None:
        self.mensajes.append({"role": "user", "content": texto})
        self.ultimo_mensaje_cliente = ahora()

    def ventana_abierta(self, momento: datetime | None = None) -> bool:
        """Can the customer be messaged without special templates/tags? (24-hour rule)."""
        if not self.ultimo_mensaje_cliente:
            return True  # the customer opened the conversation by writing; no own messages yet
        return (momento or ahora()) - self.ultimo_mensaje_cliente <= VENTANA_MENSAJERIA

    def escalar(self, motivo: str) -> None:
        if self.estado == EstadoConversacion.AGENTE:
            self.estado = EstadoConversacion.ESCALADA
            self.motivo_escalamiento = motivo.strip() or "Sin motivo"

    def tomar(self, operador: str) -> None:
        if not operador.strip():
            raise ErrorPedido("Indica quién toma la conversación.")
        self.estado = EstadoConversacion.HUMANO
        self.operador = operador.strip()

    def devolver_al_agente(self) -> None:
        self.estado = EstadoConversacion.AGENTE
        self.operador = None
        self.motivo_escalamiento = None
