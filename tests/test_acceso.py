"""Panel access: passwords, signed sessions, lockout after attempts and /api/panel protection."""
from datetime import timedelta

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.api.panel import COOKIE_SESION  # noqa: E402
from app.domain import models  # noqa: E402
from app.domain.models import ErrorPedido  # noqa: E402
from app.main import crear_app  # noqa: E402
from app.operacion.acceso import (  # noqa: E402
    DemasiadosIntentos,
    NoAutenticado,
    hashear_clave,
    verificar_clave,
)
from tests.conftest import SETTINGS_PRUEBA  # noqa: E402

CLAVE = "clave-larga-de-prueba"


@pytest.fixture
def acceso(servicios):
    servicios.acceso.crear_operador("laura", "Laura Méndez", CLAVE, "administrador")
    return servicios.acceso


@pytest.fixture
def cliente(servicios, acceso):
    return TestClient(crear_app(servicios=servicios, settings=SETTINGS_PRUEBA))


def entrar(cliente, usuario="laura", clave=CLAVE):
    return cliente.post("/api/panel/sesion", json={"usuario": usuario, "clave": clave})


# --- passwords -----------------------------------------------------------------
def test_la_clave_se_guarda_como_hash():
    h = hashear_clave("una clave cualquiera")
    assert "una clave" not in h and h.startswith("scrypt$")
    assert verificar_clave("una clave cualquiera", h)
    assert not verificar_clave("otra clave", h)
    assert hashear_clave("una clave cualquiera") != h  # different salt on each hash
    assert not verificar_clave("x", "formato-raro")


def test_reglas_de_las_cuentas(acceso):
    with pytest.raises(ErrorPedido, match="10 caracteres"):
        acceso.crear_operador("pedro", "Pedro", "corta", "atencion")
    with pytest.raises(ErrorPedido, match="usuario"):
        acceso.crear_operador("Pe dro!", "Pedro", CLAVE, "atencion")
    assert acceso.crear_operador("  PEDRO ", "Pedro", CLAVE, "atencion").usuario == "pedro"


# --- sessions ------------------------------------------------------------------
def test_sesion_valida_y_alterada(acceso):
    token, op = acceso.iniciar_sesion("Laura", CLAVE)  # the username is case-insensitive
    assert acceso.validar(token).nombre == "Laura Méndez"

    datos, firma = token.split(".")
    with pytest.raises(NoAutenticado):
        acceso.validar(datos + "x." + firma)  # tampered data → the signature no longer matches
    with pytest.raises(NoAutenticado):
        acceso.validar(None)


def test_sesion_vence(acceso, monkeypatch):
    token, _ = acceso.iniciar_sesion("laura", CLAVE)
    mas_tarde = models.ahora() + timedelta(hours=13)
    monkeypatch.setattr("app.operacion.acceso.ahora", lambda: mas_tarde)
    with pytest.raises(NoAutenticado, match="venció"):
        acceso.validar(token)


def test_cambiar_clave_o_desactivar_cierra_sesiones(acceso):
    token, _ = acceso.iniciar_sesion("laura", CLAVE)
    acceso.crear_operador("laura", "Laura Méndez", "otra-clave-nueva", "administrador")
    with pytest.raises(NoAutenticado):
        acceso.validar(token)

    token, _ = acceso.iniciar_sesion("laura", "otra-clave-nueva")
    acceso.desactivar("laura")
    with pytest.raises(NoAutenticado):
        acceso.validar(token)
    with pytest.raises(NoAutenticado):
        acceso.iniciar_sesion("laura", "otra-clave-nueva")


def test_bloqueo_por_intentos_fallidos(acceso, monkeypatch):
    for _ in range(acceso.max_intentos):
        with pytest.raises(NoAutenticado):
            acceso.iniciar_sesion("laura", "equivocada")
    with pytest.raises(DemasiadosIntentos):
        acceso.iniciar_sesion("laura", CLAVE)  # not even with the right password while the lock lasts

    despues = models.ahora() + acceso.bloqueo + timedelta(seconds=1)
    monkeypatch.setattr("app.operacion.acceso.ahora", lambda: despues)
    assert acceso.iniciar_sesion("laura", CLAVE)[1].usuario == "laura"


def test_accesos_quedan_en_auditoria(acceso, servicios):
    with pytest.raises(NoAutenticado):
        acceso.iniciar_sesion("laura", "equivocada")
    acceso.iniciar_sesion("laura", CLAVE)
    tipos = [e.tipo for e in servicios.panel.auditoria_de()]
    assert tipos[:2] == ["acceso", "acceso_fallido"]
    assert all(CLAVE not in str(e.detalle) for e in servicios.panel.auditoria_de())


# --- API -----------------------------------------------------------------------
def test_panel_exige_sesion(cliente):
    for metodo, ruta in [("GET", "/api/panel/resumen"), ("GET", "/api/panel/pedidos"),
                         ("GET", "/api/panel/conversaciones"), ("POST", "/api/panel/pedidos/x/entregar"),
                         ("POST", "/api/panel/conversaciones/x/tomar"), ("GET", "/api/panel/sesion")]:
        assert cliente.request(metodo, ruta).status_code == 401, ruta
    # public stays public
    assert cliente.get("/panel").status_code == 200
    assert cliente.get("/api/salud").status_code == 200


def test_iniciar_y_cerrar_sesion_por_api(cliente):
    assert entrar(cliente, clave="equivocada").status_code == 401
    r = entrar(cliente)
    assert r.status_code == 200 and r.json()["nombre"] == "Laura Méndez" and r.json()["rol"] == "administrador"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/api/panel" in cookie

    assert cliente.get("/api/panel/sesion").json()["nombre"] == "Laura Méndez"
    assert cliente.get("/api/panel/resumen").status_code == 200

    assert cliente.delete("/api/panel/sesion").status_code == 204
    assert cliente.get("/api/panel/resumen").status_code == 401


def test_cookie_falsificada(cliente):
    cliente.cookies.set(COOKIE_SESION, "eyJ1c3VhcmlvIjoibGF1cmEifQ.firma-inventada", path="/api/panel")
    assert cliente.get("/api/panel/resumen").status_code == 401


def test_bloqueo_responde_429(cliente, acceso):
    for _ in range(acceso.max_intentos):
        entrar(cliente, clave="equivocada")
    assert entrar(cliente).status_code == 429


def test_peticion_desde_otro_origen_se_rechaza(cliente):
    entrar(cliente)
    r = cliente.post("/api/panel/pedidos/x/entregar", headers={"origin": "https://sitio-malicioso.example"})
    assert r.status_code == 403
    r = cliente.post("/api/panel/pedidos/x/entregar", headers={"origin": "http://testserver"})
    assert r.status_code == 404  # same origin: passes the check and reaches the use case
