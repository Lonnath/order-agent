# Order agent

## Problem

A store handles its sales through chat: the customer asks about products, builds an order, pays
and waits for delivery. This agent talks to the customer to **define the order, generate the
payment link and report the delivery status**, and hands complaints and unusual cases over to a
person. The store's team works from a **panel** (payments, deliveries and escalated
conversations).

The payment gateway is **simulated** but follows the contract of a real one: payment link,
signed webhook and transaction re-check.

## Domain

- **Order:** catalog products, customer details (name, phone, address) and delivery type. State
  lifecycle:

  ```
  borrador → pendiente_pago → pagado → agendado → en_camino → entregado
  ```

  `cancelado` is possible from any state before the order goes out for delivery. Every change is
  recorded in the order history and in the audit log.
- **Delivery:** by the store's own couriers within the home city and by a shipping carrier
  outside it.
- **Conversation:** handled by the **agent**, **escalated** (waiting for a person) or **with a
  person** from the team. It tracks Messenger's 24-hour window.
- **Advisor:** the persona the agent uses to serve customers (name and tone of the prompt).
- **Operator:** a team account with a role that defines what it can do in the panel.

## Business rules

1. **Only the verified webhook marks an order as paid.** The HMAC signature is validated, the
   transaction is re-checked with the gateway, and reference and amount are compared. "I already
   paid" or a screenshot only lead to checking the status. A repeated webhook does nothing; one
   with a different amount escalates the conversation to a person.
2. **The agent does not make up** products, prices or stock: everything goes through tools.
3. **Complaints, refunds and cancelling paid orders → escalate to a human.** While the
   conversation is escalated or with a person, the agent does not reply.
4. **Messenger's 24-hour window:** outside of it the team cannot reply and automatic
   notifications are not sent (they stay in the audit log).
5. **Automatic customer notifications:** payment confirmation and every state change made by the
   team (scheduled, out for delivery, delivered, cancelled; if it was already paid, the refund is
   announced) reach the chat, as do replies from a person.
6. **Concurrency:** each conversation has a lock and each record a `version` column; if two
   processes save at the same time, one gets a conflict (HTTP 409) instead of overwriting the
   other.

## Panel roles

The server rejects (403) whatever the role does not allow, and the panel hides it:

| Action | administrador | logistica | atencion |
|---|---|---|---|
| View orders, conversations and audit log | ✓ | ✓ | ✓ |
| Schedule, dispatch, mark as delivered | ✓ | ✓ | |
| Take over, reply to and hand back conversations | ✓ | | ✓ |
| Cancel unpaid orders | ✓ | | ✓ |
| Cancel paid orders (implies a refund) | ✓ | | |

Passwords are stored as hashes (scrypt); sessions are HMAC-signed and expire; accounts are locked
after several failed attempts. A role change applies from the next action, and deactivating an
account closes its sessions.

## Architecture (hexagonal)

The core does not depend on providers. Each external system comes in through a **port**
(`app/domain/ports.py`, `typing.Protocol`) and is implemented by an **adapter**;
`app/container.py` picks which one to use based on configuration.

```
app/
├── domain/          # Core: Pedido (state lifecycle), Conversación, rules and ports
├── agent/           # Per-advisor prompt, tools and agent service
├── operacion/       # Use cases outside the chat: payments (webhook), panel, notifications, access
├── adapters/
│   ├── llm/         # fake (rules) · ollama
│   ├── search/      # fake · google_gemini
│   ├── pagos/       # simulated
│   ├── memoria.py   # catalog/advisors/couriers (JSON), in-memory conversations and audit log
│   ├── postgres.py  # conversations, orders, operators and audit log in PostgreSQL
│   └── serializacion.py
├── api/             # FastAPI routes: chat, payments, panel, error translation
├── container.py     # picks adapters based on configuration
├── main.py          # builds the app and serves the pages
└── static/          # UI (HTML/CSS/JS, no build step)
db/esquema.sql       # tables: conversaciones, pedidos, operadores, auditoria
```

| Port | Adapters |
|---|---|
| `ClienteLLM` | Deterministic rule-based LLM · Ollama (tool calling) |
| `BuscadorWeb` | fake · Gemini with grounding |
| `PasarelaPago` | simulated (link + signed webhook + re-check) |
| `Repositorio*` / `RegistroAuditoria` | in-memory · PostgreSQL |

The agent works as an LLM → tools loop, with at most 5 steps per turn, and stays silent when the
conversation is not in its hands.

## User interface

| Page | What it shows |
|---|---|
| `/` | Customer chat: connected advisor, tools used, live order, payment button and notifications that arrive on their own |
| `/pagar/{referencia}` | Simulated checkout: approving or rejecting the payment triggers the signed webhook |
| `/panel` | Team panel: orders by state, schedule/dispatch/deliver/cancel, escalated conversations, reply as a person and hand back to the agent, audit log |
| `/docs` | API documentation (OpenAPI) |
