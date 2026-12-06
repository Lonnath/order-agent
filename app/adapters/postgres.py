"""PostgreSQL repositories (psycopg 3). Enabled with PERSISTENCIA=postgres and DATABASE_URL.

Apply the schema:  python -m app.adapters.postgres
"""
from __future__ import annotations

from pathlib import Path

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from app.adapters.serializacion import conversacion_a_json, conversacion_desde_json
from app.concurrencia import ConflictoConcurrencia
from app.domain.models import Conversacion, Operador
from app.domain.ports import EventoAuditoria

ESQUEMA = Path(__file__).resolve().parents[2] / "db" / "esquema.sql"
LIMITE_LISTADO = 500


def crear_pool(url: str) -> ConnectionPool:
    return ConnectionPool(url, min_size=1, max_size=5, open=True, kwargs={"application_name": "agente-pedidos"})


def aplicar_esquema(pool: ConnectionPool) -> None:
    with pool.connection() as cn:
        cn.execute(ESQUEMA.read_text(encoding="utf-8"))


class ConversacionesPostgres:
    def __init__(self, pool: ConnectionPool):
        self._pool = pool

    def guardar(self, conv: Conversacion) -> None:
        datos = Jsonb(conversacion_a_json(conv))
        with self._pool.connection() as cn, cn.transaction():
            if conv.version == 0:
                cur = cn.execute(
                    """INSERT INTO conversaciones (id, asesor_id, estado, creada, version, datos)
                       VALUES (%s, %s, %s, %s, 1, %s) ON CONFLICT (id) DO NOTHING""",
                    (conv.id, conv.asesor_id, conv.estado.value, conv.creada, datos),
                )
            else:
                cur = cn.execute(
                    """UPDATE conversaciones
                          SET asesor_id = %s, estado = %s, datos = %s, version = version + 1, actualizada = now()
                        WHERE id = %s AND version = %s""",
                    (conv.asesor_id, conv.estado.value, datos, conv.id, conv.version),
                )
            if cur.rowcount != 1:
                raise ConflictoConcurrencia(f"La conversación {conv.id} cambió mientras se procesaba.")
            for p in conv.todos_los_pedidos():
                cn.execute(
                    """INSERT INTO pedidos (id, conversacion_id, estado, total) VALUES (%s, %s, %s, %s)
                       ON CONFLICT (id) DO UPDATE
                          SET estado = EXCLUDED.estado, total = EXCLUDED.total, actualizado = now()
                        WHERE pedidos.estado <> EXCLUDED.estado OR pedidos.total <> EXCLUDED.total""",
                    (p.id, conv.id, p.estado.value, p.total),
                )
        conv.version += 1

    def obtener(self, conversacion_id: str) -> Conversacion | None:
        with self._pool.connection() as cn:
            fila = cn.execute("SELECT datos, version FROM conversaciones WHERE id = %s", (conversacion_id,)).fetchone()
        return conversacion_desde_json(fila[0], fila[1]) if fila else None

    def por_pedido(self, pedido_id: str) -> Conversacion | None:
        with self._pool.connection() as cn:
            fila = cn.execute(
                """SELECT c.datos, c.version FROM pedidos p
                     JOIN conversaciones c ON c.id = p.conversacion_id
                    WHERE p.id = %s""",
                (pedido_id,),
            ).fetchone()
        return conversacion_desde_json(fila[0], fila[1]) if fila else None

    def listar(self) -> list[Conversacion]:
        with self._pool.connection() as cn:
            filas = cn.execute(
                "SELECT datos, version FROM conversaciones ORDER BY creada DESC LIMIT %s", (LIMITE_LISTADO,)
            ).fetchall()
        return [conversacion_desde_json(d, v) for d, v in filas]


class AuditoriaPostgres:
    def __init__(self, pool: ConnectionPool):
        self._pool = pool

    def registrar(self, evento: EventoAuditoria) -> None:
        with self._pool.connection() as cn:
            cn.execute(
                """INSERT INTO auditoria (momento, tipo, conversacion_id, pedido_id, detalle)
                   VALUES (COALESCE(%s, now()), %s, %s, %s, %s)""",
                (evento.momento, evento.tipo, evento.conversacion_id, evento.pedido_id, Jsonb(evento.detalle)),
            )

    def listar(self, pedido_id=None, conversacion_id=None, limite: int = 200) -> list[EventoAuditoria]:
        with self._pool.connection() as cn:
            filas = cn.execute(
                """SELECT tipo, detalle, conversacion_id, pedido_id, momento FROM auditoria
                    WHERE (%(p)s::text IS NULL OR pedido_id = %(p)s)
                      AND (%(c)s::text IS NULL OR conversacion_id = %(c)s)
                    ORDER BY momento DESC, id DESC LIMIT %(l)s""",
                {"p": pedido_id, "c": conversacion_id, "l": limite},
            ).fetchall()
        return [EventoAuditoria(t, d, c, p, m) for t, d, c, p, m in filas]


class OperadoresPostgres:
    def __init__(self, pool: ConnectionPool):
        self._pool = pool

    def obtener(self, usuario: str) -> Operador | None:
        with self._pool.connection() as cn:
            fila = cn.execute(
                "SELECT usuario, nombre, hash_clave, activo, rol FROM operadores WHERE usuario = %s", (usuario,)
            ).fetchone()
        return Operador(*fila) if fila else None

    def guardar(self, operador: Operador) -> None:
        with self._pool.connection() as cn:
            cn.execute(
                """INSERT INTO operadores (usuario, nombre, hash_clave, activo, rol) VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (usuario) DO UPDATE
                      SET nombre = EXCLUDED.nombre, hash_clave = EXCLUDED.hash_clave,
                          activo = EXCLUDED.activo, rol = EXCLUDED.rol""",
                (operador.usuario, operador.nombre, operador.hash_clave, operador.activo, operador.rol),
            )

    def listar(self) -> list[Operador]:
        with self._pool.connection() as cn:
            filas = cn.execute("SELECT usuario, nombre, hash_clave, activo, rol FROM operadores ORDER BY usuario").fetchall()
        return [Operador(*f) for f in filas]


if __name__ == "__main__":
    from app.config import Settings

    s = Settings.desde_entorno()
    if not s.database_url:
        raise SystemExit("Falta DATABASE_URL en .env")
    with crear_pool(s.database_url) as pool:
        aplicar_esquema(pool)
    print("Esquema aplicado.")
