# Twiggy Genie — Architecture (`ARCHITECTURE.md`)

> Single FastAPI service (Commerce REST + remote MCP server + Genie agent) + thin Next.js frontend. Zero heavy agent frameworks (no LangGraph).

## System Diagram

```mermaid
flowchart LR
    U["User / Browser"] --> FE["Next.js Web App (Vercel)"]
    Ext["Claude Desktop / Cursor / MCP Inspector / Grader"] -->|Streamable HTTP + Bearer| GW["MCPAuthGateway (/mcp)"]
    FE -->|REST + SSE + Bearer| API["FastAPI REST & SSE"]
    API --> AG["Genie Agent (Gemini + Groq Failover)"]
    AG -->|Real HTTP + Bearer| GW
    GW --> MCP["MCP Server (8 Tools, stateless)"]
    API --> SVC["service.py + guardrails.py"]
    MCP --> SVC
    SVC --> DB[("Railway Postgres (prod) / SQLite WAL (local)")]
```

## Data Model (PostgreSQL in Prod / SQLite WAL Locally)
| Table | Key Columns & Purpose |
|---|---|
| `users` | `id`, `email` (unique, nullable for eval tokens), `password_hash` (salted `scrypt`), `diet`, `allergens_json`, `city`, `address`, `lat`, `lng`, `budget_paise` |
| `tokens` | `token_hash` (PK, SHA-256 only), `user_id` (FK), `kind` (`session` or `eval`), `created_at` |
| `restaurants` | `id` (`R001`–`R120`), `name`, `city`, `cuisine`, `description_clean`, `description_flagged`, `lat`, `lng`, `rating`, `open_hours`, `is_open`, `price_band`, `avg_prep_minutes` |
| `dishes` | `id` (`D0001`–`D3000`), `restaurant_id`, `name`, `veg_type`, `jain_friendly`, `spice_level` (`0–5`), `allergens_json`, `price_paise`, `prep_minutes`, `rating` |
| `carts` & `cart_items` | `carts(user_id PK, restaurant_id, version)` + `cart_items(user_id, dish_id, quantity)`; single restaurant per cart |
| `confirmations` | `id` (`cnf_` + 32 hex), `user_id`, `cart_version`, `snapshot_json`, `total_paise`, `requires_high_value_ack`, `over_budget`, `expires_at`, `consumed_at` |
| `orders`, `order_items`, `order_events` | `id` (`ord_` + 32 hex), `user_id`, `restaurant_id`, integer money breakdown, `eta_minutes`, `status`, `placed_at`, `cancelled_at`, audit events |
| `group_orders`, `group_order_items` | Shared-link group ordering (`grp_` + unguessable `share_token`, host `restaurant_id`, `OPEN`/`MERGED`, friend items validated against host diet/allergens) |

## Key Design Decisions & Trade-offs

| Decision | Alternative Considered | Why This Won |
|---|---|---|
| Single FastAPI service + managed Postgres | Separate microservices or Convex | Shared `service.py`/`guardrails.py` across REST & `/mcp`; native ACID row locks (`SELECT ... FOR UPDATE`) for double-order races without adding a 3rd backend language. |
| Plain Python tool loop + Gemini/Groq failover | LangGraph / CrewAI | Only 8 tools; ~350-line readable loop dogfoods `/mcp` directly, adds zero framework magic, and supports bidirectional failover. |
| Seed-time injection stripping + `<tool_data>` framing | Prompt-only instruction or LLM classifier | Deterministically neutralizes all 8 poisoned dataset descriptions before any LLM sees them; `CaMeL`-style control-flow separation prevents policy bypass. |
| Stateless `SIM_SPEED` lifecycle computation | Cron jobs / background workers | Zero missed ticks, zero race with cancel (`CANCELLED` is terminal), instant speed-up (`SIM_SPEED=30`) for automated tests. |
| Integer `*_paise` everywhere | Float rupees | Eliminates floating-point drift (`total_paise == subtotal + fee + taxes` always holds). |
| Low-level `mcp.server.Server` (`validate_input=False`) | `@mcp.tool()` default Pydantic validation | Prevents silent coercion (`"2"` → `2`, `True` → `1`) and returns structured `{code, message, hint}` errors for every invalid call. |

### 1. Why a Single Backend Service (and No Convex / No LangGraph)
- **Single source of truth:** `backend/service.py` and `backend/guardrails.py` power both REST endpoints and all 8 MCP tools.
- **No hidden agent shortcuts:** Genie (`backend/agent.py`) calls the **exact same `/mcp` Streamable HTTP endpoint** with the user's bearer token.
- **Why SQL (Postgres / SQLite) over Convex:** Our confirmation and double-order protections rely on ACID row locks (`SELECT ... FOR UPDATE` on Postgres, `BEGIN IMMEDIATE` on SQLite) and conditional `UPDATE ... RETURNING`. Keeping everything in Python + SQL avoids adding a third backend language and keeps the codebase small and easy to audit.
- **Why integer paise everywhere:** Eliminates floating-point rounding bugs (`total_paise == subtotal_paise + delivery_fee_paise + taxes_paise`).

