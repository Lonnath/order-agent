"""PostgreSQL repositories against a LOCAL test database (PRUEBAS_DATABASE_URL in .env).

If the variable is missing or the database does not respond, these tests are skipped.
"""
import os
from datetime import timedelta

import pytest

from app.adapters.llm.fake import LLMFalso
from app.concurrencia import ConflictoConcurrencia
from app.config import _cargar_env
from app.container import Persistencia, crear_servicios
from app.operacion.panel import hoy_colombia
from tests.conftest import SETTINGS_PRUEBA, pedido_listo

pytest.importorskip("psycopg")
from app.adapters.postgres import (  # noqa: E402
    ESQUEMA,
    AuditoriaPostgres,
    ConversacionesPostgres,
    OperadoresPostgres,
    aplicar_esquema,
    crear_pool,
)

_cargar_env(ESQUEMA.parents[1] / ".env")
URL = os.environ.get("PRUEBAS_DATABASE_URL", "")


@pytest.fixture(scope="module")
def pool():
    if not URL:
        pytest.skip("PRUEBAS_DATABASE_URL no configurada")
    try:
        p = crear_pool(URL)
        p.wait(timeout=3)
    except Exception as e:  # database down
        pytest.skip(f"PostgreSQL de pruebas no disponible: {e}")
    aplicar_esquema(p)
    yield p
    p.close()


@pytest.fixture
def repos(pool):
    with pool.connection() as cn:
        cn.execute("TRUNCATE conversaciones, pedidos, auditoria, operadores RESTART IDENTITY CASCADE")
    return Persistencia(ConversacionesPostgres(pool), AuditoriaPostgres(pool), OperadoresPostgres(pool))


@pytest.fixture
def servicios_pg(repos, pasarela, buscador):
    return crear_servicios(SETTINGS_PRUEBA, llm=LLMFalso(), buscador=buscador, pasarela=pasarela, persistencia=repos)


def test_flujo_completo_persistido(servicios_pg, repos):
    conversaciones = repos.conversaciones
    conv_id, pedido = pedido_listo(servicios_pg.agente)
    servicios_pg.pagos.simular(pedido["pago"]["referencia"], aprobado=True)
    manana = (hoy_colombia() + timedelta(days=1)).isoformat()
    servicios_pg.panel.agendar(pedido["id"], manana, "Tarde", "Jhon Pérez", "Laura")

    leida = conversaciones.obtener(conv_id)
    assert leida.pedido.estado.value == "agendado"
    assert leida.pedido.despacho.responsable == "Jhon Pérez"
    assert conversaciones.por_pedido(pedido["id"]).id == conv_id
    assert [p.id for _, p in servicios_pg.panel.pedidos("agendado")] == [pedido["id"]]

    tipos = {e.tipo for e in servicios_pg.panel.auditoria_de(pedido_id=pedido["id"])}
    assert {"herramienta", "pago", "estado_pedido", "aviso"} <= tipos


def test_concurrencia_optimista(servicios_pg, repos):
    conversaciones = repos.conversaciones
    conv, _ = servicios_pg.agente.iniciar("andres")
    a = conversaciones.obtener(conv.id)
    b = conversaciones.obtener(conv.id)
    a.asesor_id = "camila"
    conversaciones.guardar(a)
    b.asesor_id = "valentina"
    with pytest.raises(ConflictoConcurrencia):
        conversaciones.guardar(b)  # b was read before a saved
    assert conversaciones.obtener(conv.id).asesor_id == "camila"


def test_operadores_y_sesion_en_postgres(servicios_pg, repos):
    acceso = servicios_pg.acceso
    acceso.crear_operador("laura", "Laura", "clave-larga-de-prueba", "atencion")
    acceso.crear_operador("laura", "Laura Méndez", "otra-clave-larga", "logistica")  # reemplaza, no duplica
    assert [(o.usuario, o.nombre, o.rol) for o in repos.operadores.listar()] == [("laura", "Laura Méndez", "logistica")]

    token, _ = acceso.iniciar_sesion("laura", "otra-clave-larga")
    assert acceso.validar(token).nombre == "Laura Méndez"
    acceso.desactivar("laura")
    assert repos.operadores.obtener("laura").activo is False


def test_auditoria_filtra_por_pedido(servicios_pg, repos):
    auditoria = repos.auditoria
    conv_id, pedido = pedido_listo(servicios_pg.agente)
    eventos = auditoria.listar(pedido_id=pedido["id"])
    assert eventos and all(e.pedido_id == pedido["id"] for e in eventos)
    assert eventos[0].momento >= eventos[-1].momento  # newest first
    assert auditoria.listar(pedido_id="no-existe") == []
