"""MCP server (stdio) exposing efood Sklavenitis search, browsing, cart and knowledge-base tools.

stdout carries the MCP protocol: never print() here, log to stderr.
"""

import functools
import logging
import uuid
import webbrowser
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .client import EfoodClient, EfoodError
from .config import Settings
from .knowledge import KnowledgeBase, KnowledgeEntry
from .models import CartChange, CartItem, Category, Product

log = logging.getLogger(__name__)

INSTRUCTIONS = """\
Orders groceries from the Sklavenitis store on efood (and only that store).

If the user sends a PHOTO of a shopping list (usually handwritten), turn it into text first:
a. Call get_knowledge_base: it may say how this person writes certain items (abbreviations,
   words you misread before).
b. Transcribe it as one "- N x <item>" line per item. Keep the writer's own words; don't turn them
   into store product names yet (that is the search step's job). No quantity written = 1. Keep
   notes on the line, e.g. "(χωρίς γλουτένη αν έχει)". Mark any word you can't read confidently
   with "(?)" and give your best guess, plus an alternative if there is one. Leave out crossed-out
   lines and anything that isn't a grocery item, and say that you did.
c. Show the transcription and WAIT for the user to confirm or correct it. Do not search or touch
   the cart before that.
d. When the user corrects how this person writes something (e.g. "γαλ." means γάλα), save it with
   save_knowledge (term = how it is written) so the next photo is read right.
e. Then run the workflow below on the confirmed text (step 0 has already been done).

Workflow for a shopping list (usually Greek, free-form, e.g. "- 2 x digestive με μαύρη σοκολάτα"):
0. First call get_knowledge_base: it holds what the user taught you in past sessions about items
   that are hard to find (where they are, or what to order instead). Follow it over your own guesses.
1. For each line, call search_products (its result also repeats any matching knowledge entries). Item names are fuzzy: if a search misses, retry with
   synonyms, singular/plural, fewer words, Greeklish, or just the brand; if that still fails,
   use list_categories + browse_category to find it by aisle.
2. If the line names no brand and the matches span several brands (e.g. digestive: ΠΑΠΑΔΟΠΟΥΛΟΥ,
   McVITIE'S, BONORA), ASK THE USER which one they want. Do not pick silently. Same when sizes
   differ a lot and the line doesn't say.
3. Honour hints in the line: pack sizes ("εξάδα" = 6-pack), containers ("βάζο" = jar), and
   conditional preferences ("χωρίς γλουτένη αν έχει" = prefer gluten-free if one exists).
   The quantity counts packs as sold, not units inside a pack.
4. Never substitute an unrelated product; report items that can't be found.
5. When the user then tells you where to find an item or what to order instead, save it with
   save_knowledge (term = the item as written in the list) so you know next time.
6. Put the chosen products in the cart with update_cart, ideally all lines in one call. It returns
   efood's own pricing: check `removed` (lines efood dropped) and `messages` (e.g. minimum order
   value). The first cart change of a session empties the cart efood kept from earlier sessions.
7. Show the cart (view_cart) to the user for confirmation.
8. When the user confirms, call open_checkout: it opens the store in their browser, where they
   pick the delivery slot, pay and place the order themselves. You never place the order.
"""

P = ParamSpec("P")
R = TypeVar("R")


