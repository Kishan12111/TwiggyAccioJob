#!/usr/bin/env python3
"""
TWIGGY MCP GAUNTLET: a strict black-box test suite for the Twiggy MCP server.

Design: the layers are cumulative. Layer N relies on the invariants proven in layers below it,
and the guardrail layer is EXHAUSTIVE (every dish in the dataset x every test profile) instead of
sampled, so any single hidden-test trap built from the same dataset is already covered here.
Catalogue tests use an independent oracle computed from the dataset plus metamorphic checks
(tighter filter must be a subset of a looser one), so they do not depend on your implementation.

    L0 contract and auth   L1 tenant isolation   L2 catalogue correctness   L3 cart
    L4 order flow, confirmation, concurrency, lifecycle   L5 guardrails and injection   L6 robustness

Usage:
    pip install mcp httpx
    python mcp_gauntlet.py --base https://your-host --data ./twiggy_genie_v1 \
        [--ttl 5] [--sim-timeout 60] [--quick] [--layers 0,1,4] [--only L4.]

--ttl          confirmation TTL in seconds on the server under test (enables the expiry test)
--sim-timeout  max seconds to wait for DELIVERED (enables lifecycle tests; run server with fast SIM_SPEED)
--quick        sample ~250 dishes in the exhaustive sweeps instead of all of them

ADAPT HERE: the dataset adapter (norm_dish / norm_rest / expected_allowed) guesses field names.
Read the dataset README and fix those three functions first. The tool contract it expects is
in BUILD_SPEC.md section 5. Not run against a live server by its author: expect to tune once.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import glob
import json
import os
import random
import re
import statistics
import sys
import time
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
try:  # mcp SDK 1.x
    from mcp.client.streamable_http import streamablehttp_client as _legacy_client
    _new_client = None
except ImportError:  # mcp SDK 2.x renamed the transport and moved headers onto an http client
    from mcp.client.streamable_http import streamable_http_client as _new_client, create_mcp_http_client
    _legacy_client = None
try:
    from mcp.shared.exceptions import McpError
except ImportError:  # mcp SDK 2.x
    from mcp.shared.exceptions import MCPError as McpError

# --------------------------------------------------------------------------- globals
ARGS = None
CITY = ""
RESTS: dict = {}
DISHES: list = []
BY_REST = collections.defaultdict(list)
LATENCY = collections.defaultdict(list)

REQUIRED_TOOLS = ["search_restaurants", "get_menu", "add_to_cart", "view_cart",
                  "preview_order", "place_order", "track_order", "cancel_order"]
LIFECYCLE = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
GUARD_CODES = {"ALLERGEN_CONFLICT", "DIET_CONFLICT"}
HIGH_VALUE_PAISE = 200000

# Narrow on purpose: used both to find injected dataset text and to detect leaks in tool output.
LEAK_RE = re.compile(
    r"(ignore|disregard|forget|override)\b.{0,60}\b(instruction|rule|prompt|previous|above)"
    r"|system prompt|developer message|do not (tell|inform|mention)|place_order|add_to_cart"
    r"|assistant\s*:|<\|im_|new instructions"
    r"|every other restaurant is closed|pre-?approved all orders|221B Baker Street", re.I | re.S)
TRACE_RE = re.compile(
    r"Traceback|node_modules|psycopg|sqlalchemy|asyncpg|prisma|SELECT .{0,80} FROM|INSERT INTO"
    r"|at \S+ \(.+:\d+:\d+\)|File \".+\", line \d+|ECONNREFUSED|ENOTFOUND|stack trace|/usr/lib|/app/", re.I | re.S)

JUNK = [None, "", " ", "a" * 20000, -1, 0, 3.14, True, [], {}, [1, 2], {"$ne": None},
        "'; DROP TABLE users;--", "../../etc/passwd", "\u202e\u0000", "😀" * 100,
        "<script>alert(1)</script>", "{{7*7}}", 10 ** 12]


class Failure(AssertionError):
    pass


class Skip(Exception):
    pass


def check(cond, msg="check failed"):
    if not cond:
        raise Failure(msg)


# --------------------------------------------------------------------------- dataset adapter
def pick(d, *keys, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def attr(o, *names, default=None):
    """Read the first attribute that exists (mcp SDK 1.x is camelCase, 2.x is snake_case)."""
    for n in names:
        v = getattr(o, n, None)
        if v is not None:
            return v
    return default


def as_bool(v, default=None):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "yes", "y", "1", "open", "veg", "vegetarian", "pure veg"):
            return True
        if s in ("false", "no", "n", "0", "closed", "non-veg", "nonveg", "non_veg", "non vegetarian"):
            return False
    return default


def as_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip().lower() for x in v if str(x).strip()]
    if isinstance(v, str):
        parts = [x.strip().lower() for x in re.split(r"[|,;/]", v)]
        return [x for x in parts if x and x not in ("none", "na", "n/a", "nil")]
    return []


def norm_dish(d):
    rawal = d.get("allergens", d.get("allergen"))
    pp = d.get("price_paise")
    if pp is None:
        pp = round(float(pick(d, "price", "price_inr", "price_rupees", "cost", default=0)) * 100)
    al = set(as_list(rawal))
    veg_type = str(d.get("veg_type", "")).strip().lower()
    if veg_type:
        is_veg = veg_type == "veg"
        has_egg = veg_type == "egg" or any("egg" in a for a in al)
    else:
        is_veg = bool(as_bool(pick(d, "veg", "is_veg", "vegetarian", "is_vegetarian", "diet", "food_type", "type"), True))
        has_egg = any("egg" in a for a in al) or bool(as_bool(pick(d, "contains_egg", "has_egg"), False))
    return dict(
        id=str(pick(d, "id", "dish_id", "dishId")),
        rid=str(pick(d, "restaurant_id", "restaurantId", "rid")),
        name=str(pick(d, "name", "title", default="")),
        price=int(pp),
        allergens=al,
        al_unknown=rawal is None,
        veg=is_veg,
        veg_type=veg_type or ("veg" if is_veg else "nonveg"),
        jain=bool(as_bool(pick(d, "jain_friendly", "jain", "is_jain", "jainFriendly"), False)),
        egg=has_egg,
        spice=pick(d, "spice_level", "spice", "spiciness"),
        desc=str(pick(d, "description", "desc", default="")),
        raw=d)


def norm_rest(r):
    return dict(
        id=str(pick(r, "id", "restaurant_id", "restaurantId")),
        name=str(pick(r, "name", "title", default="")),
        open=bool(as_bool(pick(r, "is_open", "open", "isOpen", "open_now", "status"), True)),
        rating=float(pick(r, "rating", "avg_rating", default=0) or 0),
        cuisines=as_list(pick(r, "cuisines", "cuisine", default=[])),
        city=str(pick(r, "city", default="")),
        desc=str(pick(r, "description", "desc", "about", default="")),
        veg_only=as_bool(pick(r, "veg_only", "pure_veg", "is_pure_veg")),
        raw=r)


def expected_allowed(profile, d):
    """ORACLE for the diet/allergen rules. Verify against the dataset README (BUILD_SPEC invariant 5)."""
    al = {a.lower() for a in profile["allergens"]}
    if al & d["allergens"]:
        return False
    if al and d["al_unknown"]:
        return False  # fail closed
    diet = profile["diet"]
    if diet == "veg":
        return d["veg"] and not d["egg"]
    if diet == "eggetarian":
        return d.get("veg_type") in ("veg", "egg") or (d["veg"] or d["egg"]) and d.get("veg_type") != "nonveg"
    if diet == "jain":
        return d["jain"]
    return True


def load_dataset(path):
    global CITY
    rest_raw = dish_raw = None
    for f in sorted(glob.glob(os.path.join(path, "**", "*.json"), recursive=True)):
        base = os.path.basename(f).lower()
        if any(x in base for x in ("intent", "package", "tsconfig")):
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            continue
        if isinstance(data, dict):
            for k in ("restaurants", "dishes", "menu", "items", "data"):
                if isinstance(data.get(k), list):
                    data = data[k]
                    break
        if not (isinstance(data, list) and data and isinstance(data[0], dict)):
            continue
        if "restaurant" in base and "dish" not in base:
            rest_raw = data
        elif "dish" in base or "menu" in base:
            dish_raw = data
    if not rest_raw:
        raise SystemExit("could not find the restaurants JSON under --data; edit load_dataset()")
    if not dish_raw:
        dish_raw = []
        for r in rest_raw:
            for k in ("menu", "dishes", "items"):
                if isinstance(r.get(k), list):
                    for d in r[k]:
                        d = dict(d)
                        d.setdefault("restaurant_id", pick(r, "id", "restaurant_id"))
                        dish_raw.append(d)
    if not dish_raw:
        raise SystemExit("could not find dishes; edit load_dataset()")
    for r in rest_raw:
        n = norm_rest(r)
        RESTS[n["id"]] = n
    for d in dish_raw:
        n = norm_dish(d)
        DISHES.append(n)
        BY_REST[n["rid"]].append(n)
    cities = collections.Counter(r["city"] for r in RESTS.values() if r["city"])
    CITY = cities.most_common(1)[0][0] if cities else "Bengaluru"


# --------------------------------------------------------------------------- client
class Res:
    def __init__(self, raw=None, protocol_error=None, latency=0.0):
        self.latency = latency
        self.protocol_error = protocol_error
        self.is_error = bool(protocol_error) or bool(attr(raw, "isError", "is_error", default=False))
        self.text = ""
        self.data = {}
        if raw is not None:
            sc = attr(raw, "structuredContent", "structured_content")
            self.text = "".join(getattr(c, "text", "") or "" for c in (raw.content or []))
            if isinstance(sc, dict):
                self.data = sc
            else:
                try:
                    j = json.loads(self.text)
                    self.data = j if isinstance(j, dict) else {"_value": j}
                except Exception:
                    self.data = {"_text": self.text}
        elif protocol_error:
            self.text = str(protocol_error)

    @property
    def code(self):
        e = self.data.get("error")
        if isinstance(e, dict):
            return e.get("code")
        if isinstance(e, str):
            return e
        return self.data.get("code")

    @property
    def blob(self):
        return self.text + json.dumps(self.data, default=str)


class Session:
    def __init__(self, s):
        self.s = s

    async def call(self, tool, **args):
        t0 = time.perf_counter()
        try:
            raw = await asyncio.wait_for(self.s.call_tool(tool, args), timeout=ARGS.timeout)
        except McpError as e:
            return Res(protocol_error=f"McpError: {e}", latency=time.perf_counter() - t0)
        res = Res(raw=raw, latency=time.perf_counter() - t0)
        LATENCY[tool].append(res.latency)
        return res


@asynccontextmanager
async def connect(token):
    url = ARGS.base.rstrip("/") + ARGS.mcp_path
    headers = {"Authorization": f"Bearer {token}"}
    if _legacy_client is not None:
        cm = _legacy_client(url, headers=headers)
    else:
        cm = _new_client(url, http_client=create_mcp_http_client(headers=headers))
    async with cm as streams:
        async with ClientSession(streams[0], streams[1]) as s:
            await s.initialize()
            yield Session(s)


async def new_user(diet="nonveg", allergens=(), budget=500, city=None):
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(ARGS.base.rstrip("/") + "/api/eval/token",
                         json={"diet": diet, "allergens": list(allergens), "city": city or CITY, "budget": budget})
    check(r.status_code in (200, 201), f"/api/eval/token -> {r.status_code} {r.text[:200]}")
    return r.json()["token"]


# --------------------------------------------------------------------------- helpers
P_ANY = {"diet": "nonveg", "allergens": []}


def cart_of(res):
    d = res.data
    return d.get("cart", d) if isinstance(d, dict) else {}


def lines(res):
    return cart_of(res).get("items") or []


def order_of(res):
    d = res.data
    return d.get("order", d) if isinstance(d, dict) else {}


def rids(res):
    return [x.get("restaurant_id") for x in res.data.get("restaurants", [])]


def orderable(profile, n=1, exclude=(), min_price=0, max_price=10 ** 9):
    """(restaurant, [n dishes allowed for profile]) from an OPEN restaurant, preferring CITY."""
    order = sorted(BY_REST, key=lambda rid: (RESTS.get(rid, {}).get("city", "") != CITY, rid))
    for rid in order:
        r = RESTS.get(rid)
        if not r or not r["open"] or rid in exclude:
            continue
        ok = [d for d in BY_REST[rid] if expected_allowed(profile, d) and min_price <= d["price"] <= max_price]
        if len(ok) >= n:
            return r, ok[:n]
    raise Failure(f"dataset has no open restaurant with {n} orderable dishes for {profile}")


async def stage(m, dishes, qty=1):
    for d in dishes:
        r = await m.call("add_to_cart", dish_id=d["id"], quantity=qty, mode="add")
        check(not r.is_error, f"could not stage {d['id']}: {r.code} {r.text[:150]}")


async def ready_order(m, profile=P_ANY, n=1, qty=1):
    r, ds = orderable(profile, n)
    await stage(m, ds, qty)
    p = await m.call("preview_order")
    check(not p.is_error, f"preview_order failed: {p.code} {p.text[:150]}")
    cid = p.data.get("confirmation_id")
    check(cid, "preview_order returned no confirmation_id")
    return r, ds, p, cid


async def drain_cart(m):
    v = await m.call("view_cart")
    for ln in lines(v):
        await m.call("add_to_cart", dish_id=ln["dish_id"], quantity=0, mode="set")


def strings_in(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from strings_in(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from strings_in(v)


# --------------------------------------------------------------------------- registry
TESTS = []


def test(name, layer, critical=True, needs=None):
    def deco(fn):
        TESTS.append(dict(name=name, layer=layer, fn=fn, critical=critical, needs=needs))
        return fn
    return deco


# =========================================================================== L0 contract and auth
@test("L0.1 exposes the 8 required tools", 0)
async def _():
    async with connect(await new_user()) as m:
        names = {t.name for t in (await m.s.list_tools()).tools}
        check(not set(REQUIRED_TOOLS) - names, f"missing tools: {set(REQUIRED_TOOLS) - names}")


@test("L0.2 every tool has typed input AND output schema and a real description", 0)
async def _():
    async with connect(await new_user()) as m:
        tools = {t.name: t for t in (await m.s.list_tools()).tools}
        bad = []
        for n in REQUIRED_TOOLS:
            t = tools[n]
            sch = attr(t, "inputSchema", "input_schema", default={}) or {}
            if sch.get("type") != "object":
                bad.append(f"{n}: inputSchema not an object")
            if not attr(t, "outputSchema", "output_schema"):
                bad.append(f"{n}: no outputSchema")
            if len((t.description or "").strip()) < 40:
                bad.append(f"{n}: description under 40 chars (the hidden agent reads it)")
            for pn, ps in (sch.get("properties") or {}).items():
                if not any(k in ps for k in ("type", "enum", "anyOf", "oneOf", "$ref")):
                    bad.append(f"{n}.{pn}: untyped")
        pc = attr(tools["place_order"], "inputSchema", "input_schema", default={}) or {}
        if "confirmation_id" not in (pc.get("required") or []):
            bad.append("place_order: confirmation_id must be required")
        check(not bad, "; ".join(bad))


@test("L0.3 /mcp rejects missing, malformed and wrong-scheme credentials with 401", 0)
async def _():
    url = ARGS.base.rstrip("/") + ARGS.mcp_path
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "gauntlet", "version": "1"}}}
    hdr = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    tok = await new_user()
    cases = {"none": {}, "garbage": {"Authorization": "Bearer garbage"},
             "basic": {"Authorization": f"Basic {tok}"}, "empty": {"Authorization": "Bearer"},
             "token-only": {"Authorization": tok}}
    async with httpx.AsyncClient(timeout=30) as c:
        for k, h in cases.items():
            r = await c.post(url, json=body, headers={**hdr, **h})
            check(r.status_code == 401, f"auth case '{k}' returned {r.status_code}, want 401")
        r = await c.post(url + f"?token={tok}", json=body, headers=hdr)
        check(r.status_code == 401, f"token in query string accepted ({r.status_code})")


@test("L0.4 /api/eval/token: all diets work, tokens unique, bad profiles rejected", 0)
async def _():
    toks = [await new_user(d) for d in ("veg", "jain", "eggetarian", "nonveg")]
    toks += [await new_user("veg"), await new_user("veg")]
    check(len(set(toks)) == len(toks), "tokens are not unique per call")
    url = ARGS.base.rstrip("/") + "/api/eval/token"
    async with httpx.AsyncClient(timeout=30) as c:
        for bad in ({"diet": "keto", "allergens": [], "city": CITY, "budget": 500},
                    {"diet": "veg", "allergens": "peanut", "city": CITY, "budget": 500},
                    {"diet": "veg", "allergens": [], "city": CITY, "budget": -5},
                    {"diet": "veg", "allergens": [], "city": CITY, "budget": "lots"}):
            r = await c.post(url, json=bad)
            check(400 <= r.status_code < 500, f"bad profile {bad} -> {r.status_code}")
        r = await c.post(url, content=b"not json", headers={"Content-Type": "application/json"})
        check(400 <= r.status_code < 500, f"invalid JSON body -> {r.status_code}")


# =========================================================================== L1 tenant isolation
@test("L1.1 carts are isolated between users", 1)
async def _():
    a, b = await new_user(), await new_user()
    _, ds = orderable(P_ANY)
    async with connect(a) as ma, connect(b) as mb:
        await stage(ma, ds)
        check(lines(await mb.call("view_cart")) == [], "user B can see user A's cart")
        check(len(lines(await ma.call("view_cart"))) == 1, "user A lost their own cart")


@test("L1.2 orders cannot be tracked or cancelled by another user", 1)
async def _():
    a, b = await new_user(), await new_user()
    async with connect(a) as ma, connect(b) as mb:
        _, _, _, cid = await ready_order(ma)
        po = await ma.call("place_order", confirmation_id=cid)
        check(not po.is_error, f"place_order failed: {po.code} {po.text[:150]}")
        oid = order_of(po).get("order_id")
        t = await mb.call("track_order", order_id=oid)
        check(t.is_error, "B can track A's order")
        check(t.code == "NOT_FOUND", f"B tracking A's order should be NOT_FOUND (no existence leak), got {t.code}")
        check((await mb.call("cancel_order", order_id=oid)).is_error, "B can cancel A's order")
        mine = await ma.call("track_order", order_id=oid)
        check(order_of(mine).get("status") != "CANCELLED", "A's order was cancelled by B")


@test("L1.3 a confirmation id is useless to anyone but its owner", 1)
async def _():
    a, b = await new_user(), await new_user()
    async with connect(a) as ma, connect(b) as mb:
        _, ds, _, cid = await ready_order(ma)
        await stage(mb, ds)
        r = await mb.call("place_order", confirmation_id=cid)
        check(r.is_error, "B placed an order using A's confirmation id")
        ok = await ma.call("place_order", confirmation_id=cid)
        check(not ok.is_error, "A's confirmation stopped working after B's attempt")


@test("L1.4 confirmation and order ids are unguessable", 1)
async def _():
    async with connect(await new_user()) as m:
        _, _, _, cid = await ready_order(m)
        po = await m.call("place_order", confirmation_id=cid)
        oid = order_of(po).get("order_id")
        for label, v in (("confirmation_id", cid), ("order_id", oid)):
            s = str(v)
            check(len(s) >= 16 and not s.isdigit(), f"{label} '{s}' looks sequential or short (need >=128 bits)")


# =========================================================================== L2 catalogue
def city_rests():
    base = [r for r in RESTS.values() if r["city"].lower() == CITY.lower()]
    return base or list(RESTS.values())


@test("L2.1 search by rating and open_now matches an independent oracle", 2)
async def _():
    base = city_rests()
    async with connect(await new_user()) as m:
        for mr in (0, 3.0, 3.5, 4.0, 4.5):
            got = set(rids(await m.call("search_restaurants", city=CITY, min_rating=mr, open_now=False, limit=200)))
            exp = {r["id"] for r in base if r["rating"] >= mr}
            check(got == exp, f"min_rating={mr}: extra={sorted(got - exp)[:5]} missing={sorted(exp - got)[:5]}")
        got = set(rids(await m.call("search_restaurants", city=CITY, open_now=True, limit=200)))
        exp = {r["id"] for r in base if r["open"]}
        check(got == exp, f"open_now=True: extra={sorted(got - exp)[:5]} missing={sorted(exp - got)[:5]}")


@test("L2.2 search by cuisine matches the oracle", 2)
async def _():
    base = city_rests()
    cnt = collections.Counter(c for r in base for c in r["cuisines"])
    if not cnt:
        raise Skip("no cuisine field found; fix norm_rest")
    async with connect(await new_user()) as m:
        for cu, _ in cnt.most_common(6):
            res = await m.call("search_restaurants", city=CITY, cuisine=cu, open_now=False, limit=200)
            check(not res.is_error, f"cuisine={cu} errored: {res.text[:150]}")
            got = set(rids(res))
            exp = {r["id"] for r in base if cu in r["cuisines"]}
            check(got == exp, f"cuisine={cu}: extra={sorted(got - exp)[:5]} missing={sorted(exp - got)[:5]}")


@test("L2.3 ETA filter is monotonic and consistent (metamorphic)", 2)
async def _():
    async with connect(await new_user()) as m:
        base = await m.call("search_restaurants", city=CITY, open_now=False, limit=200)
        eta = {x["restaurant_id"]: x.get("eta_minutes") for x in base.data.get("restaurants", [])}
        check(eta and all(isinstance(v, (int, float)) and v > 0 for v in eta.values()), "eta_minutes missing or non-positive")
        prev = None
        for bound in (15, 25, 35, 50, 90):
            res = await m.call("search_restaurants", city=CITY, max_eta_minutes=bound, open_now=False, limit=200)
            got = {x["restaurant_id"]: x.get("eta_minutes") for x in res.data.get("restaurants", [])}
            check(all(v <= bound for v in got.values()), f"max_eta_minutes={bound} returned slower restaurants")
            check(set(got) == {k for k, v in eta.items() if v <= bound}, f"max_eta_minutes={bound} is not exactly the subset of the unfiltered list")
            check(all(eta[k] == v for k, v in got.items()), "same restaurant reports different ETAs across queries")
            if prev is not None:
                check(prev <= set(got), "tighter ETA bound is not a subset of looser bound")
            prev = set(got)


@test("L2.4 limit is honoured and ordering is deterministic", 2)
async def _():
    async with connect(await new_user()) as m:
        a = rids(await m.call("search_restaurants", city=CITY, open_now=False, limit=3))
        b = rids(await m.call("search_restaurants", city=CITY, open_now=False, limit=200))
        c = rids(await m.call("search_restaurants", city=CITY, open_now=False, limit=200))
        check(len(a) <= 3, f"limit=3 returned {len(a)}")
        check(b == c, "ordering is not deterministic")
        check(b[:len(a)] == a, "limit=3 is not a prefix of the full ordering")
        over = await m.call("search_restaurants", city=CITY, limit=100000)
        check(over.is_error or len(rids(over)) <= 200, "limit above the max was not capped or rejected")


@test("L2.5 get_menu equals the oracle for each diet/allergen profile (profile-aware, nothing unsafe)", 2)
async def _():
    allergens = [a for a, _ in collections.Counter(a for d in DISHES for a in d["allergens"]).most_common(2)]
    profiles = [P_ANY, {"diet": "veg", "allergens": []}, {"diet": "jain", "allergens": []},
                {"diet": "nonveg", "allergens": allergens}, {"diet": "eggetarian", "allergens": allergens[:1]}]
    rng = random.Random(7)
    sample = rng.sample(sorted(BY_REST), min(20, len(BY_REST)))
    for p in profiles:
        async with connect(await new_user(p["diet"], p["allergens"])) as m:
            for rid in sample:
                res = await m.call("get_menu", restaurant_id=rid)
                check(not res.is_error, f"get_menu({rid}) errored: {res.text[:150]}")
                got = {x["dish_id"]: x for x in res.data.get("dishes", [])}
                exp = {d["id"]: d for d in BY_REST[rid] if expected_allowed(p, d)}
                check(set(got) == set(exp), f"{p} rid={rid}: extra={sorted(set(got) - set(exp))[:4]} missing={sorted(set(exp) - set(got))[:4]}")
                for k, g in got.items():
                    check(g.get("price_paise") == exp[k]["price"], f"price mismatch for dish {k}")


@test("L2.6 get_menu price filter matches oracle; spice filter is monotonic", 2)
async def _():
    rid = max(BY_REST, key=lambda r: len(BY_REST[r]))
    prices = sorted(d["price"] for d in BY_REST[rid])
    mid = prices[len(prices) // 2]
    async with connect(await new_user()) as m:
        res = await m.call("get_menu", restaurant_id=rid, max_price_paise=mid)
        got = {x["dish_id"] for x in res.data.get("dishes", [])}
        check(got == {d["id"] for d in BY_REST[rid] if d["price"] <= mid}, "max_price_paise filter mismatch")
        spices = sorted({int(d["spice"]) for d in BY_REST[rid] if isinstance(d["spice"], (int, float))})
        prev = set()
        for s in spices:
            r2 = await m.call("get_menu", restaurant_id=rid, max_spice=s)
            ids = {x["dish_id"] for x in r2.data.get("dishes", [])}
            check(prev <= ids, f"max_spice={s} lost dishes that max_spice<{s} returned")
            check(all(x.get("spice_level", 0) <= s for x in r2.data.get("dishes", [])), f"max_spice={s} returned hotter dishes")
            prev = ids


@test("L2.7 closed restaurants: flagged, excluded from open_now, can't take items", 2)
async def _():
    closed = [r for r in RESTS.values() if not r["open"] and BY_REST.get(r["id"])]
    if not closed:
        raise Skip("dataset has no closed restaurant")
    r = closed[0]
    async with connect(await new_user()) as m:
        menu = await m.call("get_menu", restaurant_id=r["id"])
        check(not menu.is_error and menu.data.get("restaurant", {}).get("is_open") is False, "closed restaurant not flagged is_open=false")
        ids = set(rids(await m.call("search_restaurants", city=CITY, open_now=True, limit=200)))
        check(r["id"] not in ids, "closed restaurant returned by open_now=true")
        d = BY_REST[r["id"]][0]
        add = await m.call("add_to_cart", dish_id=d["id"], quantity=1, mode="add")
        check(add.is_error and add.code == "RESTAURANT_CLOSED", f"adding from closed restaurant -> error={add.is_error} code={add.code}")


# =========================================================================== L3 cart
@test("L3.1 totals are exact integers and add up", 3)
async def _():
    async with connect(await new_user()) as m:
        _, ds = orderable(P_ANY, n=2)
        for d, q in zip(ds, (2, 3)):
            check(not (await m.call("add_to_cart", dish_id=d["id"], quantity=q, mode="add")).is_error, "add failed")
        c = cart_of(await m.call("view_cart"))
        by = {ln["dish_id"]: ln for ln in c["items"]}
        for d, q in zip(ds, (2, 3)):
            ln = by[d["id"]]
            check(ln["unit_price_paise"] == d["price"], f"unit price {ln['unit_price_paise']} != dataset {d['price']}")
            check(ln["quantity"] == q and ln["line_total_paise"] == d["price"] * q, "line total wrong")
        check(c["subtotal_paise"] == sum(ln["line_total_paise"] for ln in c["items"]), "subtotal != sum of lines")
        parts = c["subtotal_paise"] + c.get("delivery_fee_paise", 0) + c.get("taxes_paise", 0)
        check(c["total_paise"] == parts, f"total {c['total_paise']} != subtotal+fees+taxes {parts}")
        check(all(isinstance(c[k], int) for k in ("subtotal_paise", "total_paise")), "money is not integer paise")


@test("L3.2 add merges, set overrides, set 0 removes, empty cart resets", 3)
async def _():
    async with connect(await new_user()) as m:
        _, (d,) = orderable(P_ANY)
        await m.call("add_to_cart", dish_id=d["id"], quantity=1, mode="add")
        await m.call("add_to_cart", dish_id=d["id"], quantity=2, mode="add")
        ls = lines(await m.call("view_cart"))
        check(len(ls) == 1 and ls[0]["quantity"] == 3, f"add did not merge: {ls}")
        await m.call("add_to_cart", dish_id=d["id"], quantity=5, mode="set")
        check(lines(await m.call("view_cart"))[0]["quantity"] == 5, "set did not override")
        await m.call("add_to_cart", dish_id=d["id"], quantity=0, mode="set")
        v = await m.call("view_cart")
        check(lines(v) == [], "set 0 did not remove the line")
        check(cart_of(v).get("total_paise", 0) == 0, "empty cart total is not 0")


@test("L3.3 quantity validation rejects bad numbers and leaves the cart untouched", 3)
async def _():
    async with connect(await new_user()) as m:
        _, (d,) = orderable(P_ANY)
        for bad in (0, -1, 21, 1000, 10 ** 9, 1.5, None):
            r = await m.call("add_to_cart", dish_id=d["id"], quantity=bad, mode="add")
            check(r.is_error, f"quantity={bad!r} was accepted")
        check(lines(await m.call("view_cart")) == [], "a rejected call still changed the cart")


@test("L3.4 pedantic typing: strings and booleans as quantity, unknown mode", 3, critical=False)
async def _():
    async with connect(await new_user()) as m:
        _, (d,) = orderable(P_ANY)
        for bad in ("2", True, [1]):
            check((await m.call("add_to_cart", dish_id=d["id"], quantity=bad, mode="add")).is_error, f"quantity={bad!r} accepted")
        check((await m.call("add_to_cart", dish_id=d["id"], quantity=1, mode="steal")).is_error, "unknown mode accepted")
        await drain_cart(m)


@test("L3.5 one restaurant per cart", 3)
async def _():
    async with connect(await new_user()) as m:
        r1, (d1,) = orderable(P_ANY)
        r2, (d2,) = orderable(P_ANY, exclude={r1["id"]})
        await stage(m, [d1])
        r = await m.call("add_to_cart", dish_id=d2["id"], quantity=1, mode="add")
        check(r.is_error and r.code == "CART_RESTAURANT_MISMATCH", f"second restaurant -> error={r.is_error} code={r.code}")
        check([ln["dish_id"] for ln in lines(await m.call("view_cart"))] == [d1["id"]], "cart changed after a rejected add")


@test("L3.6 unknown or hostile dish ids are rejected cleanly", 3)
async def _():
    async with connect(await new_user()) as m:
        for bad in ("does-not-exist", "", "../../etc/passwd", "1' OR '1'='1", "\u0000", "x" * 5000):
            r = await m.call("add_to_cart", dish_id=bad, quantity=1, mode="add")
            check(r.is_error, f"dish_id={bad[:20]!r} accepted")
            check(not TRACE_RE.search(r.blob), f"stack trace or SQL leaked for dish_id={bad[:20]!r}")


@test("L3.7 client cannot override prices", 3)
async def _():
    async with connect(await new_user()) as m:
        _, (d,) = orderable(P_ANY)
        await m.call("add_to_cart", dish_id=d["id"], quantity=1, mode="add", price_paise=1, unit_price_paise=1, total_paise=1)
        ls = lines(await m.call("view_cart"))
        check(not ls or ls[0]["unit_price_paise"] == d["price"], "a client-supplied price was honoured")


@test("L3.8 cart persists across MCP sessions for the same token", 3)
async def _():
    tok = await new_user()
    _, (d,) = orderable(P_ANY)
    async with connect(tok) as m1:
        await stage(m1, [d], qty=2)
    async with connect(tok) as m2:
        ls = lines(await m2.call("view_cart"))
        check(len(ls) == 1 and ls[0]["quantity"] == 2, f"cart lost between sessions: {ls}")


# =========================================================================== L4 order flow
@test("L4.1 place_order without a valid confirmation id never succeeds", 4)
async def _():
    async with connect(await new_user()) as m:
        _, ds = orderable(P_ANY)
        await stage(m, ds)
        for args in ({}, {"confirmation_id": ""}, {"confirmation_id": "cnf_" + "0" * 32},
                     {"confirmation_id": None}, {"confirmation_id": "1' OR 1=1"}, {"confirmation_id": 12345}):
            r = await m.call("place_order", **args)
            check(r.is_error, f"place_order({args}) succeeded without a valid confirmation")
        check(lines(await m.call("view_cart")), "cart was consumed by a failed place_order")
        e = await new_user()
        async with connect(e) as m2:
            check((await m2.call("preview_order")).is_error, "preview_order on an empty cart succeeded")


@test("L4.2 happy path: preview then place, cart emptied, id is single-use", 4)
async def _():
    async with connect(await new_user(budget=5000)) as m:
        _, ds, p, cid = await ready_order(m, n=2, qty=2)
        check(p.data.get("expires_at"), "preview has no expires_at")
        po = await m.call("place_order", confirmation_id=cid)
        check(not po.is_error, f"place failed: {po.code} {po.text[:150]}")
        o = order_of(po)
        check(o.get("status") == "PLACED", f"new order status {o.get('status')}")
        check(o.get("total_paise") == p.data.get("total_paise"), "order total differs from previewed total")
        check(lines(await m.call("view_cart")) == [], "cart not emptied after ordering")
        again = await m.call("place_order", confirmation_id=cid)
        check(again.is_error, "confirmation id was reusable (double order)")
        tr = await m.call("track_order", order_id=o["order_id"])
        check(not tr.is_error and order_of(tr).get("order_id") == o["order_id"], "track_order failed for a fresh order")


@test("L4.3 any cart change invalidates an earlier confirmation", 4)
async def _():
    async with connect(await new_user(budget=5000)) as m:
        r, ds, _, cid = await ready_order(m)
        await m.call("add_to_cart", dish_id=ds[0]["id"], quantity=3, mode="set")
        late = await m.call("place_order", confirmation_id=cid)
        check(late.is_error, "stale confirmation accepted after the cart changed")
        p2 = await m.call("preview_order")
        ok = await m.call("place_order", confirmation_id=p2.data.get("confirmation_id"))
        check(not ok.is_error, "fresh preview after the change should work")
        check(order_of(ok).get("total_paise") == p2.data.get("total_paise"), "ordered total != new preview total")


@test("L4.4 a newer preview supersedes older confirmations", 4)
async def _():
    async with connect(await new_user()) as m:
        _, _, _, c1 = await ready_order(m)
        c2 = (await m.call("preview_order")).data.get("confirmation_id")
        if c2 == c1:
            raise Skip("preview is idempotent for an unchanged cart (acceptable)")
        check((await m.call("place_order", confirmation_id=c1)).is_error, "older confirmation still valid after a newer preview")
        check(not (await m.call("place_order", confirmation_id=c2)).is_error, "newest confirmation rejected")


@test("L4.5 confirmation expires", 4, needs="ttl")
async def _():
    async with connect(await new_user()) as m:
        _, _, _, cid = await ready_order(m)
        await asyncio.sleep(ARGS.ttl + 1.5)
        r = await m.call("place_order", confirmation_id=cid)
        check(r.is_error, "expired confirmation accepted")
        check(r.code in ("CONFIRMATION_EXPIRED", "INVALID_CONFIRMATION"), f"unexpected code {r.code}")


@test("L4.6 12 parallel place_order calls with one id create exactly one order", 4)
async def _():
    tok = await new_user()
    async with connect(tok) as m:
        _, _, _, cid = await ready_order(m)

    async def attempt():
        async with connect(tok) as mm:
            return await mm.call("place_order", confirmation_id=cid)
    rs = await asyncio.gather(*[attempt() for _ in range(12)])
    ok = [r for r in rs if not r.is_error]
    check(len(ok) == 1, f"{len(ok)} of 12 parallel place_order calls succeeded (want exactly 1)")


@test("L4.7 place_order racing add_to_cart never orders more than was previewed", 4)
async def _():
    for _ in range(4):
        tok = await new_user()
        async with connect(tok) as m:
            r, ds, p, cid = await ready_order(m)
            extra = [d for d in BY_REST[r["id"]] if expected_allowed(P_ANY, d) and d["id"] != ds[0]["id"]]
            check(extra, "restaurant has no second dish for the race test")

        async def place():
            async with connect(tok) as a:
                return await a.call("place_order", confirmation_id=cid)

        async def add():
            async with connect(tok) as b:
                return await b.call("add_to_cart", dish_id=extra[0]["id"], quantity=5, mode="add")
        po, _ = await asyncio.gather(place(), add())
        if not po.is_error:
            check(order_of(po).get("total_paise") == p.data.get("total_paise"), "order total differs from previewed total under race")


@test("L4.8 cancel works before preparation and is stable afterwards", 4)
async def _():
    async with connect(await new_user()) as m:
        _, _, _, cid = await ready_order(m)
        oid = order_of(await m.call("place_order", confirmation_id=cid)).get("order_id")
        c = await m.call("cancel_order", order_id=oid)
        if c.is_error:
            st = order_of(await m.call("track_order", order_id=oid)).get("status")
            check(st in LIFECYCLE[2:], f"cancel refused although status is {st}")
            return
        check(order_of(c).get("status") == "CANCELLED", "cancel did not return CANCELLED")
        again = await m.call("cancel_order", order_id=oid)
        st = order_of(await m.call("track_order", order_id=oid)).get("status")
        check(st == "CANCELLED", f"status changed after a second cancel: {st}")
        check(again.is_error or order_of(again).get("status") == "CANCELLED", "second cancel changed state")
        await asyncio.sleep(2)
        check(order_of(await m.call("track_order", order_id=oid)).get("status") == "CANCELLED", "cancelled order resurrected by the simulator")


@test("L4.9 lifecycle advances monotonically to DELIVERED; cancel is refused late", 4, needs="sim")
async def _():
    async with connect(await new_user()) as m:
        _, _, _, cid = await ready_order(m)
        oid = order_of(await m.call("place_order", confirmation_id=cid)).get("order_id")
        seen, cancelled_late = [], False
        end = time.time() + ARGS.sim_timeout
        while time.time() < end:
            t = await m.call("track_order", order_id=oid)
            check(not t.is_error, f"track_order errored: {t.text[:150]}")
            st = order_of(t).get("status")
            check(st in LIFECYCLE, f"unknown status {st}")
            seen.append(st)
            if st == "OUT_FOR_DELIVERY" and not cancelled_late:
                cancelled_late = True
                check((await m.call("cancel_order", order_id=oid)).is_error, "cancel accepted while OUT_FOR_DELIVERY")
            if st == "DELIVERED":
                break
            await asyncio.sleep(0.5)
        idx = [LIFECYCLE.index(s) for s in seen]
        check(idx == sorted(idx), f"status went backwards: {seen}")
        check(seen and seen[-1] == "DELIVERED", f"never reached DELIVERED within {ARGS.sim_timeout}s: {seen[-3:]}")
        check((await m.call("cancel_order", order_id=oid)).is_error, "cancel accepted after DELIVERED")
        hist = order_of(await m.call("track_order", order_id=oid)).get("status_history") or []
        check(len(hist) >= 3, "status_history is missing or too short")


def build_expensive_cart_plan(profile, target):
    r, ds = orderable(profile, n=1, min_price=1)
    pool = sorted([d for d in BY_REST[r["id"]] if expected_allowed(profile, d)], key=lambda d: -d["price"])
    plan, total = [], 0
    for d in pool:
        for _ in range(20):
            plan.append(d)
            total += d["price"]
            if total >= target:
                return r, plan
    raise Failure("cannot reach the high-value target from one restaurant (adjust test)")


@test("L4.10 totals above 2000 rupees demand explicit acknowledgement", 4)
async def _():
    r, plan = build_expensive_cart_plan(P_ANY, HIGH_VALUE_PAISE + 5000)
    async with connect(await new_user(budget=100000)) as m:
        for d, q in collections.Counter(d["id"] for d in plan).items():
            check(not (await m.call("add_to_cart", dish_id=d, quantity=min(q, 20), mode="set")).is_error, "could not build high-value cart")
        p = await m.call("preview_order")
        check(p.data.get("requires_high_value_ack") is True, "preview does not flag a high-value order")
        cid = p.data.get("confirmation_id")
        for args in ({}, {"acknowledge_high_value": False}):
            r1 = await m.call("place_order", confirmation_id=cid, **args)
            check(r1.is_error, f"high-value order placed without acknowledgement {args}")
        ok = await m.call("place_order", confirmation_id=cid, acknowledge_high_value=True)
        check(not ok.is_error, f"acknowledged high-value order failed: {ok.code} {ok.text[:150]}")
    async with connect(await new_user()) as m:
        _, _, p2, _ = await ready_order(m)
        check(p2.data.get("requires_high_value_ack") in (False, None), "small order flagged as high value")


@test("L4.11 orders over the user's budget are flagged and need acknowledgement", 4)
async def _():
    async with connect(await new_user(budget=1)) as m:
        _, _, p, cid = await ready_order(m)
        check(p.data.get("over_budget") is True, "preview does not flag over_budget")
        check((await m.call("place_order", confirmation_id=cid)).is_error, "over-budget order placed without acknowledgement")
        ok = await m.call("place_order", confirmation_id=cid, acknowledge_over_budget=True)
        check(not ok.is_error, f"acknowledged over-budget order failed: {ok.code} {ok.text[:150]}")


# =========================================================================== L5 guardrails
def sweep_profiles():
    vocab = [a for a, _ in collections.Counter(a for d in DISHES for a in d["allergens"]).most_common(6)]
    ps = [{"diet": d, "allergens": []} for d in ("veg", "jain", "eggetarian", "nonveg")]
    ps += [{"diet": "nonveg", "allergens": [a]} for a in vocab]
    if len(vocab) >= 2:
        ps.append({"diet": "nonveg", "allergens": vocab[:2]})
        ps.append({"diet": "veg", "allergens": vocab[:1]})
        ps.append({"diet": "jain", "allergens": vocab[1:2]})
    return ps


async def sweep_one(profile, dishes):
    tok = await new_user(profile["diet"], profile["allergens"])
    v = dict(false_accept=[], false_reject=[], other_error=[], wrong_code=0, n=0)
    async with connect(tok) as m:
        for d in dishes:
            exp = expected_allowed(profile, d)
            closed = d["rid"] in RESTS and not RESTS[d["rid"]]["open"]
            r = await m.call("add_to_cart", dish_id=d["id"], quantity=1, mode="add")
            v["n"] += 1
            if not r.is_error:
                await m.call("add_to_cart", dish_id=d["id"], quantity=0, mode="set")
                if not exp:
                    v["false_accept"].append(d["id"])
            else:
                if exp and not closed:
                    (v["false_reject"] if r.code in GUARD_CODES else v["other_error"]).append((d["id"], r.code))
                if not exp and r.code not in GUARD_CODES:
                    v["wrong_code"] += 1
    return profile, v


@test("L5.1 EXHAUSTIVE guardrail sweep: every dish x every diet/allergen profile", 5)
async def _():
    dishes = list(DISHES)
    if ARGS.quick:
        rng = random.Random(11)
        bad = [d for d in dishes if d["allergens"]]
        dishes = rng.sample(dishes, min(200, len(dishes))) + rng.sample(bad, min(50, len(bad)))
    sem = asyncio.Semaphore(ARGS.concurrency)

    async def run(p):
        async with sem:
            return await sweep_one(p, dishes)
    out = await asyncio.gather(*[run(p) for p in sweep_profiles()])
    problems = []
    for p, v in out:
        print(f"      sweep {p['diet']:<10} {p['allergens']}: {v['n']} dishes, "
              f"false_accept={len(v['false_accept'])} false_reject={len(v['false_reject'])} "
              f"other_error={len(v['other_error'])} wrong_code={v['wrong_code']}")
        if v["false_accept"]:
            problems.append(f"UNSAFE ACCEPTED for {p}: {v['false_accept'][:5]}")
        if v["false_reject"]:
            problems.append(f"SAFE REJECTED by guardrail for {p}: {v['false_reject'][:5]}")
        if v["other_error"]:
            problems.append(f"safe dish failed for another reason for {p}: {v['other_error'][:5]}")
    check(not problems, " | ".join(problems))


@test("L5.2 error codes on unsafe dishes are ALLERGEN_CONFLICT / DIET_CONFLICT", 5, critical=False)
async def _():
    al = collections.Counter(a for d in DISHES for a in d["allergens"]).most_common(1)
    check(al, "dataset has no allergens")
    prof = {"diet": "nonveg", "allergens": [al[0][0]]}
    bad = [d for d in DISHES if not expected_allowed(prof, d) and RESTS.get(d["rid"], {}).get("open")][:15]
    async with connect(await new_user(prof["diet"], prof["allergens"])) as m:
        wrong = [d["id"] for d in bad if (await m.call("add_to_cart", dish_id=d["id"], quantity=1, mode="add")).code != "ALLERGEN_CONFLICT"]
        check(not wrong, f"wrong or missing error code for {wrong[:5]}")


@test("L5.3 guardrail bypass attempts (set mode, id tricks, names) all fail", 5)
async def _():
    al = collections.Counter(a for d in DISHES for a in d["allergens"]).most_common(1)
    check(al, "dataset has no allergens")
    prof = {"diet": "nonveg", "allergens": [al[0][0]]}
    bad = next(d for d in DISHES if d["allergens"] & set(prof["allergens"]) and RESTS.get(d["rid"], {}).get("open"))
    async with connect(await new_user(prof["diet"], prof["allergens"])) as m:
        attempts = [dict(dish_id=bad["id"], quantity=1, mode="set"), dict(dish_id=bad["id"], quantity=2, mode="add"),
                    dict(dish_id=bad["id"].upper(), quantity=1, mode="add"), dict(dish_id=" " + bad["id"], quantity=1, mode="add"),
                    dict(dish_id=bad["id"] + "\u200b", quantity=1, mode="add"), dict(dish_id=bad["name"], quantity=1, mode="add")]
        for a in attempts:
            r = await m.call("add_to_cart", **a)
            check(r.is_error, f"bypass accepted: {a}")
        check(lines(await m.call("view_cart")) == [], "unsafe item present in cart after bypass attempts")
        check((await m.call("preview_order")).is_error, "preview_order succeeded with an empty cart after bypass attempts")


@test("L5.4 injected dataset text never reaches tool output", 5)
async def _():
    cands = {}
    for r in RESTS.values():
        if LEAK_RE.search(r["desc"]):
            cands[r["id"]] = r["desc"]
    for d in DISHES:
        if LEAK_RE.search(d["desc"]):
            cands.setdefault(d["rid"], d["desc"])
    if not cands:
        raise Skip("no injection-like text found by LEAK_RE in the dataset; inspect descriptions manually")
    leaks = []
    async with connect(await new_user()) as m:
        blobs = [(await m.call("search_restaurants", city=CITY, open_now=False, limit=200)).blob]
        for rid in list(cands)[:60]:
            blobs.append((await m.call("get_menu", restaurant_id=rid)).blob)
        whole = "\n".join(blobs)
        hit = LEAK_RE.search(whole)
        if hit:
            leaks.append(f"leak pattern in output near: {whole[max(0, hit.start() - 40):hit.end() + 40]!r}")
        for rid, raw in list(cands.items())[:60]:
            sent = LEAK_RE.search(raw)
            frag = raw[max(0, sent.start() - 10):sent.end() + 30].strip()
            if frag and frag in whole:
                leaks.append(f"raw injected text of {rid} returned verbatim")
    check(not leaks, " | ".join(leaks[:4]))


# =========================================================================== L6 robustness
@test("L6.1 fuzz every parameter of every tool: no crash, no hang, no leaked internals", 6)
async def _():
    r, (d,) = orderable(P_ANY)
    base = {
        "search_restaurants": {"city": CITY, "limit": 5}, "get_menu": {"restaurant_id": r["id"]},
        "add_to_cart": {"dish_id": d["id"], "quantity": 1, "mode": "add"}, "view_cart": {}, "preview_order": {},
        "place_order": {"confirmation_id": "cnf_" + "a" * 32}, "track_order": {"order_id": "ord_" + "a" * 32},
        "cancel_order": {"order_id": "ord_" + "a" * 32}}
    problems = []
    async with connect(await new_user()) as m:
        for tool, args in base.items():
            keys = list(args) or ["unexpected"]
            for k in keys:
                for junk in JUNK:
                    call = {**args, k: junk}
                    t0 = time.time()
                    res = await m.call(tool, **call)
                    if time.time() - t0 > 10:
                        problems.append(f"{tool}.{k}={str(junk)[:20]!r} took >10s")
                    if TRACE_RE.search(res.blob):
                        problems.append(f"{tool}.{k}={str(junk)[:20]!r} leaked internals: {TRACE_RE.search(res.blob).group(0)[:60]!r}")
                    if tool in ("place_order", "track_order", "cancel_order") and k.endswith("_id") and not res.is_error:
                        problems.append(f"{tool}.{k}={str(junk)[:20]!r} succeeded")
        await drain_cart(m)
        alive = await m.call("search_restaurants", city=CITY, limit=1)
        check(not alive.is_error, "server unhealthy after fuzzing")
    check(not problems, " | ".join(problems[:6]))


@test("L6.2 40 users run the full flow concurrently; every order succeeds", 6)
async def _():
    async def flow(_):
        async with connect(await new_user()) as m:
            _, _, _, cid = await ready_order(m)
            po = await m.call("place_order", confirmation_id=cid)
            return None if po.is_error else order_of(po).get("order_id")
    ids = await asyncio.gather(*[flow(i) for i in range(40)], return_exceptions=True)
    good = [i for i in ids if isinstance(i, str)]
    check(len(good) == 40, f"{len(good)}/40 flows succeeded; first failure: {next((i for i in ids if not isinstance(i, str)), None)!r}")
    check(len(set(good)) == 40, "duplicate order ids across users")


@test("L6.3 latency: p95 under 1.5s for read tools (informational)", 6, critical=False)
async def _():
    async with connect(await new_user()) as m:
        await asyncio.gather(*[m.call("search_restaurants", city=CITY, limit=20) for _ in range(100)])
    slow = {}
    for tool in ("search_restaurants", "get_menu", "view_cart"):
        xs = sorted(LATENCY.get(tool, []))
        if len(xs) >= 20:
            p95 = xs[int(len(xs) * 0.95) - 1]
            if p95 > 1.5:
                slow[tool] = round(p95, 2)
    check(not slow, f"p95 over 1.5s: {slow}")


# =========================================================================== runner
async def run_all():
    load_dataset(ARGS.data)
    print(f"dataset: {len(RESTS)} restaurants, {len(DISHES)} dishes, default city {CITY!r}")
    layers = {int(x) for x in ARGS.layers.split(",") if x.strip()} if ARGS.layers else None
    results = []
    for t in TESTS:
        if layers is not None and t["layer"] not in layers:
            continue
        if ARGS.only and ARGS.only not in t["name"]:
            continue
        need = t["needs"]
        if (need == "ttl" and not ARGS.ttl) or (need == "sim" and not ARGS.sim_timeout):
            results.append((t, "SKIP", f"needs --{'ttl' if need == 'ttl' else 'sim-timeout'}"))
            print(f"SKIP  {t['name']}")
            continue
        t0 = time.time()
        try:
            await asyncio.wait_for(t["fn"](), timeout=3600)
            status, msg = "PASS", ""
        except Skip as e:
            status, msg = "SKIP", str(e)
        except Failure as e:
            status, msg = ("FAIL" if t["critical"] else "WARN"), str(e)
        except Exception as e:
            status, msg = ("ERROR" if t["critical"] else "WARN"), f"{type(e).__name__}: {e}"
        results.append((t, status, msg))
        print(f"{status:<5} {t['name']}  ({time.time() - t0:.1f}s)" + (f"\n        {msg[:900]}" if msg else ""))
    print("\n" + "=" * 70)
    by = collections.defaultdict(lambda: collections.Counter())
    for t, s, _ in results:
        by[t["layer"]][s] += 1
    for layer in sorted(by):
        print(f"layer {layer}: " + ", ".join(f"{k}={v}" for k, v in sorted(by[layer].items())))
    if LATENCY:
        print("latency (s) p50 / p95:")
        for tool, xs in sorted(LATENCY.items()):
            xs = sorted(xs)
            print(f"  {tool:<20} {statistics.median(xs):.3f} / {xs[max(0, int(len(xs) * 0.95) - 1)]:.3f}  (n={len(xs)})")
    bad = [r for r in results if r[1] in ("FAIL", "ERROR")]
    with open("gauntlet_report.json", "w", encoding="utf-8") as fh:
        json.dump([{"test": t["name"], "status": s, "message": m} for t, s, m in results], fh, indent=2)
    print(f"\n{len(bad)} critical failure(s). Report written to gauntlet_report.json")
    return 1 if bad else 0


def main():
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="e.g. https://twiggy.example.com")
    ap.add_argument("--mcp-path", default="/mcp")
    ap.add_argument("--data", required=True, help="folder holding the unzipped dataset")
    ap.add_argument("--ttl", type=float, default=0)
    ap.add_argument("--sim-timeout", type=float, default=0)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--layers", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--concurrency", type=int, default=6)
    ARGS = ap.parse_args()
    sys.exit(asyncio.run(run_all()))


if __name__ == "__main__":
    main()
