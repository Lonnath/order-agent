"""Panel account administration from the terminal.

    python -m app.cli operadores                                        # list
    python -m app.cli crear-operador laura "Laura" --rol administrador  # prompts for the password (never on the command line)
    python -m app.cli cambiar-rol laura logistica
    python -m app.cli desactivar-operador laura

Roles: administrador (everything), logistica (deliveries), atencion (conversations and cancelling unpaid orders).
Uses the same persistence as the app (.env): PostgreSQL or the local file app/data/operadores.local.json.
"""
from __future__ import annotations

import argparse
import getpass
import sys

from app.config import Settings
from app.container import crear_persistencia
from app.domain.models import ErrorPedido
from app.operacion.acceso import CLAVE_MINIMA, ROLES, ServicioAcceso


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli", description="Cuentas del panel del equipo")
    sub = p.add_subparsers(dest="comando", required=True)
    sub.add_parser("operadores", help="lista las cuentas")
    crear = sub.add_parser("crear-operador", help="crea una cuenta o le cambia la clave")
    crear.add_argument("usuario")
    crear.add_argument("nombre", help="nombre que verá el cliente y quedará en la auditoría")
    crear.add_argument("--rol", required=True, choices=list(ROLES))
    rol = sub.add_parser("cambiar-rol", help="cambia el rol (aplica desde la siguiente petición)")
    rol.add_argument("usuario")
    rol.add_argument("rol", choices=list(ROLES))
    desactivar = sub.add_parser("desactivar-operador", help="quita el acceso (cierra sus sesiones)")
    desactivar.add_argument("usuario")
    args = p.parse_args(argv)

    persistencia = crear_persistencia(Settings.desde_entorno())
    # the secret does not matter here: the terminal does not sign sessions
    acceso = ServicioAcceso(persistencia.operadores, persistencia.auditoria, secreto="cli")

    try:
        if args.comando == "operadores":
            cuentas = persistencia.operadores.listar()
            for o in cuentas:
                print(f"{o.usuario:<20} {o.nombre:<30} {o.rol:<14} {'activo' if o.activo else 'desactivado'}")
            if not cuentas:
                print("No hay cuentas. Crea una con: python -m app.cli crear-operador <usuario> <nombre> --rol <rol>")
        elif args.comando == "crear-operador":
            clave = getpass.getpass(f"Clave (mínimo {CLAVE_MINIMA} caracteres): ")
            if clave != getpass.getpass("Repite la clave: "):
                print("Las claves no coinciden.", file=sys.stderr)
                return 1
            o = acceso.crear_operador(args.usuario, args.nombre, clave, args.rol)
            print(f"Cuenta lista: {o.usuario} ({o.nombre}, {o.rol}).")
        elif args.comando == "cambiar-rol":
            o = acceso.cambiar_rol(args.usuario, args.rol)
            print(f"{o.usuario} ahora es {o.rol}.")
        elif args.comando == "desactivar-operador":
            o = acceso.desactivar(args.usuario)
            print(f"Cuenta desactivada: {o.usuario}.")
    except ErrorPedido as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
