"""Fake search engine for tests: never goes out to the internet."""
from __future__ import annotations

from app.domain.ports import Fuente, ResultadoBusqueda


class BuscadorFalso:
    nombre = "fake"

    def __init__(self) -> None:
        self.consultas: list[str] = []

    def buscar(self, consulta: str) -> ResultadoBusqueda:
        self.consultas.append(consulta)
        return ResultadoBusqueda(
            resumen=f"(Resultado simulado) Información pública sobre: {consulta}.",
            fuentes=[Fuente(titulo="Resultado de ejemplo", url="https://www.google.com/search?q=" + consulta.replace(" ", "+"))],
            consultas=[consulta],
        )
