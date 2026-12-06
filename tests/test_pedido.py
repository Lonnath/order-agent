import pytest

from app.domain.models import Entrega, ErrorPedido, EstadoPedido, Pedido, Producto, TipoEntrega

CAMISETA = Producto("P001", "Camiseta básica", 35000, stock=5)


def test_agregar_acumula_y_calcula_total():
    p = Pedido()
    p.agregar(CAMISETA, 2)
    p.agregar(CAMISETA, 1)
    assert p.lineas[0].cantidad == 3
    assert p.total == 105000


def test_no_supera_stock():
    p = Pedido()
    with pytest.raises(ErrorPedido):
        p.agregar(CAMISETA, 6)


def test_confirmar_exige_datos_completos():
    p = Pedido()
    p.agregar(CAMISETA, 1)
    with pytest.raises(ErrorPedido, match="nombre del cliente"):
        p.confirmar()
    p.definir_cliente("ana gómez", "322 000 0000")
    p.definir_entrega(Entrega(TipoEntrega.LOCAL, "Calle 10 # 5-20", "Cúcuta"))
    p.confirmar()
    assert p.estado == EstadoPedido.PENDIENTE_PAGO


def test_pedido_confirmado_no_se_modifica():
    p = Pedido()
    p.agregar(CAMISETA, 1)
    p.definir_cliente("Ana", "3220000000")
    p.definir_entrega(Entrega(TipoEntrega.LOCAL, "Calle 1", "Cúcuta"))
    p.confirmar()
    with pytest.raises(ErrorPedido):
        p.agregar(CAMISETA, 1)
