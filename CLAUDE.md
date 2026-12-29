# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Goal

A small MCP server that takes a fuzzy supermarket shopping list and fills the user's cart on **efood, restricted to the Sklavenitis store only**. Never search or order from any other efood store. **The agent does not check out.** `open_checkout` opens the store page in the user's default browser (Chrome on this machine), and the user picks the delivery slot, pays and places the order there. The cart shows up because efood saves it per user and shop. Don't add order-placing or payment code unless the user asks.

## Stack and commands

Python 3.11+, **uv**, the official `mcp` SDK, **stdio** transport. stdout carries the protocol, so never `print()` in server code. `logging` goes to stderr. Use **pydantic models, not dataclasses**, and `pydantic-settings` for config.

The `mcp` SDK is **v2**: `FastMCP` is now `mcp.server.mcpserver.MCPServer`, and `mcp.server.fastmcp` raises on import. Tool decorators and `run("stdio")` work the same way as before. Only `ToolError` messages reach the model. Any other exception shows up as a bare "Error executing tool", which is why `server._tool_errors` converts `EfoodError` and httpx errors into `ToolError`.

```sh
uv sync                                    # install deps
uv run pytest                              # all tests (offline; efood is mocked with httpx.MockTransport)
uv run pytest tests/test_cart.py::test_zero_removes   # a single test
uv run efood-sklavenitis                   # run server (reads .env)
npx @modelcontextprotocol/inspector uv run efood-sklavenitis   # debug interactively
```

Config (`config.py`, a `Settings` class) reads `EFOOD_*` env vars, or `.env` in the working directory (gitignored; see `.env.example`). Required: `EFOOD_SHOP_ID` (the Sklavenitis branch serving the address, also used as `restaurant_id` when ordering) and `EFOOD_SESSION_ID` (the logged-in efood session, a `SecretStr` sent as the `x-core-session-id` header on every request; it's the only auth needed) and `EFOOD_SHOP_URL` (the store page `open_checkout` opens, `https://www.e-food.gr/delivery/<area>/sklavenitis?user_address=<id>`; a validator rejects anything that isn't Sklavenitis on www.e-food.gr). Optional: `EFOOD_KNOWLEDGE_BASE_PATH` (default `knowledge_base.json`). Settings load lazily, so the server starts and lists its tools even without config. Register it with `uv --directory <project>` so the working directory, and so `.env`, resolve to the project.

## Architecture (`src/efood_sklavenitis/`)

