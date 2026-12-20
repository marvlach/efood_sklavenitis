import json
from pathlib import Path

import httpx
import pytest

from efood_sklavenitis.client import BASE_URL, EfoodAuthError, EfoodClient
from efood_sklavenitis.config import Settings
from efood_sklavenitis import server
from efood_sklavenitis.models import CartChange, Product
from efood_sklavenitis.server import State

FIXTURES = Path(__file__).parent / "fixtures"
VALIDATE = json.loads((FIXTURES / "validate.json").read_text(encoding="utf-8"))
AUTH_ERROR = {"status": "error", "error_code": "authentication_error", "message": "x", "data": {}}
OK_EMPTY = {"status": "ok", "error_code": "success", "data": {}}
SHOP_URL = "https://www.e-food.gr/delivery/some-area/sklavenitis?user_address=1"


def make_client(handler) -> EfoodClient:
    settings = Settings(
        shop_id=2638010, session_id="test-session", shop_url=SHOP_URL, _env_file=None
    )
    http = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(handler))
    return EfoodClient(settings, http=http)


async def test_validate_parses_efood_pricing():
    client = make_client(lambda req: httpx.Response(200, json=VALIDATE))
    v = await client.validate([])
    [item] = v.items
    assert (item.code, item.quantity, item.total) == ("IT_000000001449", 2, 4.4)
    assert [f.tag for f in v.fees] == ["bags"]
    assert not v.fees[0].title.endswith(">")  # the web UI's link arrow is stripped
    assert (v.products_total, v.cart_total) == (4.4, 4.5)
    assert v.messages and v.removed == []


async def test_auth_error_arrives_as_http_200():
    client = make_client(lambda req: httpx.Response(200, json=AUTH_ERROR))
    with pytest.raises(EfoodAuthError):
        await client.delete_cart()


CART_ONE_ITEM = {
    "status": "ok",
    "error_code": "success",
    "data": {"carts": [{"items": [i for i in VALIDATE["data"]["items"] if i["type"] == "product"]}]},
}
CART_EMPTY = {"status": "ok", "error_code": "success", "data": {"carts": []}}


@pytest.fixture
def efood(monkeypatch):
    """Swap the server's state for one talking to a fake efood; returns the request log."""
    calls: list[tuple[str, dict]] = []
    saved = {"cart": CART_EMPTY}

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content or b"{}")
        calls.append((req.url.path, body))
        if req.url.path == "/v4/order/validate":
            saved["cart"] = CART_ONE_ITEM
            return httpx.Response(200, json=VALIDATE)
        if req.url.path == "/v3/carts":
            return httpx.Response(200, json=saved["cart"])
        if req.url.path == "/v3/carts/delete":
            saved["cart"] = CART_EMPTY
        return httpx.Response(200, json=OK_EMPTY)

    state = State()
    state._client = make_client(handler)
    state._settings = state._client.settings  # never read the real .env
    state.remember([Product(code="IT_000000001449", name="x", price=2.2, original_price=2.2, max_quantity=15)])
    monkeypatch.setattr(server, "state", state)
    return calls


async def test_first_change_deletes_old_cart_then_builds_on_saved_one(efood):
    await server.update_cart([CartChange(product_code="IT_000000001449", quantity=2)])
    await server.update_cart([CartChange(product_code="IT_000000001449", quantity=3)])
    assert [path for path, _ in efood] == [
        "/v3/carts/delete",  # first change of the session: start from empty, no read needed
        "/v4/order/validate",
        "/v3/carts",  # later changes build on efood's saved cart
        "/v4/order/validate",
    ]
    assert efood[0][1] == {"shop_id": 2638010}
    first, second = efood[1][1], efood[3][1]
    assert first["restaurant_id"] == 2638010
    assert [(p["product_id"], p["quantity"]) for p in second["products"]] == [("IT_000000001449", 3)]
    assert second["products"][0]["uuid"] == VALIDATE["data"]["items"][0]["attributes"]["uuid"]


async def test_removing_last_item_deletes_instead_of_validating(efood):
    await server.update_cart([CartChange(product_code="IT_000000001449", quantity=2)])
    result = await server.update_cart([CartChange(product_code="IT_000000001449", quantity=0)])
    assert result["items"] == []
    assert efood[-1][0] == "/v3/carts/delete"


async def test_open_checkout_opens_shop_page(efood, monkeypatch):
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", lambda url, new=0: opened.append(url) or True)
    assert await server.open_checkout() == {"opened": SHOP_URL}
    assert opened == [SHOP_URL]


@pytest.mark.parametrize(
    "url", ["https://www.e-food.gr/delivery/some-area/masoutis", "https://evil.example/sklavenitis"]
)
def test_shop_url_must_be_sklavenitis_on_efood(url):
    with pytest.raises(ValueError):
        Settings(shop_id=1, session_id="x", shop_url=url, _env_file=None)
