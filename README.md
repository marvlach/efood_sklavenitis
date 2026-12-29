# efood-sklavenitis

An MCP server that turns a free-form shopping list into a filled cart at **Sklavenitis on [efood](https://www.e-food.gr)**, and only that store. You check out yourself in the browser.

```
- 3 x Elite φρυγανιές τριμμα
- 2 x digestive με μαύρη σοκολάτα
- 2 x κρέμες Στάμου (χωρίς γλουτένη αν έχει)
```

The assistant searches the store, retrying with other wording or browsing the aisles when a name doesn't match. It asks you when a line names no brand and several brands match, and it puts everything in your efood cart. Once you confirm the cart, it opens the store page in your browser, where you pick a delivery slot and pay.

> **Disclaimer.** This is an unofficial, personal project. It is not affiliated with, endorsed by or supported by efood (ONLINE DELIVERY S.A.) or Sklavenitis. It talks to the same private web API that www.e-food.gr uses, so it can break whenever efood changes that API.
>
> - Use it only with **your own** efood account and session. efood's terms of use grant a personal, limited right to use the service and forbid letting anyone else use your account, so never share your session ID.
> - efood may restrict or close accounts at its discretion, including for activity it considers abuse of the service. You use this at your own risk.
> - It is meant for ordering your own groceries at a normal pace, not for scraping or bulk requests.
>
> All trademarks belong to their owners.

## Tools

| Tool | What it does |
|---|---|
| `search_products` | The store's search bar (Greek or Greeklish) |
| `list_categories`, `browse_category` | Browse the aisles |
| `update_cart`, `view_cart`, `clear_cart` | Your cart on efood, priced by efood (fees and minimum order included) |
| `open_checkout` | Opens the store page in your default browser |
| `get_knowledge_base`, `save_knowledge`, `delete_knowledge` | What you taught it about hard-to-find items, e.g. "Πίττες σουβλακιών → get the 10-pack of ΚΑΡΑΜΟΛΕΓΚΟΣ" |

The knowledge base is also exposed as the MCP resource `efood://knowledge-base`.

The first cart change in each session empties the cart efood kept from before, so every order starts clean.

## Setup

You need [uv](https://docs.astral.sh/uv/), an efood account, and a browser where you're logged in to efood.

```sh
git clone https://github.com/marvlach/efood_sklavenitis.git
cd efood_sklavenitis
uv sync
cp .env.example .env
```

Fill in `.env`. The values come from the efood website while you're logged in and on the Sklavenitis store page:

| Variable | Where to find it |
|---|---|
| `EFOOD_SHOP_ID` | DevTools → Network → any `api.e-food.gr` request → the `shop_id` query parameter |
| `EFOOD_SESSION_ID` | The same request → the `x-core-session-id` request header. **Treat it as a password.** |
| `EFOOD_SHOP_URL` | The browser address bar on the store page, e.g. `https://www.e-food.gr/delivery/<area>/sklavenitis?user_address=<id>` |
| `EFOOD_KNOWLEDGE_BASE_PATH` | Optional. Defaults to `knowledge_base.json` in the project folder. |

`.env` is gitignored. When efood logs you out, the cart tools report that `EFOOD_SESSION_ID` is missing or expired: put the new value in `.env` and restart your client.

In every client below, the server is started with `uv --directory <project folder> run efood-sklavenitis`. The `--directory` part is what lets the server find `.env`. Replace `<project folder>` with the absolute path of your clone.

## Claude Desktop

1. Open **Settings → Developer → Edit Config**. This opens `claude_desktop_config.json`:
   - Windows: `%APPDATA%\Claude\`, or for the Microsoft Store version `%LOCALAPPDATA%\Packages\Claude_<id>\LocalCache\Roaming\Claude\`
   - macOS: `~/Library/Application Support/Claude/`
2. Add the server under `mcpServers`, keeping any keys already in the file:

   ```json
   {
     "mcpServers": {
       "efood-sklavenitis": {
         "command": "C:\\Users\\<you>\\.local\\bin\\uv.exe",
         "args": ["--directory", "C:\\path\\to\\efood_sklavenitis", "run", "efood-sklavenitis"]
       }
     }
   }
   ```

   Use the **full path** to `uv`, because Claude Desktop doesn't see your shell's PATH. Find it with `where uv` (Windows) or `which uv` (macOS/Linux).
3. **Quit Claude Desktop completely** (on Windows, right-click the tray icon and choose Quit) and reopen it.
4. Check **Settings → Developer**: `efood-sklavenitis` should be *running*, and its tools should appear in the chat's tools menu. If it failed, read `logs/mcp-server-efood-sklavenitis.log` next to the config file.

## Codex

With the CLI:

```sh
codex mcp add efood-sklavenitis -- uv --directory /path/to/efood_sklavenitis run efood-sklavenitis
```

Or edit `~/.codex/config.toml` directly. The CLI, IDE extension and desktop app all use this file.

```toml
[mcp_servers.efood-sklavenitis]
command = "uv"
args = ["--directory", 'C:\path\to\efood_sklavenitis', "run", "efood-sklavenitis"]
```

On Windows, put the path in single quotes as above (a TOML literal string, so backslashes aren't escapes) or use forward slashes. Check the setup with `codex mcp list`, or `/mcp` inside the Codex TUI.

## Claude Code

```sh
claude mcp add efood-sklavenitis -- uv --directory /path/to/efood_sklavenitis run efood-sklavenitis
```

## Usage

Paste a shopping list, or a **photo of a handwritten one** (paste or drag the image into the chat), and ask the assistant to order it.

With a photo, the assistant first types the list out, one line per item. It marks words it couldn't read with `(?)` and waits for you to correct the text before searching anything. When you explain how something is written (e.g. "γαλ." means γάλα), it remembers that for the next photo. The server has no OCR of its own: the chat app's model reads the handwriting.

A typical run:

1. It reads the knowledge base, then searches each line.
2. It asks you to choose when a brand is missing or sizes differ ("ΠΑΠΑΔΟΠΟΥΛΟΥ or McVITIE'S digestive?").
3. It reports items it couldn't find. Tell it where to look or what to get instead, and it saves that to the knowledge base for next time.
4. It fills the cart and shows you efood's total.
5. When you confirm, it opens the store page. Pick a delivery slot, pay and place the order yourself.

## Development

```sh
uv run pytest                                                 # offline tests (efood is mocked)
npx @modelcontextprotocol/inspector uv run efood-sklavenitis  # try the tools interactively
```

If every request suddenly fails, efood may have shipped a new frontend. Compare the `x-core-version` header in `src/efood_sklavenitis/client.py` with what the website sends.

See [CLAUDE.md](CLAUDE.md) for the architecture and the efood API notes.