- `client.py`: `EfoodClient`, async httpx against `https://api.e-food.gr`, copying the www.e-food.gr frontend headers. `x-core-version` tracks the frontend release and may need bumping if requests start failing.
- `models.py`: `Product` and `Category` (catalog), plus `CartItem` (a cart line, read from efood and sent back by `to_api()`), `CartChange` (`update_cart` input) and `CartValidation` (efood's pricing of the cart), all cut down from the very large API objects to what the LLM needs. `summary()` is what tools return.
- `knowledge.py`: a JSON-file knowledge base of what the user taught the agent about hard-to-find items. Each entry has the term as written in the list, an instruction, and an optional product code. Terms are keyed and matched after normalization (casefold, Greek accents stripped, ς→σ). `match()` compares 4-letter word stems, because Greek inflects (σουβλάκια/σουβλακιών). The knowledge base is exposed three ways: the `efood://knowledge-base` resource (for the user or client to attach), the `get_knowledge_base`/`save_knowledge`/`delete_knowledge` tools (for the model; resources are client-controlled and read-only), and a `knowledge` field added at the top of `search_products` results when the query matches.
- `server.py`: `MCPServer` tools plus the module-level `State`: a lazy client, the cached category tree, a `products` dict of every product seen (by code), and the `efood_cart_reset` flag. The server holds **no cart**: efood is the only cart (see "Cart" below). `apply_cart_changes` is the pure cart logic. New products must already be in `products`, so the model must search or browse first; lines already in the cart can be changed without that. `INSTRUCTIONS` holds the shopping-list workflow given to the model, including asking the user when a line names no brand and several brands match.

## efood API facts (verified)

Catalog and search work **without auth and without coordinates**: the frontend sends `latitude`/`longitude` (catalog) or `lat`/`lon` (search), but results are identical without them, so the client omits them. Responses look like `{"status":"ok","error_code":"success","data":{...}}`. **Errors, auth ones included, also come back as HTTP 200**, with `"status":"error","error_code":"authentication_error"`. `EfoodClient._data` checks the body and raises `EfoodAuthError` or `EfoodError`.

- `GET /v3/shops/catalog?shop_id&version=3&category_slug&request_id`
  - `category_slug=categories-only` returns the whole vertical → subcategory tree with no items.
  - A vertical or subcategory slug returns the **whole tree again**, with `items` filled in only on the requested branch, so the client walks the tree and collects every item. A subcategory slug returns only that subcategory's items.
  - `prosfores-kai-super-times` (offers) returns over 5 MB and more than 2,600 items. That's why `browse_category` has `offset`/`limit`.
- `GET /v4/searchx/shop?shop_id&terms&scope=manual`: `data.results` holds items in the same shape as catalog items, roughly 30 at most, unpaged. Matching is loose ("μέλι" also returns honey biscuits). Greeklish works ("nero").
- Item fields that matter: `code` (e.g. `IT_000000000401`, used as `product_id` when ordering), `name` (the brand is usually the upper-case prefix, e.g. `ΠΑΠΑΔΟΠΟΥΛΟΥ Digestive ...`, but not always), `price` (current), `original_price`, `size_info`, `metric_unit_description`, `is_available`, `shortage`, `max_item_count` (15 seen).

## Cart (server-side on efood, per user and shop; needs the session)

- `POST /v3/carts {"shop_id"}` returns `data.carts[0].items`, the saved cart (`EfoodClient.get_cart`).
- `POST /v3/carts/delete {"shop_id"}` empties it (`delete_cart`).
- `POST /v4/order/validate` with the **whole** cart **replaces** the saved cart: lines left out are removed. The frontend calls it on every change. Verified live: logged in, it saves the cart without `address_id`, `coordinates` or `transport_method`, and keeps the `uuid` we send for each line. An **empty** `products` list leaves the cart **unchanged**, so emptying it has to use delete.

```json
{"products":[{"uuid":"<client uuid per line, stable across qty changes>","product_id":"IT_...","materials":[],
  "quantity":2,"offer":null,"offer_id":null,"price":4.4,"total":4.4,"comment":""}],
 "restaurant_id":2638010,"coupons":[],"discount":[],"payment_method":"credit_card","payment_token":"",
 "csr":null,"attributes":[],"step":"shop_profile","is_first_checkout_entry":false}
```

The validate response includes the following (`tests/fixtures/validate.json` is a hand-written, trimmed copy of this shape, so no real efood content is committed):
- `items[]`: `type` is `product`, or `addon` for the bags fee and the `total_amount` breakdown. Product lines have the same shape as in `/v3/carts`.
- `metadata.attributes`: `cart_price` (fees included), `products.total_cost`, `items.removed`, `minimum_order_value`.
- `metadata.messages[].description`: e.g. whether the minimum order value is met.
- `delivery_methods.delivery_methods[0].slots[].options[]`: per-day slots (`value` like `"2026-12-21 12:00-14:00"`, `enabled`, `capacity`) plus the `selected` one.

efood prices lines itself from the quantity; we send the line total as both `price` and `total`.

How the tools use this:
- `update_cart(changes)` reads `/v3/carts`, applies the changes, and validates the full list. If the result is empty, it calls delete instead.
- The **first** change of a session deletes the efood cart left from earlier sessions and builds on an empty list. This happens lazily, not at startup, so launching the server never wipes a cart the user is building in the browser.
- `view_cart` reads the cart and re-validates it (the only way to get efood's pricing).
- `clear_cart` deletes.

Still unknown: what `items.removed` entries look like. `www.e-food.gr/api/carts/retrieve` is the web app's own cookie-auth backend route (it used a different shop id) and isn't needed. Don't guess the unknowns: ask the user.

## Input characteristics (see `examples/exampleorder.txt`)

Greek free-form lines like `- N x <description>`. They include:
- names that don't match the store ("φρυγανιές τριμμα")
- a missing brand (ask the user) or a given brand (filter to it)
- pack and container hints ("εξάδες νερά" = 6-packs, "βάζο")
- conditional preferences ("χωρίς γλουτένη αν έχει")
- items the store may not carry (report them, don't substitute)

Real lists are often **photos of handwriting**, attached in the chat. There is no OCR code: the chat app's model reads the image. `INSTRUCTIONS` tells it to transcribe the photo into `- N x <item>` lines (unclear words marked `(?)`), wait for the user to confirm, save corrected shorthand with `save_knowledge`, then run the normal workflow on the text. The `get_knowledge_base` description repeats the "transcribe and confirm first" rule, for clients that don't pass server instructions to the model.
