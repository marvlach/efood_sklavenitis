import pytest
from mcp.server.mcpserver.exceptions import ToolError

from efood_sklavenitis.models import CartChange, CartItem, Product
from efood_sklavenitis.server import apply_cart_changes


def product(code="IT_A", price=2.5, available=True, max_quantity=15):
    return Product(
        code=code, name=f"Product {code}", price=price, original_price=price,
        available=available, max_quantity=max_quantity,
    )


def item(code="IT_A", quantity=1, total=2.5, uuid="u-1"):
    return CartItem(uuid=uuid, code=code, name=f"Product {code}", quantity=quantity, total=total, full_total=total)


def change(code, quantity):
    return CartChange(product_code=code, quantity=quantity)


def test_add_new_and_keep_untouched_lines():
    cart = [item("IT_A")]
    result = apply_cart_changes(cart, [change("IT_B", 2)], {"IT_B": product("IT_B", price=1.1)})
    assert [(i.code, i.quantity, i.total) for i in result] == [("IT_A", 1, 2.5), ("IT_B", 2, 2.2)]


def test_quantity_change_keeps_uuid():
    [line] = apply_cart_changes([item("IT_A", uuid="keep-me")], [change("IT_A", 3)], {"IT_A": product()})
    assert (line.uuid, line.quantity, line.total) == ("keep-me", 3, 7.5)


def test_change_line_not_searched_this_session_uses_cart_price():
    [line] = apply_cart_changes([item("IT_A", quantity=2, total=5.0)], [change("IT_A", 3)], {})
    assert line.total == 7.5


def test_zero_removes():
    assert apply_cart_changes([item("IT_A")], [change("IT_A", 0)], {}) == []


def test_rejects_unknown_unavailable_and_over_max():
    with pytest.raises(ToolError, match="Unknown product"):
        apply_cart_changes([], [change("IT_X", 1)], {})
    with pytest.raises(ToolError, match="not available"):
        apply_cart_changes([], [change("IT_A", 1)], {"IT_A": product(available=False)})
    with pytest.raises(ToolError, match="max quantity"):
        apply_cart_changes([], [change("IT_A", 3)], {"IT_A": product(max_quantity=2)})


def test_negative_quantity_rejected_by_model():
    with pytest.raises(ValueError):
        change("IT_A", -1)


def test_product_from_api_trims_fields():
    item_json = {
        "code": "IT_000000000401",
        "name": "Παρμεζάνα PARMAREGGIO Reggiano 150gr",
        "size_info": "150gr",
        "price": 4.85,
        "original_price": 5.2,
        "is_available": True,
        "max_item_count": 15,
    }
    p = Product.from_api(item_json)
    assert p.summary()["original_price"] == 5.2
    assert "original_price" not in Product.from_api({**item_json, "original_price": 4.85}).summary()
