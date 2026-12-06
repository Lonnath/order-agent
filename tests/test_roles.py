"""Panel roles: each account can only do what its role allows (the server decides)."""
from datetime import timedelta

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.domain.models import ErrorPedido  # noqa: E402
from app.main import crear_app  # noqa: E402
from app.operacion.acceso import ROLES, Permiso, SinPermiso  # noqa: E402
from app.operacion.panel import hoy_colombia  # noqa: E402
from tests.conftest import SETTINGS_PRUEBA, pedido_listo  # noqa: E402

CLAVE = "clave-larga-de-prueba"
MANANA = (hoy_colombia() + timedelta(days=1)).isoformat()


@pytest.fixture
def app(servicios):
    for usuario, rol in [("ana", "administrador"), ("luis", "logistica"), ("marta", "atencion")]:
        servicios.acceso.crear_operador(usuario, usuario.title(), CLAVE, rol)
    return crear_app(servicios=servicios, settings=SETTINGS_PRUEBA)


def sesion(app, usuario):
    c = TestClient(app)
    assert c.post("/api/panel/sesion", json={"usuario": usuario, "clave": CLAVE}).status_code == 200
    return c


def pagado(servicios):
    conv_id, pedido = pedido_listo(servicios.agente)
    servicios.pagos.simular(pedido["pago"]["referencia"], aprobado=True)
    return conv_id, pedido["id"]


def escalada(servicios):
    conv, _ = servicios.agente.iniciar("valentina")
    servicios.agente.responder(conv.id, "Quiero hacer un reclamo")
    return conv.id


def test_matriz_de_roles():
    assert ROLES["administrador"] == frozenset(Permiso)
    assert Permiso.ENTREGAS in ROLES["logistica"] and Permiso.CONVERSACIONES not in ROLES["logistica"]
    assert Permiso.CONVERSACIONES in ROLES["atencion"] and Permiso.ENTREGAS not in ROLES["atencion"]
    assert all(Permiso.VER in permisos for permisos in ROLES.values())
    assert Permiso.CANCELAR_PAGADOS not in ROLES["logistica"] | ROLES["atencion"]


def test_la_sesion_informa_rol_y_permisos(app):
    yo = sesion(app, "luis").get("/api/panel/sesion").json()
    assert yo["rol"] == "logistica" and yo["permisos"] == ["entregas", "ver"]


def test_todos_pueden_ver(app, servicios):
    pagado(servicios)
    for usuario in ["ana", "luis", "marta"]:
        c = sesion(app, usuario)
        assert c.get("/api/panel/pedidos").status_code == 200
        assert c.get("/api/panel/conversaciones").status_code == 200


def test_logistica_entrega_pero_no_atiende_conversaciones(app, servicios):
    _, pid = pagado(servicios)
    conv_id = escalada(servicios)
    c = sesion(app, "luis")

    r = c.post(f"/api/panel/pedidos/{pid}/agendar", json={"fecha": MANANA, "franja": "Tarde", "responsable": "Jhon Pérez"})
    assert r.status_code == 200 and r.json()["estado"] == "agendado"

    for accion in ["tomar", "devolver"]:
        assert c.post(f"/api/panel/conversaciones/{conv_id}/{accion}").status_code == 403
    r = c.post(f"/api/panel/conversaciones/{conv_id}/responder", json={"texto": "Hola"})
    assert r.status_code == 403 and "logistica" in r.json()["detail"]
    assert c.post(f"/api/panel/pedidos/{pid}/cancelar", json={"motivo": "x"}).status_code == 403
    assert servicios.panel.conversacion(conv_id).estado.value == "escalada"  # nothing changed


def test_atencion_responde_pero_no_mueve_entregas(app, servicios):
    _, pid = pagado(servicios)
    conv_id = escalada(servicios)
    c = sesion(app, "marta")

    r = c.post(f"/api/panel/conversaciones/{conv_id}/responder", json={"texto": "Hola, soy Marta"})
    assert r.status_code == 200 and r.json()["operador"] == "Marta"

    r = c.post(f"/api/panel/pedidos/{pid}/agendar", json={"fecha": MANANA, "franja": "Tarde", "responsable": "Jhon Pérez"})
    assert r.status_code == 403
    assert servicios.panel.pedido(pid)[1].estado.value == "pagado"


def test_atencion_cancela_sin_pagar_pero_no_pagados(app, servicios):
    _, sin_pagar = pedido_listo(servicios.agente)
    _, pid_pagado = pagado(servicios)
    c = sesion(app, "marta")

    r = c.post(f"/api/panel/pedidos/{sin_pagar['id']}/cancelar", json={"motivo": "Cliente desistió"})
    assert r.json()["estado"] == "cancelado"

    r = c.post(f"/api/panel/pedidos/{pid_pagado}/cancelar", json={"motivo": "Sin stock"})
    assert r.status_code == 403 and "reembolso" in r.json()["detail"]
    assert servicios.panel.pedido(pid_pagado)[1].estado.value == "pagado"
    # the rejection leaves no trace of a state change or a notice to the customer
    assert not any(e.tipo == "estado_pedido" and e.detalle.get("accion") == "cancelar"
                   for e in servicios.panel.auditoria_de(pedido_id=pid_pagado))


def test_administrador_cancela_pagados(app, servicios):
    _, pid = pagado(servicios)
    r = sesion(app, "ana").post(f"/api/panel/pedidos/{pid}/cancelar", json={"motivo": "Sin stock"})
    assert r.status_code == 200 and r.json()["estado"] == "cancelado"


def test_cambiar_rol_aplica_sin_cerrar_sesion(app, servicios):
    _, pid = pagado(servicios)
    c = sesion(app, "marta")
    datos = {"fecha": MANANA, "franja": "Tarde", "responsable": "Jhon Pérez"}
    assert c.post(f"/api/panel/pedidos/{pid}/agendar", json=datos).status_code == 403

    servicios.acceso.cambiar_rol("marta", "logistica")
    assert c.post(f"/api/panel/pedidos/{pid}/agendar", json=datos).status_code == 200
    assert any(e.tipo == "cuenta" and e.detalle["accion"] == "cambiar_rol" for e in servicios.panel.auditoria_de())


def test_rol_desconocido(servicios):
    with pytest.raises(ErrorPedido, match="Rol desconocido"):
        servicios.acceso.crear_operador("pepe", "Pepe", CLAVE, "superusuario")
    with pytest.raises(ErrorPedido, match="Rol desconocido"):
        servicios.acceso.cambiar_rol("pepe", "jefe")


def test_servicio_rechaza_cancelar_pagado_sin_permiso(servicios):
    _, pid = pagado(servicios)
    with pytest.raises(SinPermiso):
        servicios.panel.cancelar(pid, "Sin stock", "Marta", permitir_pagados=False)