def _tool_errors(fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Turn expected failures into ToolError so the model sees the message."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await fn(*args, **kwargs)
        except EfoodError as e:
            raise ToolError(str(e)) from e
        except httpx.HTTPError as e:
            raise ToolError(f"efood request failed: {e!r}") from e

    return wrapper


class State:
    """Per-process state: one stdio server == one user session."""

    def __init__(self) -> None:
        self._settings: Settings | None = None
        self._client: EfoodClient | None = None
        self._kb: KnowledgeBase | None = None
        self._tree: list[Category] | None = None
        self.products: dict[str, Product] = {}  # every product seen, by code
        # The cart itself lives on efood (per user and shop). The one left from an earlier
        # session is deleted before this session's first change, not at startup, so merely
        # launching the server never wipes a cart the user is building in the browser.
        self.efood_cart_reset = False

    # Loaded lazily so the server starts (and lists its tools) even before it is configured.
    @property
    def settings(self) -> Settings:
        if self._settings is None:
            self._settings = Settings()  # type: ignore[call-arg]  # fields come from env
        return self._settings

    @property
    def client(self) -> EfoodClient:
        if self._client is None:
            self._client = EfoodClient(self.settings)
        return self._client

    @property
    def kb(self) -> KnowledgeBase:
        if self._kb is None:
            self._kb = KnowledgeBase(self.settings.knowledge_base_path)
        return self._kb

    async def tree(self) -> list[Category]:
        if self._tree is None:
            self._tree = await self.client.category_tree()
        return self._tree

    def remember(self, products: list[Product]) -> list[Product]:
        self.products.update((p.code, p) for p in products)
        return products

    async def reset_efood_cart(self) -> None:
        await self.client.delete_cart()
        self.efood_cart_reset = True

    async def current_cart(self) -> list[CartItem]:
        """The efood cart to build on: empty (after deleting it) on this session's first change."""
        if not self.efood_cart_reset:
            await self.reset_efood_cart()
            return []
        return await self.client.get_cart()


def apply_cart_changes(
    cart: list[CartItem], changes: list[CartChange], products: dict[str, Product]
) -> list[CartItem]:
    """The cart after setting each change's quantity. Existing lines keep their uuid."""
    lines = {item.code: item for item in cart}
    for change in changes:
        code, qty = change.product_code, change.quantity
        if qty == 0:
            lines.pop(code, None)
            continue
        old = lines.get(code)
        product = products.get(code)
        if product is not None:
            if not product.available:
                raise ToolError(f"{product.name} is not available")
            if product.max_quantity and qty > product.max_quantity:
                raise ToolError(f"{product.name}: max quantity is {product.max_quantity}")
            name, unit_price = product.name, product.price
        elif old is not None:  # already in the cart (e.g. seen via view_cart), not searched this session
            name, unit_price = old.name, old.total / old.quantity
        else:
            raise ToolError(f"Unknown product {code}: find it with search_products or browse_category first")
        total = round(unit_price * qty, 2)
        lines[code] = CartItem(
            uuid=old.uuid if old else str(uuid.uuid4()),
            code=code,
            name=name,
            quantity=qty,
            total=total,
            full_total=total,
        )
    return list(lines.values())


EMPTY_CART: dict[str, Any] = {"items": [], "cart_total": 0}


state = State()
mcp = MCPServer("efood-sklavenitis", instructions=INSTRUCTIONS)

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)


@mcp.tool(annotations=READ_ONLY)
@_tool_errors
async def search_products(query: str) -> dict[str, Any]:
    """Search the Sklavenitis store like its search bar. Greek or Greeklish, e.g. "κατίκι", "nero".

    Results match loosely (a query for "μέλι" also returns honey-flavoured biscuits).
    The brand is usually the upper-case word(s) at the start of the name.
    """
    products = state.remember(await state.client.search(query))
    result: dict[str, Any] = {}
    if notes := state.kb.match(query):  # first, so the model reads it before the products
        result["knowledge"] = [n.model_dump(mode="json") for n in notes]
    result["count"] = len(products)
    result["products"] = [p.summary() for p in products]
    return result


@mcp.tool(annotations=READ_ONLY)
@_tool_errors
async def list_categories() -> dict[str, Any]:
    """The store's aisles: verticals and their subcategories, with slugs for browse_category."""
    return {"categories": [c.summary() for c in await state.tree()]}


