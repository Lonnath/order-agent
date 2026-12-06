import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import crear_app  # noqa: E402
from tests.conftest import SETTINGS_PRUEBA  # noqa: E402


@pytest.fixture
def cliente(servicios):
    return TestClient(crear_app(servicios=servicios, settings=SETTINGS_PRUEBA))


@pytest.fixture
def equipo(cliente, servicios):
    """HTTP client logged into the panel as Laura (administrator)."""
    servicios.acceso.crear_operador("laura", "Laura", "clave-larga-de-prueba", "administrador")
    assert cliente.post("/api/panel/sesion", json={"usuario": "laura", "clave": "clave-larga-de-prueba"}).status_code == 200
    return cliente


def test_salud_reporta_adaptadores_falsos(cliente):
    assert cliente.get("/api/salud").json()["llm"] == "fake"


def test_conversacion_por_api(cliente):
    asesores = cliente.get("/api/asesores").json()
    assert {a["id"] for a in asesores} == {"valentina", "andres", "camila"}

    conv = cliente.post("/api/conversaciones", json={"asesor_id": "valentina"}).json()
    r = cliente.post(f"/api/conversaciones/{conv['id']}/mensajes", json={"texto": "Quiero 2 camisetas"}).json()
    assert r["pedido"]["total"] == 70000

    assert cliente.put(f"/api/conversaciones/{conv['id']}/asesor", json={"asesor_id": "andres"}).status_code == 200
    r = cliente.post(f"/api/conversaciones/{conv['id']}/mensajes", json={"texto": "Quiero un termo"}).json()
    assert r["asesor_id"] == "andres"


def test_asesor_inexistente(cliente):
    assert cliente.post("/api/conversaciones", json={"asesor_id": "nadie"}).status_code == 404


def test_interfaz_se_sirve(cliente):
    r = cliente.get("/")
    assert r.status_code == 200 and "Agente de pedidos" in r.text
    assert cliente.get("/panel").status_code == 200
    assert cliente.get("/pagar/abc-123").status_code == 200


def _pedido_confirmado(cliente) -> tuple[str, dict]:
    conv = cliente.post("/api/conversaciones", json={"asesor_id": "camila"}).json()
    for texto in ["Quiero un termo", "Me llamo Ana Gómez, mi teléfono es 3220000000",
                  "Mi dirección es Calle 1 # 2-3, Cúcuta", "Confirmo"]:
        r = cliente.post(f"/api/conversaciones/{conv['id']}/mensajes", json={"texto": texto}).json()
    assert r["pedido"]["estado"] == "pendiente_pago"
    return conv["id"], r


def test_pago_simulado_y_sincronizacion_del_chat(cliente):
    conv_id, r = _pedido_confirmado(cliente)
    ref = r["pedido"]["pago"]["referencia"]

    info = cliente.get(f"/api/simulador/pagos/{ref}").json()
    assert info["monto"] == 42000 and info["estado_pago"] == "pendiente"

    pago = cliente.post(f"/api/simulador/pagos/{ref}", json={"aprobado": True})
    assert pago.status_code == 200 and pago.json()["estado_pedido"] == "pagado"

    # the chat only receives what is new since the last message it displayed
    nuevos = cliente.get(f"/api/conversaciones/{conv_id}", params={"desde": r["ultimo_n"] + 1}).json()
    assert [m["autor"] for m in nuevos["mensajes"]] == ["sistema"]
    assert nuevos["pedido"]["estado"] == "pagado"

    # link already used
    assert cliente.post(f"/api/simulador/pagos/{ref}", json={"aprobado": True}).status_code == 409


def test_webhook_con_firma_invalida_responde_401(cliente):
    r = cliente.post("/api/pagos/webhook", content=b'{"datos":{"transaccion_id":"X"}}',
                     headers={"x-firma-pasarela": "mala"})
    assert r.status_code == 401


def test_webhook_firmado_se_acepta(cliente, pasarela):
    _, r = _pedido_confirmado(cliente)
    cuerpo, cabeceras = pasarela.simular_pago(r["pedido"]["pago"]["referencia"], 42000, True)
    resp = cliente.post("/api/pagos/webhook", content=cuerpo, headers=cabeceras)
    assert resp.status_code == 200 and resp.json()["aplicado"] is True


def test_panel_por_api(equipo):
    from datetime import timedelta

    from app.operacion.panel import hoy_colombia

    cliente = equipo
    conv_id, r = _pedido_confirmado(cliente)
    pid, ref = r["pedido"]["id"], r["pedido"]["pago"]["referencia"]
    cliente.post(f"/api/simulador/pagos/{ref}", json={"aprobado": True})

    filas = cliente.get("/api/panel/pedidos", params={"estado": "pagado"}).json()
    assert [f["id"] for f in filas] == [pid]

    manana = (hoy_colombia() + timedelta(days=1)).isoformat()
    # "operador" in the body is ignored: who acts comes from the session
    datos = {"fecha": manana, "franja": "Tarde", "responsable": "Jhon Pérez", "operador": "Impostor"}
    det = cliente.post(f"/api/panel/pedidos/{pid}/agendar", json=datos).json()
    assert det["estado"] == "agendado" and det["despacho"]["responsable"] == "Jhon Pérez"
    evento = next(e for e in det["auditoria"] if e["tipo"] == "estado_pedido")
    assert evento["detalle"]["operador"] == "Laura"

    # invalid transition → 409 with a readable message
    r409 = cliente.post(f"/api/panel/pedidos/{pid}/entregar")
    assert r409.status_code == 409
    assert r409.json()["detail"] == "No se puede pasar de 'agendado' a 'entregado'."

    assert cliente.get("/api/panel/resumen").json()["pedidos_por_estado"] == {"agendado": 1}
    assert cliente.get("/api/panel/pedidos/no-existe").status_code == 404


def test_panel_conversaciones_por_api(equipo):
    cliente = equipo
    conv = cliente.post("/api/conversaciones", json={"asesor_id": "valentina"}).json()
    cliente.post(f"/api/conversaciones/{conv['id']}/mensajes", json={"texto": "Quiero un reembolso"})

    escaladas = cliente.get("/api/panel/conversaciones", params={"estado": "escalada"}).json()
    assert [c["id"] for c in escaladas] == [conv["id"]]
    assert escaladas[0]["ventana_abierta"] is True

    r = cliente.post(f"/api/panel/conversaciones/{conv['id']}/responder", json={"texto": "Hola, te ayudo"})
    assert r.json()["estado"] == "humano" and r.json()["operador"] == "Laura"
    assert r.json()["mensajes"][-1] | {"n": 0} == {"n": 0, "role": "assistant", "content": "Hola, te ayudo", "autor": "humano"}
