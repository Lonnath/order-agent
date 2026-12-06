"""Team panel access: password accounts and signed sessions.

- Passwords: only their scrypt hash (standard library) with a random salt is stored.
- Session: `datos.firma` token (HMAC-SHA256 with PANEL_SECRETO) carried in an HttpOnly cookie.
  There is no sessions table: the token carries the username and expiry, and the signature prevents tampering.
  It also carries a fingerprint of the password hash, so changing the password closes open sessions,
  and the account is re-read on every request (a deactivated account loses access immediately).
- Failed attempts: after several in a row, the account is locked for a few minutes (in-memory counter).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
from datetime import timedelta
from enum import Enum

from app.domain.models import ErrorPedido, Operador, ahora
from app.domain.ports import EventoAuditoria, RegistroAuditoria, RepositorioOperadores

# scrypt parameters: ~16 MB of memory and a few tens of ms per attempt.
_N, _R, _P, _LARGO = 2**14, 8, 1, 32
USUARIO_VALIDO = re.compile(r"^[a-z0-9._-]{3,40}$")
CLAVE_MINIMA = 10


class Permiso(str, Enum):
    VER = "ver"                          # listings, detail and audit log
    ENTREGAS = "entregas"                # schedule, dispatch, mark as delivered
    CONVERSACIONES = "conversaciones"    # take over, reply as a person, hand back to the agent
    CANCELAR = "cancelar"                # cancel unpaid orders
    CANCELAR_PAGADOS = "cancelar_pagados"  # cancel already paid orders (implies a refund)


# Roles = sets of permissions. An unknown role has no permissions.
ROLES: dict[str, frozenset[Permiso]] = {
    "administrador": frozenset(Permiso),
    "logistica": frozenset({Permiso.VER, Permiso.ENTREGAS}),
    "atencion": frozenset({Permiso.VER, Permiso.CONVERSACIONES, Permiso.CANCELAR}),
}


def permisos_de(operador: Operador) -> frozenset[Permiso]:
    return ROLES.get(operador.rol, frozenset())


class NoAutenticado(Exception):
    """Missing or expired session, or username/password mismatch."""


class SinPermiso(Exception):
    """The account exists and has a session, but its role does not allow the action."""


class DemasiadosIntentos(Exception):
    """The account is temporarily locked after failed attempts."""


def exigir_permiso(operador: Operador, permiso: Permiso) -> None:
    if permiso not in permisos_de(operador):
        raise SinPermiso(f"Tu rol ({operador.rol}) no permite esta acción.")


def hashear_clave(clave: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=_N, r=_R, p=_P, dklen=_LARGO)
    return f"scrypt${_N}${_R}${_P}${sal.hex()}${h.hex()}"


def verificar_clave(clave: str, guardado: str) -> bool:
    try:
        algoritmo, n, r, p, sal, esperado = guardado.split("$")
        if algoritmo != "scrypt":
            return False
        esperado_b = bytes.fromhex(esperado)
        calculado = hashlib.scrypt(
            clave.encode(), salt=bytes.fromhex(sal), n=int(n), r=int(r), p=int(p), dklen=len(esperado_b)
        )
    except ValueError:
        return False
    return hmac.compare_digest(calculado, esperado_b)


# Hash of a password nobody knows: a scrypt is computed for non-existent users too,
# so the response time does not reveal which users exist.
_HASH_SEÑUELO = hashear_clave(secrets.token_hex(16))


def _b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).rstrip(b"=").decode()


def _desde_b64(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


class ServicioAcceso:
    def __init__(
        self,
        operadores: RepositorioOperadores,
        auditoria: RegistroAuditoria,
        secreto: str,
        duracion: timedelta = timedelta(hours=12),
        max_intentos: int = 5,
        bloqueo: timedelta = timedelta(minutes=5),
    ):
        if not secreto:
            raise ValueError("ServicioAcceso necesita un secreto para firmar las sesiones.")
        self.operadores = operadores
        self.auditoria = auditoria
        self._secreto = secreto.encode()
        self.duracion = duracion
        self.max_intentos = max_intentos
        self.bloqueo = bloqueo
        self._fallos: dict[str, tuple[int, float]] = {}  # username -> (consecutive failures, locked until)
        self._lock = threading.Lock()

    # --- accounts --------------------------------------------------------
    def crear_operador(self, usuario: str, nombre: str, clave: str, rol: str) -> Operador:
        """Creates the account or, if it already exists, changes its name, password and role (and reactivates it)."""
        usuario = usuario.strip().lower()
        if not USUARIO_VALIDO.match(usuario):
            raise ErrorPedido("El usuario debe tener de 3 a 40 caracteres: letras minúsculas, números, punto, guion.")
        if not nombre.strip():
            raise ErrorPedido("Indica el nombre que verá el cliente.")
        if len(clave) < CLAVE_MINIMA:
            raise ErrorPedido(f"La clave debe tener al menos {CLAVE_MINIMA} caracteres.")
        self._validar_rol(rol)
        operador = Operador(usuario, nombre.strip(), hashear_clave(clave), activo=True, rol=rol)
        self.operadores.guardar(operador)
        self._auditar_cuenta("crear", operador)
        return operador

    def cambiar_rol(self, usuario: str, rol: str) -> Operador:
        self._validar_rol(rol)
        operador = self._cuenta(usuario)
        operador.rol = rol  # re-read on every request: applies from the next one, without closing the session
        self.operadores.guardar(operador)
        self._auditar_cuenta("cambiar_rol", operador)
        return operador

    def desactivar(self, usuario: str) -> Operador:
        operador = self._cuenta(usuario)
        operador.activo = False
        self.operadores.guardar(operador)
        self._auditar_cuenta("desactivar", operador)
        return operador

    def _cuenta(self, usuario: str) -> Operador:
        operador = self.operadores.obtener(usuario.strip().lower())
        if not operador:
            raise ErrorPedido("No existe ese usuario.")
        return operador

    @staticmethod
    def _validar_rol(rol: str) -> None:
        if rol not in ROLES:
            raise ErrorPedido(f"Rol desconocido. Opciones: {', '.join(ROLES)}.")

    def _auditar_cuenta(self, accion: str, operador: Operador) -> None:
        self.auditoria.registrar(EventoAuditoria(
            "cuenta", {"accion": accion, "usuario": operador.usuario, "rol": operador.rol, "activo": operador.activo}
        ))

    # --- sessions --------------------------------------------------------
    def iniciar_sesion(self, usuario: str, clave: str) -> tuple[str, Operador]:
        usuario = usuario.strip().lower()
        self._revisar_bloqueo(usuario)
        operador = self.operadores.obtener(usuario)
        clave_ok = verificar_clave(clave, operador.hash_clave if operador else _HASH_SEÑUELO)
        if not (operador and operador.activo and clave_ok):
            self._contar_fallo(usuario)
            self.auditoria.registrar(EventoAuditoria("acceso_fallido", {"usuario": usuario[:40]}))
            raise NoAutenticado("Usuario o clave incorrectos.")
        with self._lock:
            self._fallos.pop(usuario, None)
        self.auditoria.registrar(EventoAuditoria("acceso", {"usuario": usuario, "operador": operador.nombre}))
        return self._firmar(operador), operador

    def validar(self, token: str | None) -> Operador:
        if not token or token.count(".") != 1:
            raise NoAutenticado("Inicia sesión para usar el panel.")
        datos_b64, firma = token.split(".")
        if not hmac.compare_digest(firma, self._firma(datos_b64)):
            raise NoAutenticado("La sesión no es válida. Inicia sesión de nuevo.")
        try:
            datos = json.loads(_desde_b64(datos_b64))
        except ValueError as e:
            raise NoAutenticado("La sesión no es válida. Inicia sesión de nuevo.") from e
        if datos["vence"] < ahora().timestamp():
            raise NoAutenticado("La sesión venció. Inicia sesión de nuevo.")
        operador = self.operadores.obtener(datos["usuario"])
        if not operador or not operador.activo or datos["huella"] != self._huella(operador):
            raise NoAutenticado("La sesión ya no es válida. Inicia sesión de nuevo.")
        return operador

    # --- internals -------------------------------------------------------
    def _firmar(self, operador: Operador) -> str:
        vence = (ahora() + self.duracion).timestamp()
        datos = {"usuario": operador.usuario, "vence": vence, "huella": self._huella(operador)}
        datos_b64 = _b64(json.dumps(datos, separators=(",", ":")).encode())
        return f"{datos_b64}.{self._firma(datos_b64)}"

    def _firma(self, datos_b64: str) -> str:
        return _b64(hmac.new(self._secreto, datos_b64.encode(), hashlib.sha256).digest())

    def _huella(self, operador: Operador) -> str:
        return hmac.new(self._secreto, operador.hash_clave.encode(), hashlib.sha256).hexdigest()[:16]

    def _revisar_bloqueo(self, usuario: str) -> None:
        with self._lock:
            _, hasta = self._fallos.get(usuario, (0, 0.0))
        if hasta > ahora().timestamp():
            raise DemasiadosIntentos("Demasiados intentos fallidos. Espera unos minutos e inténtalo de nuevo.")

    def _contar_fallo(self, usuario: str) -> None:
        with self._lock:
            fallos, _ = self._fallos.get(usuario, (0, 0.0))
            fallos += 1
            hasta = 0.0
            if fallos >= self.max_intentos:
                hasta = (ahora() + self.bloqueo).timestamp()
                fallos = 0  # once the lock ends, all attempts are available again
            if len(self._fallos) > 10_000:  # keeps made-up usernames from filling up memory
                self._fallos.clear()
            self._fallos[usuario] = (fallos, hasta)