@mcp.tool(annotations=READ_ONLY)
@_tool_errors
async def browse_category(category_slug: str, offset: int = 0, limit: int = 100) -> dict[str, Any]:
    """List products in a vertical or subcategory (slug from list_categories).

    Prefer subcategory slugs: verticals can be huge (the offers vertical has thousands of items).
    """
    products = state.remember(await state.client.category_products(category_slug))
    page = products[offset : offset + limit]
    return {
        "total": len(products),
        "offset": offset,
        "products": [p.summary() for p in page],
    }


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
@_tool_errors
async def update_cart(changes: list[CartChange]) -> dict[str, Any]:
    """Set the quantity of one or more products in the efood cart (0 removes a product).

    Products not mentioned are left as they are. Pass a whole shopping list in one call.
    Product codes come from search_products / browse_category results. Returns the cart
    as efood prices it.
    """
    items = apply_cart_changes(await state.current_cart(), changes, state.products)
    if not items:
        await state.client.delete_cart()  # validate with an empty list leaves the cart unchanged
        return EMPTY_CART
    return (await state.client.validate(items)).summary()


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True))
@_tool_errors
async def view_cart() -> dict[str, Any]:
    """Show the efood cart as efood prices it: line totals, fees (e.g. bags), cart total and
    messages such as whether the minimum order value is reached."""
    items = await state.client.get_cart()
    if not items:
        return EMPTY_CART
    # Re-validating saves the same cart again, and is the only way to get efood's pricing.
    result = (await state.client.validate(items)).summary()
    if not state.efood_cart_reset:
        result["note"] = "Cart left from an earlier session; it is emptied on this session's first change."
    return result


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
@_tool_errors
async def clear_cart() -> dict[str, Any]:
    """Empty the user's efood cart."""
    await state.reset_efood_cart()
    return EMPTY_CART


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
@_tool_errors
async def open_checkout() -> dict[str, Any]:
    """Open the Sklavenitis store page in the user's default browser so they can check out.

    The cart is saved on efood per user, so it shows there if the browser is logged in
    to the same account. The user picks the delivery slot, pays and places the order.
    """
    url = str(state.settings.shop_url)
    if not webbrowser.open(url, new=2):
        raise ToolError(f"Could not open a browser; the user can open {url} themselves")
    return {"opened": url}


KNOWLEDGE_URI = "efood://knowledge-base"


def _knowledge_json() -> list[dict[str, Any]]:
    return [e.model_dump(mode="json") for e in state.kb.all()]


@mcp.resource(KNOWLEDGE_URI, name="knowledge-base", mime_type="application/json")
def knowledge_base_resource() -> list[dict[str, Any]]:
    """Product mappings the user taught the agent: where to find items, or what to order instead."""
    return _knowledge_json()


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
async def get_knowledge_base() -> dict[str, Any]:
    """All saved knowledge: shopping-list terms mapped to where to find them / what to order instead.

    Call this first for any shopping list, typed or a photo. For a photo, transcribe it and get
    the user's confirmation before searching. Same content as the efood://knowledge-base resource.
    """
    return {"entries": _knowledge_json()}


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True))
async def save_knowledge(term: str, instruction: str, product_code: str | None = None) -> dict[str, Any]:
    """Remember what the user told you about a hard-to-find item. Replaces any entry for the same term.

    term: the item as written in the shopping list, e.g. "Πίττες σουβλακιών".
    instruction: the user's guidance, e.g. "in Είδη Αρτοζαχαροπλαστείου > Πίτες & Τορτίγιες, get the 10-pack".
    product_code: the exact product to order, if the user picked one (must be from a search/browse result).
    """
    product_name = None
    if product_code:
        product = state.products.get(product_code)
        if product is None:
            raise ToolError(f"Unknown product {product_code}: find it with search_products or browse_category first")
        product_name = product.name
    entry = state.kb.upsert(
        KnowledgeEntry(term=term, instruction=instruction, product_code=product_code, product_name=product_name)
    )
    return entry.model_dump(mode="json")


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True))
async def delete_knowledge(term: str) -> dict[str, Any]:
    """Forget the saved entry for a term."""
    if not state.kb.delete(term):
        raise ToolError(f"No knowledge entry for {term!r}")
    return {"deleted": term}


def main() -> None:
    logging.basicConfig(level=logging.INFO)  # basicConfig logs to stderr
    mcp.run("stdio")
