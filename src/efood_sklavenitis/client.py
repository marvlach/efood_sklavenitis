"""HTTP client for the efood web API (api.e-food.gr), mimicking the www.e-food.gr frontend."""

import uuid
from typing import Any

import httpx

from .config import Settings
from .models import CartItem, CartValidation, Category, Product, cart_items

BASE_URL = "https://api.e-food.gr"

# Headers the web frontend sends. x-core-version tracks the frontend release and may need bumping.
DEFAULT_HEADERS = {
    "accept": "application/json, text/plain, */*",
    "accept-language": "el",
    "origin": "https://www.e-food.gr",
    "referer": "https://www.e-food.gr/",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    ),
    "x-core-platform": "web",
    "x-core-version": "2.124.2",
}

# Special category_slug that returns the whole category tree without items.
CATEGORIES_ONLY = "categories-only"


class EfoodError(RuntimeError):
    pass


class EfoodAuthError(EfoodError):
    pass


class EfoodClient:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None):
        self.settings = settings
        headers = {**DEFAULT_HEADERS, "x-core-session-id": settings.session_id.get_secret_value()}
        self._http = http or httpx.AsyncClient(base_url=BASE_URL, headers=headers, timeout=30)
        # The frontend sends one request_id per browsing session.
        self._request_id = str(uuid.uuid4())

    async def aclose(self) -> None:
        await self._http.aclose()

    @staticmethod
    def _data(path: str, resp: httpx.Response) -> Any:
        resp.raise_for_status()
        body = resp.json()
        # Errors, auth ones included, come back as HTTP 200 with status "error".
        if body.get("status") != "ok":
            code, msg = body.get("error_code"), body.get("message")
            if code == "authentication_error":
                raise EfoodAuthError(f"{path}: not logged in ({msg}); EFOOD_SESSION_ID is missing or expired")
            raise EfoodError(f"{path}: {code}: {msg}")
        return body["data"]

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        return self._data(path, await self._http.get(path, params=params))

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        return self._data(path, await self._http.post(path, json=payload))

    async def _catalog(self, category_slug: str) -> list[dict[str, Any]]:
        data = await self._get(
            "/v3/shops/catalog",
            {
                "shop_id": self.settings.shop_id,
                "version": 3,
                "category_slug": category_slug,
                "request_id": self._request_id,
            },
        )
        return data["menu"]["categories"]

    async def category_tree(self) -> list[Category]:
        """All verticals with their subcategories (no products)."""
        return [Category.from_api(c) for c in await self._catalog(CATEGORIES_ONLY)]

    async def category_products(self, category_slug: str) -> list[Product]:
        """Products of a vertical or subcategory.

        The API always returns the full tree; only the requested category's
        branch has its `items` filled in (on the vertical itself, or on its
        subcategories), so collect every item found anywhere.
        """
        products: list[Product] = []

        def walk(cats: list[dict[str, Any]]) -> None:
            for c in cats:
                products.extend(Product.from_api(i) for i in c.get("items") or [])
                walk(c.get("categories") or [])

        walk(await self._catalog(category_slug))
        return products

    async def search(self, terms: str) -> list[Product]:
        """The shop's search bar. Accepts Greek or Greeklish."""
        data = await self._get(
            "/v4/searchx/shop",
            {
                "shop_id": self.settings.shop_id,
                "terms": terms,
                "scope": "manual",
            },
        )
        return [Product.from_api(i) for i in data.get("results") or []]

    # --- cart (server-side, per user and shop; needs the session) ---

    async def get_cart(self) -> list[CartItem]:
        """The user's saved cart for this shop."""
        data = await self._post("/v3/carts", {"shop_id": self.settings.shop_id})
        carts = data.get("carts") or []
        return cart_items(carts[0].get("items") or []) if carts else []

    async def delete_cart(self) -> None:
        """Empty the user's saved cart for this shop."""
        await self._post("/v3/carts/delete", {"shop_id": self.settings.shop_id})

    async def validate(self, items: list[CartItem]) -> CartValidation:
        """Save the whole cart on efood and return efood's pricing of it.

        The list *replaces* the saved cart (lines left out are removed), but an
        empty list leaves it unchanged: empty the cart with delete_cart instead.
        The frontend calls this on every cart change, with the complete list.
        """
        payload = {
            "products": [i.to_api() for i in items],
            "restaurant_id": self.settings.shop_id,
            "coupons": [],
            "discount": [],
            "payment_method": "credit_card",
            "payment_token": "",
            "csr": None,
            "attributes": [],
            "step": "shop_profile",
            "is_first_checkout_entry": False,
        }
        return CartValidation.from_api(await self._post("/v4/order/validate", payload))
