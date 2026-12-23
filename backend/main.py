"""What: Single FastAPI service combining REST commerce/auth API, SSE chat/tracking, and /mcp Streamable HTTP.
Why: One deployable backend service with zero 307 redirects and strict bearer auth on /mcp.
Invariants: /mcp requires exact Authorization: Bearer <token>; query-string tokens are rejected with 401."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from backend import db, seed, service
from backend.agent import run_agent_turn
from backend.config import CORS_ORIGINS, LIFECYCLE
from backend.guardrails import DomainError
from backend.mcp_server import current_user_var, session_manager


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    db.init_db()
    with db.read_conn() as conn:
        cnt = conn.fetchone("SELECT COUNT(*) AS c FROM restaurants")["c"]
    if int(cnt) < 120:
        seed.seed_database()
    async with session_manager.run():
        yield
    db.close_db()


fastapi_app = FastAPI(title="Twiggy Genie API & MCP", version="1.0.0", lifespan=lifespan)

fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS if "*" not in CORS_ORIGINS else ["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@fastapi_app.exception_handler(DomainError)
async def _domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
    status = 404 if exc.code == "NOT_FOUND" else 400
    return JSONResponse(status_code=status, content={"error": exc.to_dict()})


def _extract_bearer(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.split(" ")
    if len(parts) != 2 or parts[0] != "Bearer" or not parts[1].strip():
        return None
    return parts[1].strip()


async def require_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    token = _extract_bearer(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Missing or invalid Bearer token.")
    user = await asyncio.to_thread(service.get_user_by_token, token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid Bearer token.")
    return user


# --------------------------------------------------------------------------- Health & Auth
@fastapi_app.get("/health")
def health() -> dict[str, Any]:
    with db.read_conn() as conn:
        rc = conn.fetchone("SELECT COUNT(*) AS c FROM restaurants")["c"]
        dc = conn.fetchone("SELECT COUNT(*) AS c FROM dishes")["c"]
    return {"status": "ok", "restaurants": int(rc), "dishes": int(dc)}


@fastapi_app.post("/api/eval/token")
async def eval_token(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": {"code": "VALIDATION", "message": "Invalid JSON body."}})
    if not isinstance(body, dict) or "diet" not in body:
        return JSONResponse(status_code=400, content={"error": {"code": "VALIDATION", "message": "JSON object with 'diet' is required."}})
    token, user = await asyncio.to_thread(
        service.create_eval_user,
        body.get("diet"),
        body.get("allergens"),
        body.get("city"),
        body.get("budget"),
    )
    return JSONResponse(status_code=200, content={"token": token, "user": user})


@fastapi_app.post("/api/auth/signup")
async def signup(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise DomainError("VALIDATION", "Invalid JSON body.")
    if not isinstance(body, dict):
        raise DomainError("VALIDATION", "JSON object required.")
    token, user = await asyncio.to_thread(
        service.signup_user,
        body.get("email", ""),
        body.get("password", ""),
        body.get("diet", "veg"),
        body.get("allergens", []),
        body.get("city", "Bengaluru"),
        body.get("address", ""),
        body.get("budget", 1000),
    )
    return {"token": token, "user": user}


@fastapi_app.post("/api/auth/login")
async def login(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise DomainError("VALIDATION", "Invalid JSON body.")
    if not isinstance(body, dict):
        raise DomainError("VALIDATION", "JSON object required.")
    token, user = await asyncio.to_thread(service.login_user, body.get("email", ""), body.get("password", ""))
    return {"token": token, "user": user}


@fastapi_app.get("/api/me")
def get_me(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return {"user": service.public_user(user)}


@fastapi_app.put("/api/me")
async def update_me(request: Request, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise DomainError("VALIDATION", "Invalid JSON body.")
    if not isinstance(body, dict):
        raise DomainError("VALIDATION", "JSON object required.")
    updated = await asyncio.to_thread(
        service.update_user_profile,
        user,
        diet=body.get("diet"),
        allergens=body.get("allergens"),
        city=body.get("city"),
        address=body.get("address"),
        budget=body.get("budget"),
    )
    return {"user": updated}


# --------------------------------------------------------------------------- REST mirrors
@fastapi_app.get("/api/restaurants")
def rest_restaurants(
    city: str | None = None,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    open_now: bool = True,
    limit: int = 20,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return service.search_restaurants(
        user, city=city, query=query, cuisine=cuisine, veg_only=veg_only,
        min_rating=min_rating, max_eta_minutes=max_eta_minutes, open_now=open_now, limit=limit,
    )


@fastapi_app.get("/api/restaurants/{restaurant_id}/menu")
def rest_menu(
    restaurant_id: str,
    max_price_paise: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    veg_only: bool | None = None,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    return service.get_menu(
        user, restaurant_id, max_price_paise=max_price_paise,
        min_spice=min_spice, max_spice=max_spice, veg_only=veg_only,
    )


@fastapi_app.get("/api/cart")
def rest_cart(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return service.view_cart(user)


@fastapi_app.get("/api/orders")
def rest_orders(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return {"orders": service.list_orders(user)}


@fastapi_app.get("/api/orders/{order_id}")
def rest_order(order_id: str, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return service.track_order(user, order_id)


@fastapi_app.post("/api/orders/{order_id}/cancel")
async def rest_cancel(order_id: str, request: Request, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    reason = None
    try:
        body = await request.json()
        if isinstance(body, dict):
            reason = body.get("reason")
    except Exception:
        pass
    return await asyncio.to_thread(service.cancel_order, user, order_id, reason)


@fastapi_app.get("/api/orders/{order_id}/stream")
async def stream_order(order_id: str, user: dict[str, Any] = Depends(require_user)) -> StreamingResponse:
    """G3: Live order tracking pushed over SSE until DELIVERED or CANCELLED."""
    # Validate ownership before opening SSE stream.
    initial = await asyncio.to_thread(service.track_order, user, order_id)

    async def events() -> AsyncIterator[str]:
        last_status = None
        current = initial["order"]
        for _ in range(180):
            if current["status"] != last_status:
                last_status = current["status"]
                yield f"data: {json.dumps(current)}\n\n"
            if current["status"] in ("DELIVERED", "CANCELLED"):
                break
            await asyncio.sleep(2.0)
            try:
                current = (await asyncio.to_thread(service.track_order, user, order_id))["order"]
            except DomainError:
                break
        if current["status"] not in LIFECYCLE + ["CANCELLED"]:
            yield f"data: {json.dumps(current)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@fastapi_app.get("/api/suggestions")
async def suggestions(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return await service.get_contextual_suggestions(user)


# --------------------------------------------------------------------------- Bonus: Group Orders
@fastapi_app.post("/api/group")
async def create_group(request: Request, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    rid = None
    try:
        body = await request.json()
        if isinstance(body, dict):
            rid = body.get("restaurant_id")
    except Exception:
        pass
    return await asyncio.to_thread(service.create_group_order, user, rid)


@fastapi_app.get("/api/group/{share_token}")
def read_group(share_token: str) -> dict[str, Any]:
    return service.get_group_order(share_token)


@fastapi_app.post("/api/group/{share_token}/items")
async def add_group_item(share_token: str, request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise DomainError("VALIDATION", "Invalid JSON body.")
    if not isinstance(body, dict):
        raise DomainError("VALIDATION", "JSON object required.")
    return await asyncio.to_thread(
        service.add_group_order_item,
        share_token,
        body.get("member_name", ""),
        body.get("dish_id", ""),
        body.get("quantity", 1),
    )


@fastapi_app.delete("/api/group/{share_token}/items/{item_id}")
def delete_group_item(share_token: str, item_id: str) -> dict[str, Any]:
    return service.remove_group_order_item(share_token, item_id)


@fastapi_app.post("/api/group/{share_token}/merge")
async def merge_group(share_token: str, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return await asyncio.to_thread(service.merge_group_into_cart, user, share_token)


@fastapi_app.post("/api/chat")
async def chat(
    request: Request,
    authorization: str | None = Header(default=None),
    user: dict[str, Any] = Depends(require_user),
) -> StreamingResponse:
    """G1: Streaming Genie agent chat over SSE (uses the real /mcp endpoint)."""
    try:
        body = await request.json()
    except Exception:
        raise DomainError("VALIDATION", "Invalid JSON body.")
    message = str(body.get("message", "")).strip() if isinstance(body, dict) else ""
    if not message:
        raise DomainError("VALIDATION", "message is required.")
    history = body.get("history") if isinstance(body.get("history"), list) else []
    meal_context = str(body.get("meal_context", "")).strip()[:200]
    token = _extract_bearer(authorization) or ""

    async def sse() -> AsyncIterator[str]:
        async for evt in run_agent_turn(user, token, message, history=history, meal_context=meal_context):
            yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------- ASGI wrapper for /mcp
async def _send_json(send, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"access-control-allow-origin", b"*"),
            (b"www-authenticate", b'Bearer realm="twiggy-mcp"'),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class MCPAuthGateway:
    """Intercepts /mcp and /mcp/ directly (no 307 redirect!) and enforces Bearer auth before FastMCP."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and scope.get("path", "").rstrip("/") == "/mcp":
            method = scope.get("method", "GET")
            if method == "OPTIONS":
                await send({
                    "type": "http.response.start",
                    "status": 204,
                    "headers": [
                        (b"access-control-allow-origin", b"*"),
                        (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
                        (b"access-control-allow-headers", b"Authorization, Content-Type, Accept, Mcp-Session-Id"),
                    ],
                })
                await send({"type": "http.response.body", "body": b""})
                return

            qs = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            if "token" in qs or "access_token" in qs:
                await _send_json(send, 401, {"error": "Pass the bearer token in the Authorization header, not the URL."})
                return

            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            token = _extract_bearer(headers.get("authorization"))
            if not token:
                await _send_json(send, 401, {"error": "Missing or invalid Authorization: Bearer token."})
                return

            user = await asyncio.to_thread(service.get_user_by_token, token)
            if not user:
                await _send_json(send, 401, {"error": "Invalid Bearer token."})
                return

            async def send_with_cors(message):
                if message["type"] == "http.response.start":
                    hdrs = [
                        (k, v)
                        for k, v in message.get("headers", [])
                        if k.lower() != b"access-control-allow-origin"
                    ]
                    hdrs.append((b"access-control-allow-origin", b"*"))
                    message = {**message, "headers": hdrs}
                await send(message)

            ctx_tok = current_user_var.set(user)
            try:
                await session_manager.handle_request(scope, receive, send_with_cors)
            finally:
                current_user_var.reset(ctx_tok)
            return

        await self.inner(scope, receive, send)


app = MCPAuthGateway(fastapi_app)
