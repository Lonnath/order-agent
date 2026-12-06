"""SIMULATED payment gateway: never goes out to the internet.

It follows the contract of a real gateway (Wompi) so the rest of the system
does not change when the real one is connected:
1. `crear_link` returns a payment link with a unique reference per attempt.
2. The gateway reports the result with a SIGNED webhook (HMAC-SHA256 of the body).
3. The webhook receiver does not trust it: it re-checks the transaction through the "API".

The simulated checkout (/pagar/{referencia}) calls `simular_pago`, which builds the
same signed webhook the gateway would send.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading

from app.domain.ports import FirmaInvalida, LinkPago, Transaccion

CABECERA_FIRMA = "x-firma-pasarela"


class PasarelaSimulada:
    nombre = "simulada"

    def __init__(self, secreto: str, url_publica: str):
        if not secreto:
            raise ValueError("La pasarela simulada necesita un secreto para firmar los webhooks.")
        self._secreto = secreto.encode()
        self._url = url_publica.rstrip("/")
        self._transacciones: dict[str, Transaccion] = {}
        self._lock = threading.Lock()

    # --- port contract -------------------------------------------------
    def crear_link(self, pedido_id: str, monto: int, descripcion: str) -> LinkPago:
        referencia = f"{pedido_id}-{secrets.token_hex(3)}"  # one attempt = one reference
        return LinkPago(referencia=referencia, url=f"{self._url}/pagar/{referencia}", monto=monto)

    def verificar_evento(self, cuerpo: bytes, cabeceras: dict[str, str]) -> str:
        firma = {k.lower(): v for k, v in cabeceras.items()}.get(CABECERA_FIRMA, "")
        if not firma or not hmac.compare_digest(firma, self.firmar(cuerpo)):
            raise FirmaInvalida("Firma del webhook inválida.")
        try:
            return str(json.loads(cuerpo)["datos"]["transaccion_id"])
        except (ValueError, KeyError, TypeError) as e:
            raise FirmaInvalida("Evento mal formado.") from e

    def consultar_transaccion(self, transaccion_id: str) -> Transaccion:
        tx = self._transacciones.get(transaccion_id)
        if not tx:
            raise LookupError(f"La pasarela no conoce la transacción {transaccion_id}.")
        return tx

    # --- simulation only ----------------------------------------------
    def firmar(self, cuerpo: bytes) -> str:
        return hmac.new(self._secreto, cuerpo, hashlib.sha256).hexdigest()

    def simular_pago(self, referencia: str, monto: int, aprobado: bool) -> tuple[bytes, dict[str, str]]:
        """Creates the transaction and returns the (body, headers) of the webhook the gateway would send."""
        tx = Transaccion(
            id="TX-" + secrets.token_hex(4).upper(),
            referencia=referencia,
            monto=monto,
            aprobada=aprobado,
            estado="APPROVED" if aprobado else "DECLINED",
        )
        with self._lock:
            self._transacciones[tx.id] = tx
        cuerpo = json.dumps(
            {
                "evento": "transaccion.actualizada",
                "datos": {"transaccion_id": tx.id, "referencia": referencia, "estado": tx.estado, "monto": monto},
            }
        ).encode()
        return cuerpo, {CABECERA_FIRMA: self.firmar(cuerpo)}
