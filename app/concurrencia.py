"""One lock per conversation: the chat, the payment webhook and the panel may touch the same order at once.

Works within a single process. With several processes/servers, protection comes from the
PostgreSQL `version` column (optimistic concurrency).
"""
from __future__ import annotations

import threading


class ConflictoConcurrencia(RuntimeError):
    """Another process saved the conversation first; it must be re-read and retried."""


class Candados:
    def __init__(self) -> None:
        self._global = threading.Lock()
        self._candados: dict[str, threading.Lock] = {}

    def de(self, clave: str) -> threading.Lock:
        with self._global:
            return self._candados.setdefault(clave, threading.Lock())
