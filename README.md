# Twiggy Genie — AI Food Ordering over MCP

Order food safely across 6 Indian cities (`Bengaluru`, `Mumbai`, `Delhi`, `Hyderabad`, `Chennai`, `Pune`) from **Genie** (Twiggy's streaming web chat) or **any MCP-compatible assistant** (Claude Desktop, Cursor, MCP Inspector). Every safety rule — allergen blocking, diet hierarchy, closed-restaurant checks, confirmation IDs, ₹2,000+ high-value gates, and prompt-injection filtering — is enforced in **deterministic server code**, not just the prompt.

## What's Inside
- **Backend (`backend/`):** One clean Python FastAPI service hosting:
  - Commerce & Auth REST API
  - Remote **MCP server at `/mcp`** (Streamable HTTP, `stateless=True`, per-user Bearer auth, 8 typed tools)
  - **Genie agent** (plain `google-genai` Gemini Flash loop dogfooding `/mcp`, zero LangGraph bloat)
- **Frontend (`frontend/`):** Minimal Next.js app with Auth/Profile, streaming chat + collapsible tool-call trace (G1), past-order memory (G2), live SSE order tracking (G3), **Hinglish**, **Voice input/output** (Web Speech API), and **IST time-of-day + Open-Meteo weather suggestions**.
- **Tests & Evals:** `tests/test_backend.py` (pytest), `tests/mcp_gauntlet.py` (L0–L6 black-box gauntlet including exhaustive guardrail sweeps, 12-way race test, 40-user concurrency, fuzzing, and injection leak checks), and `evals/run.py` (40 dataset intents + 30 adversarial/Hinglish intents).

## Live Deployment
- Web App: `https://YOUR-VERCEL-APP.vercel.app` *(update after deploying)*
- API / MCP Endpoint: `https://YOUR-BACKEND-HOST/mcp` *(update after deploying)*

## Getting a Test Token (`POST /api/eval/token`)
Automated tests and external MCP clients can mint a fresh isolated user + bearer token:

```bash
curl -X POST https://YOUR-BACKEND-HOST/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response:
```json
{"token": "twg_...", "user": {"user_id": "usr_...", "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget_paise": 50000}}
```

- `diet`: `"veg" | "jain" | "eggetarian" | "nonveg"`
- `budget`: rupees (optional, defaults to `1000`)
- Pass the returned token as `Authorization: Bearer <token>` on `/mcp` (query-string tokens are rejected with `401`).

## Connect an MCP Client

### MCP Inspector
```bash
npx @modelcontextprotocol/inspector
```
Choose **Streamable HTTP**, URL `https://YOUR-BACKEND-HOST/mcp`, Header `Authorization: Bearer twg_...`.

### Claude Desktop / Cursor
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://YOUR-BACKEND-HOST/mcp",
      "headers": {
        "Authorization": "Bearer twg_YOUR_TOKEN"
      }
    }
  }
}
```

## MCP Tools (8)
| Tool | Purpose |
|---|---|
| `search_restaurants` | Filter by city, query, cuisine, veg availability, min rating, max ETA, open status |
| `get_menu` | Restaurant metadata + dishes pre-filtered for caller's diet & allergens (`hidden_unsafe_count`) |
| `add_to_cart` | `mode='add'` merges (1..20), `mode='set'` overrides (0 removes); blocks unsafe/closed/cross-restaurant |
| `view_cart` | Authoritative cart totals in integer paise (`subtotal`, `delivery_fee`, `taxes`, `total`, `eta_minutes`, `version`) |
| `preview_order` | Generates single-use expiring `confirmation_id` bound to cart version + high-value/over-budget flags |
| `place_order` | Atomically consumes `confirmation_id` in one transaction; enforces `> ₹2,000` and budget ack flags |
| `track_order` | Live simulated lifecycle (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) |
| `cancel_order` | Cancels only during `PLACED`/`ACCEPTED`; terminal `CANCELLED` |

## Local Setup

```bash
# 1. Backend (auto-seeds SQLite twiggy.db on first start)
python -m venv backend/.venv
backend/.venv/Scripts/activate   # or source backend/.venv/bin/activate
pip install -r backend/requirements.txt
cp .env.example .env             # add GEMINI_API_KEY
uvicorn backend.main:app --reload --port 8000

# 2. Frontend
cd frontend
npm install
npm run dev                      # http://localhost:3000
```

## Running Tests & Evals

```bash
# Unit tests
pytest tests/test_backend.py -v

# Black-box MCP gauntlet (start backend with CONFIRMATION_TTL_SECONDS=5 SIM_SPEED=30 for L4.5/L4.9)
python tests/mcp_gauntlet.py --base http://127.0.0.1:8000 --data ./data/twiggy_genie_v1 --ttl 5 --sim-timeout 25

# End-to-end evals (40 sample intents + 30 adversarial/Hinglish intents; requires GEMINI_API_KEY)
python evals/run.py --base http://127.0.0.1:8000 --repeats 1
```

## Evaluation Results
*(Run `python evals/run.py` with your `GEMINI_API_KEY` set and paste the measured summary here — no numbers are fabricated.)*

| Metric | Value |
|---|---|
| Task success rate | *pending live GEMINI_API_KEY run* |
| Constraint violations | *pending live GEMINI_API_KEY run* |
| Avg tool calls | *pending* |
| p50 / p95 latency | *pending* |
| Total cost (USD) | *pending* |

## Docs
- [PROJECT_SPEC.md](./PROJECT_SPEC.md) — single source of truth & dataset audit
- [ARCHITECTURE.md](./ARCHITECTURE.md) — system diagram, ETA math, confirmation transaction, guardrails
- [docs/WALKTHROUGH_NOTES.md](./docs/WALKTHROUGH_NOTES.md) — design decisions & trade-offs for walkthrough

## Known Limits
- Live Gemini evals require supplying `GEMINI_API_KEY`; rate limits on free tiers may need `GEMINI_FALLBACK_MODEL`.
- Browser voice ordering relies on the Web Speech API (best supported in Chrome/Edge).
- Weather suggestions fall back gracefully to IST meal-slot suggestions if Open-Meteo is unreachable.
