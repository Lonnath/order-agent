-- Order agent schema. Idempotent: can be applied several times.
-- Apply with:  python -m app.adapters.postgres

-- The conversation is stored in full as JSONB (history, current order and previous ones).
-- `version` implements optimistic concurrency: a save with a stale version fails.
CREATE TABLE IF NOT EXISTS conversaciones (
    id              text        PRIMARY KEY,
    asesor_id       text        NOT NULL,
    estado          text        NOT NULL,
    creada          timestamptz NOT NULL,
    actualizada     timestamptz NOT NULL DEFAULT now(),
    version         integer     NOT NULL DEFAULT 1,
    datos           jsonb       NOT NULL
);
CREATE INDEX IF NOT EXISTS conversaciones_estado_idx ON conversaciones (estado);

-- Orders index to query them without opening the JSON (panel, payments webhook).
CREATE TABLE IF NOT EXISTS pedidos (
    id              text        PRIMARY KEY,
    conversacion_id text        NOT NULL REFERENCES conversaciones (id) ON DELETE CASCADE,
    estado          text        NOT NULL,
    total           bigint      NOT NULL,
    actualizado     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pedidos_conversacion_idx ON pedidos (conversacion_id);
CREATE INDEX IF NOT EXISTS pedidos_estado_idx ON pedidos (estado);

-- Append-only log of what the agent, the gateway and the team do.
CREATE TABLE IF NOT EXISTS auditoria (
    id              bigserial   PRIMARY KEY,
    momento         timestamptz NOT NULL DEFAULT now(),
    tipo            text        NOT NULL,
    conversacion_id text,
    pedido_id       text,
    detalle         jsonb       NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS auditoria_pedido_idx ON auditoria (pedido_id, momento DESC);
CREATE INDEX IF NOT EXISTS auditoria_conversacion_idx ON auditoria (conversacion_id, momento DESC);

-- Team accounts for the panel. Only the password hash (scrypt), never the password.
CREATE TABLE IF NOT EXISTS operadores (
    usuario         text        PRIMARY KEY,
    nombre          text        NOT NULL,
    hash_clave      text        NOT NULL,
    activo          boolean     NOT NULL DEFAULT true,
    creado          timestamptz NOT NULL DEFAULT now()
);
-- Account role (permissions in app/operacion/acceso.py). Idempotent ALTER
-- for databases created earlier. Defaults to the role with the least power over paid orders.
ALTER TABLE operadores ADD COLUMN IF NOT EXISTS rol text NOT NULL DEFAULT 'atencion';
