"""In-memory / JSON file adapters. PostgreSQL lives in `postgres.py`."""
from __future__ import annotations

import json
import threading
from pathlib import Path

from app.domain.models import Asesor, Conversacion, Operador, Producto, Repartidor, ahora, normalizar
from app.domain.ports import EventoAuditoria

DATA = Path(__file__).resolve().parent.parent / "data"


class CatalogoJSON:
    def __init__(self, ruta: Path = DATA / "catalogo.json"):
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        self._productos = [Producto(**p) for p in datos["productos"]]

    def listar(self) -> list[Producto]:
        return list(self._productos)

    def buscar(self, texto: str) -> Producto | None:
        """Match by id, full name or words (tolerant of accents and plurals)."""
        consulta = normalizar(texto)
        if not consulta:
            return None
        for p in self._productos:
            if consulta == p.id.lower() or consulta == normalizar(p.nombre):
                return p
        palabras = {w.rstrip("s") for w in consulta.split() if len(w) > 2}
        mejor, puntaje = None, 0
        for p in self._productos:
            nombre = {w.rstrip("s") for w in normalizar(p.nombre).split()}
            comunes = len(palabras & nombre)
            if comunes > puntaje:
                mejor, puntaje = p, comunes
        return mejor


class AsesoresJSON:
    def __init__(self, ruta: Path = DATA / "asesores.json"):
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        self._asesores = {a["id"]: Asesor(**a) for a in datos["asesores"]}

    def listar(self) -> list[Asesor]:
        return list(self._asesores.values())

    def obtener(self, asesor_id: str) -> Asesor | None:
        return self._asesores.get(asesor_id)


class RepartidoresJSON:
    def __init__(self, ruta: Path = DATA / "repartidores.json"):
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        self._repartidores = [Repartidor(**r) for r in datos["repartidores"]]
        self.transportadoras: list[str] = datos.get("transportadoras", [])

    def listar(self) -> list[Repartidor]:
        return list(self._repartidores)


class OperadoresJSON:
    """Team accounts in a local file (outside git). With `ruta=None` they live only in memory (tests)."""

    def __init__(self, ruta: Path | None = DATA / "operadores.local.json"):
        self._ruta = ruta
        self._lock = threading.Lock()
        self._datos: dict[str, Operador] = {}
        if ruta and ruta.exists():
            for o in json.loads(ruta.read_text(encoding="utf-8"))["operadores"]:
                self._datos[o["usuario"]] = Operador(**o)

    def obtener(self, usuario: str) -> Operador | None:
        return self._datos.get(usuario)

    def guardar(self, operador: Operador) -> None:
        with self._lock:
            self._datos[operador.usuario] = operador
            if self._ruta:
                contenido = {"operadores": [vars(o) for o in self._datos.values()]}
                temporal = self._ruta.with_suffix(".tmp")
                temporal.write_text(json.dumps(contenido, ensure_ascii=False, indent=2), encoding="utf-8")
                temporal.replace(self._ruta)  # atomic replace: a file is never left half-written

    def listar(self) -> list[Operador]:
        return sorted(self._datos.values(), key=lambda o: o.usuario)


class ConversacionesEnMemoria:
    def __init__(self) -> None:
        self._datos: dict[str, Conversacion] = {}
        self._lock = threading.Lock()

    def guardar(self, conversacion: Conversacion) -> None:
        with self._lock:
            self._datos[conversacion.id] = conversacion

    def obtener(self, conversacion_id: str) -> Conversacion | None:
        return self._datos.get(conversacion_id)

    def por_pedido(self, pedido_id: str) -> Conversacion | None:
        return next(
            (c for c in self._datos.values() if any(p.id == pedido_id for p in c.todos_los_pedidos())), None
        )

    def listar(self) -> list[Conversacion]:
        return sorted(self._datos.values(), key=lambda c: c.creada, reverse=True)


class AuditoriaEnMemoria:
    def __init__(self) -> None:
        self._eventos: list[EventoAuditoria] = []
        self._lock = threading.Lock()

    def registrar(self, evento: EventoAuditoria) -> None:
        evento.momento = evento.momento or ahora()
        with self._lock:
            self._eventos.append(evento)

    def listar(self, pedido_id=None, conversacion_id=None, limite: int = 200) -> list[EventoAuditoria]:
        eventos = [
            e for e in self._eventos
            if (pedido_id is None or e.pedido_id == pedido_id)
            and (conversacion_id is None or e.conversacion_id == conversacion_id)
        ]
        return list(reversed(eventos))[:limite]
