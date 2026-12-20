"""Compact views of efood catalog objects, trimmed to what the LLM needs to pick products."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Product(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str  # e.g. "IT_000000000401"; sent as `product_id` to /v4/order/validate
    name: str
    size: str = ""
    price: float  # current (possibly discounted) unit price in EUR
    original_price: float
    unit_price: str = ""  # human-readable per-kg/lt price, e.g. "32,34€ από 34,67€ / kg"
    available: bool = True
    max_quantity: int = 0
    category_slug: str = ""

    @classmethod
    def from_api(cls, item: dict[str, Any]) -> "Product":
        price = float(item.get("price") or 0)
        return cls(
            code=item["code"],
            name=item.get("name") or item.get("title") or "",
            size=item.get("size_info") or "",
            price=price,
            original_price=float(item.get("original_price") or price),
            unit_price=item.get("metric_unit_description") or "",
            available=bool(item.get("is_available", True)) and not item.get("shortage", False),
            max_quantity=int(item.get("max_item_count") or 0),
            category_slug=item.get("category_slug") or "",
        )

    def summary(self) -> dict[str, Any]:
        exclude = set()
        if self.original_price <= self.price:
            exclude.add("original_price")  # only show when discounted
        if not self.category_slug:
            exclude.add("category_slug")  # search results leave it empty
        return self.model_dump(exclude=exclude)


class Category(BaseModel):
    model_config = ConfigDict(frozen=True)

    slug: str
    name: str
    item_count: int
    subcategories: tuple["Category", ...] = ()

    @classmethod
    def from_api(cls, c: dict[str, Any]) -> "Category":
        subs = tuple(cls.from_api(s) for s in c.get("categories") or [])
        count = int(c.get("item_count") or 0) or sum(s.item_count for s in subs)
        return cls(slug=c["category_slug"], name=c["name"], item_count=count, subcategories=subs)

    def summary(self) -> dict[str, Any]:
        return self.model_dump(exclude_defaults=True)  # drops empty `subcategories`, recursively


class CartItem(BaseModel):
    """A product line as efood sees it (`items[]` of /v3/carts and /v4/order/validate)."""

    uuid: str
    code: str
    name: str
    quantity: int
    total: float  # line total after discounts
    full_total: float  # line total before discounts

    @classmethod
    def from_api(cls, item: dict[str, Any]) -> "CartItem":
        attrs, data = item["attributes"], item["data"]
        return cls(
            uuid=attrs["uuid"],
            code=data["product_id"],
            name=data.get("name") or "",
            quantity=int(attrs["quantity"]["current"]),
            total=float(attrs.get("total_price") or 0),
            full_total=float(attrs.get("full_total_price") or attrs.get("total_price") or 0),
        )

    def summary(self) -> dict[str, Any]:
        return self.model_dump(exclude={"uuid", "full_total"} if self.full_total <= self.total else {"uuid"})

    def to_api(self) -> dict[str, Any]:
        """A line of the /v4/order/validate `products` array.

        efood prices lines itself from the quantity; `price`/`total` are sent like the frontend does.
        """
        return {
            "uuid": self.uuid,
            "product_id": self.code,
            "materials": [],
            "quantity": self.quantity,
            "offer": None,
            "offer_id": None,
            "price": self.total,
            "total": self.total,
            "comment": "",
        }


def cart_items(items: list[dict[str, Any]]) -> list[CartItem]:
    """Product lines only; the list also holds addons (bags fee, total)."""
    return [CartItem.from_api(i) for i in items if i.get("type") == "product"]


class CartChange(BaseModel):
    product_code: str  # from search_products / browse_category, e.g. "IT_000000000424"
    quantity: int = Field(ge=0)  # new quantity; 0 removes the product


class Fee(BaseModel):
    tag: str  # e.g. "bags"
    title: str
    amount: str  # formatted by efood, e.g. "0,10€"


class CartValidation(BaseModel):
    """Result of /v4/order/validate: efood's own pricing of the cart."""

    items: list[CartItem]
    fees: list[Fee]
    products_total: float
    cart_total: float  # what efood will charge for the cart, fees included
    messages: list[str]  # e.g. minimum-order-value status
    removed: list[Any]  # lines efood dropped (shape not yet seen)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "CartValidation":
        meta = data.get("metadata") or {}
        attrs = meta.get("attributes") or {}
        fees = [
            Fee(tag=i["data"]["tag"], title=i["data"]["title"]["text"].rstrip(" >"), amount=i["data"]["value"]["text"])
            for i in data.get("items") or []
            if i.get("type") == "addon" and i["data"].get("tag") != "total_amount"
        ]
        return cls(
            items=cart_items(data.get("items") or []),
            fees=fees,
            products_total=float((attrs.get("products") or {}).get("total_cost") or 0),
            cart_total=float(attrs.get("cart_price") or 0),
            messages=[m["description"] for m in meta.get("messages") or [] if m.get("description")],
            removed=list((attrs.get("items") or {}).get("removed") or []),
        )

    def summary(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "items": [i.summary() for i in self.items],
            "fees": [f.model_dump(exclude={"tag"}) for f in self.fees],
            "products_total": self.products_total,
            "cart_total": self.cart_total,
            "messages": self.messages,
        }
        if self.removed:
            d["removed"] = self.removed
        return d