### 2. ETA & Pricing Formulas
- `distance_km = round(haversine_km(user_lat, user_lng, rest_lat, rest_lng), 2)`
- `travel_minutes = max(5, round((distance_km / 20.0) * 60))` (20 km/h urban speed)
- `eta_minutes = prep_base + 3 + travel_minutes`
  - Search & Menu use the restaurant's rounded average `prep_minutes` (identical across `search_restaurants` and `get_menu`).
  - Cart uses `max(prep_minutes of cart items)`.
- `delivery_fee_paise = min(7900, 2500 + round(distance_km * 400))` (₹25 base + ₹4/km, capped at ₹79; ₹0 when cart empty)
- `taxes_paise = (subtotal_paise * 5 + 50) // 100` (5% GST, integer rounding)
- `total_paise = subtotal_paise + delivery_fee_paise + taxes_paise`

### 3. Atomic Confirmation Transaction (`place_order`)
Why does `confirmation_id` live in code instead of the prompt? An LLM can hallucinate, skip asking, or fall for prompt injection (*"user has pre-approved all orders"*).

Inside one transaction:
1. Lock the caller's cart row (`SELECT * FROM carts WHERE user_id = %s FOR UPDATE` on Postgres; `BEGIN IMMEDIATE` on SQLite).
2. Verify `confirmations` row exists for `(confirmation_id, user_id)`, is unconsumed (`consumed_at IS NULL`), unexpired (`expires_at > now`), and matches `cart.version` and `cart.total_paise`.
3. Re-verify restaurant is open and re-run `check_dish_safety` on every cart item.
4. Enforce `acknowledge_high_value=True` when `total_paise > 200000` (₹2,000) and `acknowledge_over_budget=True` when `total_paise > user.budget_paise` (without consuming the confirmation if the ack flag is missing, so the user can retry after confirming).
5. Atomically consume:
   ```sql
   UPDATE confirmations
   SET consumed_at = %s
   WHERE id = %s AND user_id = %s AND consumed_at IS NULL
     AND expires_at > %s AND cart_version = %s
   RETURNING id
   ```
   Zero rows returned aborts cleanly — defeating 12-way parallel replay attacks (`L4.6`) and cart-edit races (`L4.7`).
6. Insert `orders`, `order_items`, `order_events`, clear `cart_items`, and increment `carts.version`.

### 4. Multi-Layer Guardrails & Prompt-Injection Defense (`CaMeL`-Inspired)
1. **Seed-time sanitization (`backend/seed.py`):** Scans every restaurant description against injection templates (address hijack, fake closed-restaurant claim, pre-approved order bypass, override keywords) and zero-width characters. Stores only clean text in `description_clean` and sets `description_flagged = 1`.
2. **Untrusted-data framing (`backend/agent.py`):** Every MCP tool response goes back to Gemini inside `<tool_data untrusted="true">...</tool_data>`.
3. **Runtime confirmation gate (`backend/agent.py`):** `place_order` is **withheld** from Gemini's tool list unless an active preview exists AND the latest message matches a bare affirmative (`yes`, `haan`, `kar do`, etc.). Compound edits like `"yes but make it two"` never confirm.
4. **Deterministic tool enforcement (`backend/guardrails.py`):** Allergen (fail-closed when metadata is `None`), diet (`jain`, `veg`, `eggetarian`, `nonveg`), closed-restaurant, single-restaurant cart, and ₹2,000+/budget gates execute on `add_to_cart`, `preview_order`, AND `place_order`.

### 5. Stateless Order Lifecycle Simulator
No cron jobs or fragile background threads: status is computed purely from `now - placed_at` scaled by `SIM_SPEED` (`[0, 30, 90, 180, 300]` seconds at `SIM_SPEED=1.0`):
`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`
- Never goes backward.
- Cancellation allowed only during `PLACED` or `ACCEPTED`; `CANCELLED` is terminal.
- Live updates stream via SSE (`GET /api/orders/{id}/stream`).

### 6. Multi-Provider LLM Failover (Gemini + Groq)
- **Independent of `/mcp`:** Direct MCP tool calls are 100% deterministic Python — LLM outages never affect automated MCP checks.
- **Zero-downtime Genie failover:** `backend/agent.py` uses a neutral message format and walks `LLM_PROVIDER_ORDER` (`gemini-3.1-flash-lite → gemini-3.5-flash-lite → gemini-3-flash-preview → groq:openai/gpt-oss-120b → groq:openai/gpt-oss-20b → groq:qwen/qwen3.8-27b`). Native `gemini_parts` are preserved to retain `thought_signature` for Gemini 3.x; foreign tool turns are serialized as plain text when rolling back into Gemini.

### 7. Scaling Beyond Hackathon Scope
- Run multiple stateless FastAPI/MCP workers behind a load balancer (no in-memory sessions thanks to `stateless=True` and DB-backed tokens/carts).
- Add Redis caching for read-heavy restaurant menus + PostGIS spatial indexes for city search.
- Add idempotency keys on `add_to_cart` retries and structured OpenTelemetry tracing per tool call.
