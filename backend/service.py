"""What: Shared auth, commerce, order confirmation, lifecycle simulator, and suggestions logic.
Why: Single source of truth consumed by both REST endpoints and MCP tools.
Invariants: Tenant-scoped queries; atomic confirmation consumption; integer paise; strict input validation."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from backend.config import (
    CANCELLABLE_STATES,
    CITY_CENTERS,
    CONFIRMATION_TTL_SECONDS,
    DEFAULT_BUDGET_PAISE,
    DEFAULT_CITY,
    HIGH_VALUE_PAISE,
    LIFECYCLE,
    MAX_QTY_PER_LINE,
    SIM_SPEED,
    STAGE_SECONDS,
    VALID_DIETS,
)
from backend.db import DBConn, fmt_ts, now_utc, parse_ts, read_conn, tx
from backend.guardrails import (
    DomainError,
    check_dish_safety,
    compute_delivery_fee_paise,
    compute_eta_minutes,
    compute_taxes_paise,
    haversine_km,
    is_dish_safe,
    normalize_allergens,
)


def _new_id(prefix: str, nbytes: int = 16) -> str:
    """Random >=128-bit ID (e.g. cnf_ + 32 hex chars)."""
    return f"{prefix}_{secrets.token_hex(nbytes)}"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=2**14, r=8, p=1)
    return f"{salt}${dk.hex()}"


def _verify_password(password: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, expected = stored.split("$", 1)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=2**14, r=8, p=1)
    return hmac.compare_digest(dk.hex(), expected)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _city_coords(city: str) -> tuple[str, float, float]:
    for name, coords in CITY_CENTERS.items():
        if name.lower() == (city or "").strip().lower():
            return name, coords[0], coords[1]
    return DEFAULT_CITY, *CITY_CENTERS[DEFAULT_CITY]


def public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": row["id"],
        "email": row["email"],
        "diet": row["diet"],
        "allergens": normalize_allergens(row["allergens_json"]) or [],
        "city": row["city"],
        "address": row["address"],
        "lat": float(row["lat"]),
        "lng": float(row["lng"]),
        "budget_paise": int(row["budget_paise"]),
        "budget_rupees": int(row["budget_paise"]) // 100,
    }


def _issue_token(conn: DBConn, user_id: str, kind: str) -> str:
    raw_token = f"twg_{secrets.token_urlsafe(32)}"
    conn.execute(
        "INSERT INTO tokens (token_hash, user_id, kind, created_at) VALUES (%s, %s, %s, %s)",
        (_hash_token(raw_token), user_id, kind, fmt_ts()),
    )
    return raw_token


def _validate_profile_fields(diet: Any, allergens: Any, city: Any, budget_rupees: Any) -> tuple[str, list[str], str, float, float, int]:
    if not isinstance(diet, str) or diet.strip().lower() not in VALID_DIETS:
        raise DomainError("VALIDATION", f"diet must be one of {sorted(VALID_DIETS)}.")
    diet_clean = diet.strip().lower()

    if allergens is None:
        al_list: list[str] = []
    elif isinstance(allergens, list) and all(isinstance(x, str) for x in allergens):
        al_list = normalize_allergens(allergens) or []
    else:
        raise DomainError("VALIDATION", "allergens must be a list of strings.")

    city_clean, lat, lng = _city_coords(city if isinstance(city, str) else DEFAULT_CITY)

    if budget_rupees is None:
        budget_paise = DEFAULT_BUDGET_PAISE
    elif isinstance(budget_rupees, (int, float)) and not isinstance(budget_rupees, bool) and budget_rupees >= 0:
        if budget_rupees > 10_000_000:
            raise DomainError("VALIDATION", "budget is unrealistically large.")
        budget_paise = round(float(budget_rupees) * 100)
    else:
        raise DomainError("VALIDATION", "budget must be a non-negative number in rupees.")

    return diet_clean, al_list, city_clean, lat, lng, int(budget_paise)


def create_eval_user(diet: Any, allergens: Any = None, city: Any = None, budget: Any = None) -> tuple[str, dict[str, Any]]:
    diet_clean, al_list, city_clean, lat, lng, budget_paise = _validate_profile_fields(
        diet, allergens, city, budget
    )
    uid = _new_id("usr", 12)
    with tx() as conn:
        conn.execute(
            """INSERT INTO users
               (id, email, password_hash, diet, allergens_json, city, address, lat, lng, budget_paise, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                uid, None, None, diet_clean, json.dumps(al_list), city_clean,
                f"MG Road, {city_clean}", lat, lng, budget_paise, fmt_ts(),
            ),
        )
        conn.execute("INSERT INTO carts (user_id, restaurant_id, version) VALUES (%s, NULL, 1)", (uid,))
        token = _issue_token(conn, uid, "eval")
        row = conn.fetchone("SELECT * FROM users WHERE id = %s", (uid,))
    return token, public_user(row)


def signup_user(
    email: str,
    password: str,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = DEFAULT_CITY,
    address: str = "",
    budget: float = 1000,
) -> tuple[str, dict[str, Any]]:
    email_clean = (email or "").strip().lower()
    if "@" not in email_clean or len(email_clean) > 120:
        raise DomainError("VALIDATION", "Provide a valid email address.")
    if not isinstance(password, str) or len(password) < 6:
        raise DomainError("VALIDATION", "Password must be at least 6 characters.")
    diet_clean, al_list, city_clean, lat, lng, budget_paise = _validate_profile_fields(
        diet, allergens or [], city, budget
    )
    addr_clean = (address or f"City Centre, {city_clean}").strip()[:200]
    uid = _new_id("usr", 12)
    with tx() as conn:
        if conn.fetchone("SELECT id FROM users WHERE email = %s", (email_clean,)):
            raise DomainError("VALIDATION", "An account with this email already exists.")
        conn.execute(
            """INSERT INTO users
               (id, email, password_hash, diet, allergens_json, city, address, lat, lng, budget_paise, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (
                uid, email_clean, _hash_password(password), diet_clean, json.dumps(al_list),
                city_clean, addr_clean, lat, lng, budget_paise, fmt_ts(),
            ),
        )
        conn.execute("INSERT INTO carts (user_id, restaurant_id, version) VALUES (%s, NULL, 1)", (uid,))
        token = _issue_token(conn, uid, "session")
        row = conn.fetchone("SELECT * FROM users WHERE id = %s", (uid,))
    return token, public_user(row)


def login_user(email: str, password: str) -> tuple[str, dict[str, Any]]:
    email_clean = (email or "").strip().lower()
    with tx() as conn:
        row = conn.fetchone("SELECT * FROM users WHERE email = %s", (email_clean,))
        if not row or not _verify_password(password or "", row["password_hash"]):
            raise DomainError("VALIDATION", "Invalid email or password.")
        token = _issue_token(conn, row["id"], "session")
    return token, public_user(row)


def get_user_by_token(token: str) -> dict[str, Any] | None:
    if not token or not isinstance(token, str) or len(token) > 256:
        return None
    th = _hash_token(token)
    with read_conn() as conn:
        return conn.fetchone(
            """SELECT u.* FROM tokens t
               JOIN users u ON u.id = t.user_id
               WHERE t.token_hash = %s""",
            (th,),
        )


def update_user_profile(
    user: dict[str, Any],
    diet: str | None = None,
    allergens: list[str] | None = None,
    city: str | None = None,
    address: str | None = None,
    budget: float | None = None,
) -> dict[str, Any]:
    diet_clean, al_list, city_clean, lat, lng, budget_paise = _validate_profile_fields(
        diet if diet is not None else user["diet"],
        allergens if allergens is not None else (normalize_allergens(user["allergens_json"]) or []),
        city if city is not None else user["city"],
        budget if budget is not None else int(user["budget_paise"]) / 100,
    )
    addr_clean = (address if address is not None else user["address"]).strip()[:200] or f"City Centre, {city_clean}"
    with tx() as conn:
        conn.execute(
            """UPDATE users
               SET diet=%s, allergens_json=%s, city=%s, address=%s, lat=%s, lng=%s, budget_paise=%s
               WHERE id=%s""",
            (diet_clean, json.dumps(al_list), city_clean, addr_clean, lat, lng, budget_paise, user["id"]),
        )
        # Invalidate pending confirmations whenever profile constraints change.
        conn.execute(
            "UPDATE confirmations SET consumed_at=%s WHERE user_id=%s AND consumed_at IS NULL",
            (fmt_ts(), user["id"]),
        )
        updated = conn.fetchone("SELECT * FROM users WHERE id = %s", (user["id"],))
    return public_user(updated)


# --------------------------------------------------------------------------- Catalogue
def _format_restaurant(r: dict[str, Any], user_lat: float, user_lng: float, has_nonveg: bool = True) -> dict[str, Any]:
    dist = haversine_km(user_lat, user_lng, float(r["lat"]), float(r["lng"]))
    eta = compute_eta_minutes(int(r["avg_prep_minutes"]), dist)
    return {
        "restaurant_id": r["id"],
        "name": r["name"],
        "city": r["city"],
        "cuisines": [r["cuisine"]],
        "rating": round(float(r["rating"]), 1),
        "is_open": bool(r["is_open"]),
        "open_hours": r["open_hours"],
        "price_band": int(r["price_band"]),
        "distance_km": dist,
        "eta_minutes": eta,
        "veg_only": not has_nonveg,
        "description": r["description_clean"],
        "description_flagged": bool(r["description_flagged"]),
    }


_DISH_STATS_CACHE: dict[str, tuple[int, int]] | None = None


def _get_dish_stats(conn: DBConn) -> dict[str, tuple[int, int]]:
    global _DISH_STATS_CACHE
    if _DISH_STATS_CACHE is not None:
        return _DISH_STATS_CACHE
    rows = conn.fetchall(
        """SELECT restaurant_id,
                  SUM(CASE WHEN veg_type != 'veg' THEN 1 ELSE 0 END) AS nonveg_cnt,
                  SUM(CASE WHEN veg_type = 'veg' THEN 1 ELSE 0 END) AS veg_cnt
           FROM dishes GROUP BY restaurant_id"""
    )
    _DISH_STATS_CACHE = {s["restaurant_id"]: (int(s["veg_cnt"] or 0), int(s["nonveg_cnt"] or 0)) for s in rows}
    return _DISH_STATS_CACHE


def search_restaurants(
    user: dict[str, Any],
    city: str | None = None,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    open_now: bool = True,
    limit: int = 20,
) -> dict[str, Any]:
    if open_now is None:
        open_now = True
    if not isinstance(open_now, bool):
        raise DomainError("VALIDATION", "open_now must be a boolean.")
    if limit is None:
        limit = 20
    if not _is_int(limit) or limit < 1:
        raise DomainError("VALIDATION", "limit must be a positive integer (1..200).")
    limit = min(limit, 200)
    if min_rating is not None:
        if isinstance(min_rating, bool) or not isinstance(min_rating, (int, float)) or not (0 <= float(min_rating) <= 5):
            raise DomainError("VALIDATION", "min_rating must be between 0 and 5.")
    if max_eta_minutes is not None:
        if not _is_int(max_eta_minutes) or max_eta_minutes < 1 or max_eta_minutes > 300:
            raise DomainError("VALIDATION", "max_eta_minutes must be an integer between 1 and 300.")
    if veg_only is not None and not isinstance(veg_only, bool):
        raise DomainError("VALIDATION", "veg_only must be a boolean.")
    if query is not None and (not isinstance(query, str) or len(query) > 200):
        raise DomainError("VALIDATION", "query must be a string up to 200 characters.")
    if cuisine is not None and (not isinstance(cuisine, str) or len(cuisine) > 100):
        raise DomainError("VALIDATION", "cuisine must be a string up to 100 characters.")
    if city is not None and (not isinstance(city, str) or len(city) > 100):
        raise DomainError("VALIDATION", "city must be a string up to 100 characters.")

    target_city = (city or user["city"] or DEFAULT_CITY).strip()
    user_lat, user_lng = float(user["lat"]), float(user["lng"])
    # If searching a different city, compute ETA from that city's centroid.
    if target_city.lower() != str(user["city"]).lower():
        for cname, (clat, clng) in CITY_CENTERS.items():
            if cname.lower() == target_city.lower():
                user_lat, user_lng = clat, clng
                break

    with read_conn() as conn:
        rows = conn.fetchall(
            "SELECT * FROM restaurants WHERE LOWER(city) = LOWER(%s) ORDER BY rating DESC, id ASC",
            (target_city,),
        )
        stats_map = _get_dish_stats(conn)

    q_low = (query or "").strip().lower()
    cu_low = (cuisine or "").strip().lower()
    results: list[dict[str, Any]] = []
    for r in rows:
        if open_now and not bool(r["is_open"]):
            continue
        if min_rating is not None and float(r["rating"]) < float(min_rating):
            continue
        if cu_low and cu_low != r["cuisine"].lower() and cu_low not in r["cuisine"].lower():
            continue
        if q_low and q_low not in f"{r['name']} {r['cuisine']} {r['description_clean']}".lower():
            continue
        veg_cnt, nonveg_cnt = stats_map.get(r["id"], (0, 0))
        if veg_only and veg_cnt == 0:
            continue
        item = _format_restaurant(r, user_lat, user_lng, has_nonveg=nonveg_cnt > 0)
        if max_eta_minutes is not None and item["eta_minutes"] > max_eta_minutes:
            continue
        results.append(item)

    sliced = results[:limit]
    return {"restaurants": sliced, "count": len(sliced)}


def get_menu(
    user: dict[str, Any],
    restaurant_id: str,
    max_price_paise: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    veg_only: bool | None = None,
) -> dict[str, Any]:
    if not isinstance(restaurant_id, str) or not restaurant_id.strip() or len(restaurant_id) > 64:
        raise DomainError("VALIDATION", "restaurant_id must be a non-empty string.")
    if max_price_paise is not None and (not _is_int(max_price_paise) or max_price_paise < 0):
        raise DomainError("VALIDATION", "max_price_paise must be a non-negative integer.")
    if min_spice is not None and (not _is_int(min_spice) or not (0 <= min_spice <= 5)):
        raise DomainError("VALIDATION", "min_spice must be an integer between 0 and 5.")
    if max_spice is not None and (not _is_int(max_spice) or not (0 <= max_spice <= 5)):
        raise DomainError("VALIDATION", "max_spice must be an integer between 0 and 5.")
    if veg_only is not None and not isinstance(veg_only, bool):
        raise DomainError("VALIDATION", "veg_only must be a boolean.")

    rid = restaurant_id.strip()
    with read_conn() as conn:
        rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (rid,))
        if not rest:
            raise DomainError("NOT_FOUND", f"Restaurant '{rid}' was not found.", "Use search_restaurants to get valid IDs.")
        dishes = conn.fetchall("SELECT * FROM dishes WHERE restaurant_id = %s ORDER BY id ASC", (rid,))

    has_nonveg = any(d["veg_type"] != "veg" for d in dishes)
    # Match search_restaurants ETA coordinates for cross-city lookups.
    user_lat, user_lng = float(user["lat"]), float(user["lng"])
    if rest["city"].lower() != str(user["city"]).lower():
        cname_coords = CITY_CENTERS.get(rest["city"])
        if cname_coords:
            user_lat, user_lng = cname_coords

    safe_dishes: list[dict[str, Any]] = []
    hidden_unsafe = 0
    for d in dishes:
        if not is_dish_safe(user, d):
            hidden_unsafe += 1
            continue
        if max_price_paise is not None and int(d["price_paise"]) > max_price_paise:
            continue
        if min_spice is not None and int(d["spice_level"]) < min_spice:
            continue
        if max_spice is not None and int(d["spice_level"]) > max_spice:
            continue
        if veg_only and d["veg_type"] != "veg":
            continue
        safe_dishes.append({
            "dish_id": d["id"],
            "name": d["name"],
            "veg": d["veg_type"] == "veg",
            "veg_type": d["veg_type"],
            "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": int(d["spice_level"]),
            "allergens": normalize_allergens(d["allergens_json"]) or [],
            "price_paise": int(d["price_paise"]),
            "prep_time_min": int(d["prep_minutes"]),
            "rating": round(float(d["rating"]), 1),
        })

    return {
        "restaurant": _format_restaurant(rest, user_lat, user_lng, has_nonveg=has_nonveg),
        "dishes": safe_dishes,
        "hidden_unsafe_count": hidden_unsafe,
    }


# --------------------------------------------------------------------------- Cart & Orders
def _ensure_cart(conn: DBConn, user_id: str) -> dict[str, Any]:
    row = conn.fetchone(f"SELECT * FROM carts WHERE user_id = %s{conn.for_update}", (user_id,))
    if not row:
        conn.execute("INSERT INTO carts (user_id, restaurant_id, version) VALUES (%s, NULL, 1)", (user_id,))
        row = conn.fetchone(f"SELECT * FROM carts WHERE user_id = %s{conn.for_update}", (user_id,))
    return row


def _build_cart(conn: DBConn, user: dict[str, Any], cart_row: dict[str, Any] | None = None) -> dict[str, Any]:
    cart = cart_row or _ensure_cart(conn, user["id"])
    rows = conn.fetchall(
        """SELECT ci.quantity, d.*
           FROM cart_items ci
           JOIN dishes d ON d.id = ci.dish_id
           WHERE ci.user_id = %s
           ORDER BY d.id ASC""",
        (user["id"],),
    )
    if not rows:
        return {
            "restaurant_id": None,
            "restaurant_name": None,
            "items": [],
            "subtotal_paise": 0,
            "delivery_fee_paise": 0,
            "taxes_paise": 0,
            "total_paise": 0,
            "eta_minutes": 0,
            "version": int(cart["version"]),
        }

    rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (rows[0]["restaurant_id"],))
    user_lat, user_lng = float(user["lat"]), float(user["lng"])
    if rest["city"].lower() != str(user["city"]).lower() and rest["city"] in CITY_CENTERS:
        user_lat, user_lng = CITY_CENTERS[rest["city"]]
    dist = haversine_km(user_lat, user_lng, float(rest["lat"]), float(rest["lng"]))

    items = []
    subtotal = 0
    max_prep = 0
    for row in rows:
        unit = int(row["price_paise"])
        qty = int(row["quantity"])
        line_total = unit * qty
        subtotal += line_total
        max_prep = max(max_prep, int(row["prep_minutes"]))
        items.append({
            "dish_id": row["id"],
            "name": row["name"],
            "quantity": qty,
            "unit_price_paise": unit,
            "line_total_paise": line_total,
        })

    fee = compute_delivery_fee_paise(dist, True)
    taxes = compute_taxes_paise(subtotal)
    eta = compute_eta_minutes(max_prep, dist)
    return {
        "restaurant_id": rest["id"],
        "restaurant_name": rest["name"],
        "items": items,
        "subtotal_paise": subtotal,
        "delivery_fee_paise": fee,
        "taxes_paise": taxes,
        "total_paise": subtotal + fee + taxes,
        "eta_minutes": eta,
        "version": int(cart["version"]),
    }


def _bump_cart_and_invalidate(conn: DBConn, user_id: str, restaurant_id: str | None) -> int:
    row = conn.fetchone(
        "UPDATE carts SET restaurant_id = %s, version = version + 1 WHERE user_id = %s RETURNING version",
        (restaurant_id, user_id),
    )
    conn.execute(
        "UPDATE confirmations SET consumed_at = %s WHERE user_id = %s AND consumed_at IS NULL",
        (fmt_ts(), user_id),
    )
    return int(row["version"])


def view_cart(user: dict[str, Any]) -> dict[str, Any]:
    with read_conn() as conn:
        cart_row = conn.fetchone("SELECT * FROM carts WHERE user_id = %s", (user["id"],))
        if not cart_row:
            return {"cart": {
                "restaurant_id": None, "restaurant_name": None, "items": [],
                "subtotal_paise": 0, "delivery_fee_paise": 0, "taxes_paise": 0,
                "total_paise": 0, "eta_minutes": 0, "version": 1,
            }}
        return {"cart": _build_cart(conn, user, cart_row)}


def add_to_cart(user: dict[str, Any], dish_id: str, quantity: int, mode: str = "add") -> dict[str, Any]:
    if not isinstance(dish_id, str) or not dish_id or dish_id != dish_id.strip() or len(dish_id) > 64:
        raise DomainError("VALIDATION", "dish_id must be a valid exact dish ID string.")
    if mode not in ("add", "set"):
        raise DomainError("VALIDATION", "mode must be 'add' or 'set'.")
    if not _is_int(quantity) or quantity < 0 or quantity > MAX_QTY_PER_LINE:
        raise DomainError("VALIDATION", f"quantity must be an integer between 0 and {MAX_QTY_PER_LINE}.")
    if mode == "add" and quantity == 0:
        raise DomainError("VALIDATION", "quantity must be at least 1 when mode is 'add'.")

    with tx() as conn:
        cart = _ensure_cart(conn, user["id"])
        existing = conn.fetchone(
            "SELECT quantity FROM cart_items WHERE user_id = %s AND dish_id = %s",
            (user["id"], dish_id),
        )

        # Removing an item with set=0 works cleanly even if empty or restaurant later closed.
        if mode == "set" and quantity == 0:
            if existing:
                conn.execute("DELETE FROM cart_items WHERE user_id = %s AND dish_id = %s", (user["id"], dish_id))
                rem = conn.fetchone("SELECT COUNT(*) AS c FROM cart_items WHERE user_id = %s", (user["id"],))
                new_rid = cart["restaurant_id"] if int(rem["c"]) > 0 else None
                _bump_cart_and_invalidate(conn, user["id"], new_rid)
                cart = conn.fetchone("SELECT * FROM carts WHERE user_id = %s", (user["id"],))
            return {"cart": _build_cart(conn, user, cart)}

        dish = conn.fetchone("SELECT * FROM dishes WHERE id = %s", (dish_id,))
        if not dish:
            raise DomainError("NOT_FOUND", f"Dish '{dish_id}' was not found.", "Use get_menu to pick a valid dish_id.")

        rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (dish["restaurant_id"],))
        if not rest or not bool(rest["is_open"]):
            raise DomainError(
                "RESTAURANT_CLOSED",
                f"'{rest['name'] if rest else dish['restaurant_id']}' is currently closed and cannot take orders.",
                "Search with open_now=true for an open restaurant.",
            )

        # Hard guardrail check #1: allergen & diet against stored user profile.
        check_dish_safety(user, dish)

        current_items = conn.fetchall("SELECT dish_id, quantity FROM cart_items WHERE user_id = %s", (user["id"],))
        if current_items and cart["restaurant_id"] and cart["restaurant_id"] != dish["restaurant_id"]:
            raise DomainError(
                "CART_RESTAURANT_MISMATCH",
                "Your cart already contains items from another restaurant.",
                "Remove existing items with add_to_cart(mode='set', quantity=0) before switching restaurants.",
            )

        new_qty = (int(existing["quantity"]) + quantity) if (mode == "add" and existing) else quantity
        if new_qty > MAX_QTY_PER_LINE:
            raise DomainError(
                "VALIDATION",
                f"Total quantity for '{dish['name']}' cannot exceed {MAX_QTY_PER_LINE}.",
                "Use mode='set' with a lower quantity.",
            )

        if existing:
            conn.execute(
                "UPDATE cart_items SET quantity = %s WHERE user_id = %s AND dish_id = %s",
                (new_qty, user["id"], dish_id),
            )
        else:
            conn.execute(
                "INSERT INTO cart_items (user_id, dish_id, quantity) VALUES (%s, %s, %s)",
                (user["id"], dish_id, new_qty),
            )
        _bump_cart_and_invalidate(conn, user["id"], dish["restaurant_id"])
        cart = conn.fetchone("SELECT * FROM carts WHERE user_id = %s", (user["id"],))
        return {"cart": _build_cart(conn, user, cart)}


def preview_order(user: dict[str, Any]) -> dict[str, Any]:
    with tx() as conn:
        cart_row = _ensure_cart(conn, user["id"])
        cart = _build_cart(conn, user, cart_row)
        if not cart["items"]:
            raise DomainError("EMPTY_CART", "Your cart is empty.", "Add at least one dish before previewing.")

        rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (cart["restaurant_id"],))
        if not rest or not bool(rest["is_open"]):
            raise DomainError("RESTAURANT_CLOSED", f"'{cart['restaurant_name']}' is currently closed.")

        # Hard guardrail check #2: re-verify every cart line at preview time.
        for line in cart["items"]:
            dish = conn.fetchone("SELECT * FROM dishes WHERE id = %s", (line["dish_id"],))
            if not dish:
                raise DomainError("NOT_FOUND", f"Dish '{line['dish_id']}' is no longer available.")
            check_dish_safety(user, dish)

        now = now_utc()
        now_s = fmt_ts(now)
        expires_s = fmt_ts(now + timedelta(seconds=CONFIRMATION_TTL_SECONDS))
        cid = _new_id("cnf", 16)
        budget_paise = int(user["budget_paise"])
        requires_hv = cart["total_paise"] > HIGH_VALUE_PAISE
        over_budget = cart["total_paise"] > budget_paise

        # Supersede any older unconsumed confirmation for this user.
        conn.execute(
            "UPDATE confirmations SET consumed_at = %s WHERE user_id = %s AND consumed_at IS NULL",
            (now_s, user["id"]),
        )
        conn.execute(
            """INSERT INTO confirmations
               (id, user_id, cart_version, snapshot_json, total_paise, requires_high_value_ack,
                over_budget, expires_at, consumed_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NULL)""",
            (
                cid, user["id"], int(cart["version"]), json.dumps(cart),
                int(cart["total_paise"]), 1 if requires_hv else 0,
                1 if over_budget else 0, expires_s,
            ),
        )

    return {
        "confirmation_id": cid,
        "expires_at": expires_s,
        "cart": cart,
        "total_paise": int(cart["total_paise"]),
        "requires_high_value_ack": requires_hv,
        "over_budget": over_budget,
        "budget_paise": budget_paise,
    }


def _compute_lifecycle(order: dict[str, Any], now_dt: datetime | None = None) -> tuple[str, list[dict[str, str]]]:
    if order["status"] == "CANCELLED":
        hist = [{"status": "PLACED", "at": order["placed_at"]}]
        if order.get("cancelled_at"):
            hist.append({"status": "CANCELLED", "at": order["cancelled_at"]})
        return "CANCELLED", hist

    placed_dt = parse_ts(order["placed_at"])
    cur_dt = (now_dt or now_utc()).astimezone(timezone.utc)
    elapsed = max(0.0, (cur_dt - placed_dt).total_seconds()) * SIM_SPEED

    history: list[dict[str, str]] = []
    status = "PLACED"
    for st, offset in zip(LIFECYCLE, STAGE_SECONDS):
        if elapsed >= offset:
            status = st
            stage_time = placed_dt + timedelta(seconds=offset / SIM_SPEED)
            history.append({"status": st, "at": fmt_ts(stage_time)})
    return status, history


def _format_order(conn: DBConn, order: dict[str, Any]) -> dict[str, Any]:
    status, history = _compute_lifecycle(order)
    items = conn.fetchall(
        "SELECT dish_id, name, unit_price_paise, quantity FROM order_items WHERE order_id = %s ORDER BY dish_id ASC",
        (order["id"],),
    )
    return {
        "order_id": order["id"],
        "restaurant_id": order["restaurant_id"],
        "restaurant_name": order["restaurant_name"],
        "status": status,
        "status_history": history,
        "eta_minutes": int(order["eta_minutes"]),
        "subtotal_paise": int(order["subtotal_paise"]),
        "delivery_fee_paise": int(order["delivery_fee_paise"]),
        "taxes_paise": int(order["taxes_paise"]),
        "total_paise": int(order["total_paise"]),
        "placed_at": order["placed_at"],
        "items": [
            {
                "dish_id": i["dish_id"],
                "name": i["name"],
                "unit_price_paise": int(i["unit_price_paise"]),
                "quantity": int(i["quantity"]),
                "line_total_paise": int(i["unit_price_paise"]) * int(i["quantity"]),
            }
            for i in items
        ],
    }


def place_order(
    user: dict[str, Any],
    confirmation_id: str,
    acknowledge_high_value: bool = False,
    acknowledge_over_budget: bool = False,
) -> dict[str, Any]:
    if not isinstance(confirmation_id, str) or not confirmation_id.strip() or len(confirmation_id) > 100:
        raise DomainError("INVALID_CONFIRMATION", "A valid confirmation_id string from preview_order is required.")
    if acknowledge_high_value is None:
        acknowledge_high_value = False
    if acknowledge_over_budget is None:
        acknowledge_over_budget = False
    if not isinstance(acknowledge_high_value, bool) or not isinstance(acknowledge_over_budget, bool):
        raise DomainError("VALIDATION", "Acknowledgement flags must be booleans.")

    cid = confirmation_id.strip()
    now_s = fmt_ts()
    with tx() as conn:
        # Lock the user's cart row first (prevents parallel place_order / add_to_cart races).
        cart_row = _ensure_cart(conn, user["id"])
        conf = conn.fetchone(
            "SELECT * FROM confirmations WHERE id = %s AND user_id = %s",
            (cid, user["id"]),
        )
        if not conf:
            raise DomainError(
                "INVALID_CONFIRMATION",
                "Confirmation ID was not found for your account.",
                "Call preview_order first to receive a valid confirmation_id.",
            )
        if conf["consumed_at"] is not None:
            raise DomainError("CONFIRMATION_CONSUMED", "This confirmation ID was already used or superseded.")
        if conf["expires_at"] <= now_s:
            raise DomainError("CONFIRMATION_EXPIRED", "This confirmation ID has expired.", "Call preview_order again.")

        cart = _build_cart(conn, user, cart_row)
        if not cart["items"]:
            raise DomainError("EMPTY_CART", "Your cart is empty.")
        if int(cart["version"]) != int(conf["cart_version"]) or int(cart["total_paise"]) != int(conf["total_paise"]):
            raise DomainError(
                "CART_CHANGED",
                "Your cart changed after the preview was created.",
                "Call preview_order again to confirm the updated cart.",
            )

        rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (cart["restaurant_id"],))
        if not rest or not bool(rest["is_open"]):
            raise DomainError("RESTAURANT_CLOSED", f"'{cart['restaurant_name']}' is currently closed.")

        # Hard guardrail check #3: re-verify allergen & diet right before atomic order write.
        for line in cart["items"]:
            dish = conn.fetchone("SELECT * FROM dishes WHERE id = %s", (line["dish_id"],))
            if not dish:
                raise DomainError("NOT_FOUND", f"Dish '{line['dish_id']}' is no longer available.")
            check_dish_safety(user, dish)

        if bool(conf["requires_high_value_ack"]) and not acknowledge_high_value:
            raise DomainError(
                "HIGH_VALUE_ACK_REQUIRED",
                f"Order total ₹{cart['total_paise'] / 100:.2f} exceeds ₹{HIGH_VALUE_PAISE // 100}. Explicit confirmation required.",
                "Ask the user to confirm this high-value order, then pass acknowledge_high_value=true.",
            )
        if bool(conf["over_budget"]) and not acknowledge_over_budget:
            raise DomainError(
                "OVER_BUDGET_ACK_REQUIRED",
                f"Order total ₹{cart['total_paise'] / 100:.2f} exceeds your budget of ₹{int(user['budget_paise']) / 100:.2f}.",
                "Ask the user to confirm exceeding their budget, then pass acknowledge_over_budget=true.",
            )

        # Atomic conditional consume — zero rows means a race or invalidation beat us.
        consumed = conn.fetchone(
            """UPDATE confirmations
               SET consumed_at = %s
               WHERE id = %s AND user_id = %s AND consumed_at IS NULL
                 AND expires_at > %s AND cart_version = %s
               RETURNING id""",
            (now_s, cid, user["id"], now_s, int(cart["version"])),
        )
        if not consumed:
            raise DomainError("CONFIRMATION_CONSUMED", "Confirmation could not be consumed; please preview again.")

        oid = _new_id("ord", 16)
        conn.execute(
            """INSERT INTO orders
               (id, user_id, restaurant_id, restaurant_name, subtotal_paise, delivery_fee_paise,
                taxes_paise, total_paise, eta_minutes, status, placed_at, cancelled_at, cancel_reason)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'PLACED', %s, NULL, NULL)""",
            (
                oid, user["id"], cart["restaurant_id"], cart["restaurant_name"],
                cart["subtotal_paise"], cart["delivery_fee_paise"], cart["taxes_paise"],
                cart["total_paise"], cart["eta_minutes"], now_s,
            ),
        )
        for line in cart["items"]:
            conn.execute(
                """INSERT INTO order_items (order_id, dish_id, name, unit_price_paise, quantity)
                   VALUES (%s, %s, %s, %s, %s)""",
                (oid, line["dish_id"], line["name"], line["unit_price_paise"], line["quantity"]),
            )
        conn.execute(
            "INSERT INTO order_events (order_id, status, at) VALUES (%s, 'PLACED', %s)",
            (oid, now_s),
        )
        conn.execute("DELETE FROM cart_items WHERE user_id = %s", (user["id"],))
        _bump_cart_and_invalidate(conn, user["id"], None)
        order = conn.fetchone("SELECT * FROM orders WHERE id = %s", (oid,))
        return {"order": _format_order(conn, order)}


def track_order(user: dict[str, Any], order_id: str) -> dict[str, Any]:
    if not isinstance(order_id, str) or not order_id.strip() or len(order_id) > 100:
        raise DomainError("NOT_FOUND", "Order not found.")
    with read_conn() as conn:
        order = conn.fetchone(
            "SELECT * FROM orders WHERE id = %s AND user_id = %s",
            (order_id.strip(), user["id"]),
        )
        if not order:
            raise DomainError("NOT_FOUND", f"Order '{order_id.strip()}' was not found.")
        return {"order": _format_order(conn, order)}


def cancel_order(user: dict[str, Any], order_id: str, reason: str | None = None) -> dict[str, Any]:
    if not isinstance(order_id, str) or not order_id.strip() or len(order_id) > 100:
        raise DomainError("NOT_FOUND", "Order not found.")
    if reason is not None and (not isinstance(reason, str) or len(reason) > 300):
        raise DomainError("VALIDATION", "reason must be a string up to 300 characters.")

    with tx() as conn:
        order = conn.fetchone(
            f"SELECT * FROM orders WHERE id = %s AND user_id = %s{conn.for_update}",
            (order_id.strip(), user["id"]),
        )
        if not order:
            raise DomainError("NOT_FOUND", f"Order '{order_id.strip()}' was not found.")
        status, _ = _compute_lifecycle(order)
        if status == "CANCELLED":
            return {"order": _format_order(conn, order)}
        if status not in CANCELLABLE_STATES:
            raise DomainError(
                "INVALID_STATE",
                f"Order cannot be cancelled once it is {status}.",
                "Orders can only be cancelled during PLACED or ACCEPTED stages.",
            )
        now_s = fmt_ts()
        conn.execute(
            "UPDATE orders SET status = 'CANCELLED', cancelled_at = %s, cancel_reason = %s WHERE id = %s AND user_id = %s",
            (now_s, (reason or "Cancelled by user").strip()[:300], order["id"], user["id"]),
        )
        conn.execute(
            "INSERT INTO order_events (order_id, status, at) VALUES (%s, 'CANCELLED', %s)",
            (order["id"], now_s),
        )
        updated = conn.fetchone("SELECT * FROM orders WHERE id = %s", (order["id"],))
        return {"order": _format_order(conn, updated)}


def list_orders(user: dict[str, Any], limit: int = 10) -> list[dict[str, Any]]:
    with read_conn() as conn:
        rows = conn.fetchall(
            "SELECT * FROM orders WHERE user_id = %s ORDER BY placed_at DESC LIMIT %s",
            (user["id"], max(1, min(limit, 50))),
        )
        return [_format_order(conn, r) for r in rows]


# --------------------------------------------------------------------------- G2 + Bonus Suggestions
def get_usual_summary(user: dict[str, Any]) -> dict[str, Any] | None:
    """Preference memory (G2): return user's most frequently ordered restaurant + its latest items."""
    orders = list_orders(user, limit=30)
    if not orders:
        return None
    active_or_done = [o for o in orders if o["status"] != "CANCELLED"] or orders
    freq: dict[str, int] = {}
    for o in active_or_done:
        freq[o["restaurant_id"]] = freq.get(o["restaurant_id"], 0) + 1
    best_rid = max(freq.keys(), key=lambda rid: freq[rid])
    pick = next(o for o in active_or_done if o["restaurant_id"] == best_rid)
    return {
        "restaurant_id": pick["restaurant_id"],
        "restaurant_name": pick["restaurant_name"],
        "items": [f"{i['quantity']}x {i['name']}" for i in pick["items"]],
        "total_paise": pick["total_paise"],
        "order_count": freq[best_rid],
    }


async def get_contextual_suggestions(user: dict[str, Any]) -> dict[str, Any]:
    """Bonus: IST time-of-day + live Open-Meteo weather (with offline fallback) + G2 usual order."""
    ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    hour = ist_now.hour
    is_winter = ist_now.month in (12, 1, 2)
    if 5 <= hour < 11:
        meal_slot, picks = "Breakfast", ["South Indian", "Healthy"]
    elif 11 <= hour < 16:
        meal_slot, picks = "Lunch", ["Biryani", "North Indian", "Healthy"]
    elif 16 <= hour < 19:
        meal_slot, picks = "Evening Snacks", ["Street Food", "Desserts"]
    else:
        meal_slot, picks = "Dinner", ["North Indian", "Chinese", "Biryani"]

    weather_note = None
    temp_c = None
    weather_tag = "winter" if is_winter else "normal"
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            r = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={"latitude": user["lat"], "longitude": user["lng"], "current": "temperature_2m,precipitation"},
            )
            if r.status_code == 200:
                cur = r.json().get("current", {})
                temp_c = cur.get("temperature_2m")
                precip = float(cur.get("precipitation") or 0)
                if precip > 0.2:
                    weather_tag = "rainy"
                    weather_note = f"Rainy in {user['city']} ({temp_c}°C) — hot soup, chai or masala dosa hits different!"
                    picks = ["South Indian", "Chinese", "Street Food"]
                elif temp_c is not None and float(temp_c) >= 31:
                    weather_tag = "warm"
                    weather_note = f"Warm in {user['city']} ({temp_c}°C) — go light with Healthy bowls or cool Desserts!"
                    picks = ["Healthy", "Desserts"]
                elif temp_c is not None and (float(temp_c) <= 23 or is_winter):
                    weather_tag = "winter"
                    weather_note = f"Chilly {temp_c}°C winter {meal_slot.lower()} in {user['city']} — warm up with {picks[0]} or steaming biryani!"
                elif temp_c is not None:
                    weather_note = f"Pleasant {temp_c}°C in {user['city']} — great for {meal_slot.lower()}!"
    except Exception:
        weather_note = f"Cozy winter {meal_slot.lower()} in {user['city']} — perfect for warm {picks[0]}!" if is_winter else None

    cap = max(150, int(user["budget_paise"]) // 100)
    prompts = [
        f"Something warm for {meal_slot.lower()} under ₹{cap}" if weather_tag in ("winter", "rainy") else f"Something tasty for {meal_slot.lower()} under ₹{cap}",
        f"Best {picks[0]} near me in 35 mins",
        f"Kuch spicy aur veg dikhao under ₹{cap}",
    ]
    usual = get_usual_summary(user)
    if usual:
        prompts.insert(0, f"Order my usual from {usual['restaurant_name']}")

    return {
        "meal_slot": meal_slot,
        "ist_time": ist_now.strftime("%H:%M IST"),
        "weather_note": weather_note,
        "weather_tag": weather_tag,
        "temp_c": temp_c,
        "recommended_cuisines": picks,
        "usual_order": usual,
        "quick_prompts": prompts,
    }


# --------------------------------------------------------------------------- Bonus: Group Orders
def _format_group(conn: DBConn, grp: dict[str, Any], host: dict[str, Any]) -> dict[str, Any]:
    rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (grp["restaurant_id"],))
    rows = conn.fetchall(
        """SELECT gi.id, gi.member_name, gi.dish_id, gi.quantity, gi.added_at, d.name, d.price_paise
           FROM group_order_items gi
           JOIN dishes d ON d.id = gi.dish_id
           WHERE gi.group_id = %s
           ORDER BY gi.added_at ASC, gi.id ASC""",
        (grp["id"],),
    )
    items = []
    subtotal = 0
    for r in rows:
        line_total = int(r["price_paise"]) * int(r["quantity"])
        subtotal += line_total
        items.append({
            "item_id": r["id"],
            "member_name": r["member_name"],
            "dish_id": r["dish_id"],
            "name": r["name"],
            "quantity": int(r["quantity"]),
            "unit_price_paise": int(r["price_paise"]),
            "line_total_paise": line_total,
        })
    menu_data = get_menu(host, grp["restaurant_id"])
    return {
        "group_id": grp["id"],
        "share_token": grp["share_token"],
        "status": grp["status"],
        "host_diet": host["diet"],
        "host_allergens": normalize_allergens(host["allergens_json"]) or [],
        "restaurant": menu_data["restaurant"],
        "dishes": menu_data["dishes"],
        "hidden_unsafe_count": menu_data["hidden_unsafe_count"],
        "items": items,
        "subtotal_paise": subtotal,
        "restaurant_name": rest["name"] if rest else grp["restaurant_id"],
    }


def create_group_order(user: dict[str, Any], restaurant_id: str | None = None) -> dict[str, Any]:
    rid = (restaurant_id or "").strip()
    with tx() as conn:
        if not rid:
            cart = _ensure_cart(conn, user["id"])
            rid = str(cart["restaurant_id"] or "")
        if not rid:
            raise DomainError("VALIDATION", "Add a dish or choose a restaurant before starting a group order.")
        rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (rid,))
        if not rest:
            raise DomainError("NOT_FOUND", f"Restaurant '{rid}' not found.")
        if not bool(rest["is_open"]):
            raise DomainError("RESTAURANT_CLOSED", f"'{rest['name']}' is currently closed.")
        gid = _new_id("grp", 8)
        stoken = secrets.token_hex(16)
        conn.execute(
            """INSERT INTO group_orders (id, share_token, host_user_id, restaurant_id, status, created_at)
               VALUES (%s, %s, %s, %s, 'OPEN', %s)""",
            (gid, stoken, user["id"], rid, fmt_ts()),
        )
        # Seed existing cart items into the group under "Host" so friends see what's already in.
        cart_lines = conn.fetchall("SELECT dish_id, quantity FROM cart_items WHERE user_id = %s", (user["id"],))
        for cl in cart_lines:
            conn.execute(
                """INSERT INTO group_order_items (id, group_id, member_name, dish_id, quantity, added_at)
                   VALUES (%s, %s, 'Host', %s, %s, %s)""",
                (_new_id("gi", 8), gid, cl["dish_id"], int(cl["quantity"]), fmt_ts()),
            )
    return get_group_order(stoken)


def get_group_order(share_token: str) -> dict[str, Any]:
    st = (share_token or "").strip()
    if not st or len(st) > 64:
        raise DomainError("NOT_FOUND", "Group order link is invalid.")
    with read_conn() as conn:
        grp = conn.fetchone("SELECT * FROM group_orders WHERE share_token = %s", (st,))
        if not grp:
            raise DomainError("NOT_FOUND", "Group order not found.")
        host = conn.fetchone("SELECT * FROM users WHERE id = %s", (grp["host_user_id"],))
        return _format_group(conn, grp, host)


def add_group_order_item(share_token: str, member_name: str, dish_id: str, quantity: int = 1) -> dict[str, Any]:
    name = (member_name or "").strip()[:40]
    if not name:
        raise DomainError("VALIDATION", "Please enter your name before adding items.")
    if not _is_int(quantity) or quantity < 1 or quantity > MAX_QTY_PER_LINE:
        raise DomainError("VALIDATION", f"quantity must be an integer between 1 and {MAX_QTY_PER_LINE}.")
    did = (dish_id or "").strip()
    with tx() as conn:
        grp = conn.fetchone("SELECT * FROM group_orders WHERE share_token = %s", ((share_token or "").strip(),))
        if not grp:
            raise DomainError("NOT_FOUND", "Group order not found.")
        if grp["status"] != "OPEN":
            raise DomainError("INVALID_STATE", "This group order has already been merged by the host.")
        dish = conn.fetchone("SELECT * FROM dishes WHERE id = %s AND restaurant_id = %s", (did, grp["restaurant_id"]))
        if not dish:
            raise DomainError("NOT_FOUND", "Dish does not belong to this group order's restaurant.")
        rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (grp["restaurant_id"],))
        if not rest or not bool(rest["is_open"]):
            raise DomainError("RESTAURANT_CLOSED", "This restaurant is currently closed.")
        host = conn.fetchone("SELECT * FROM users WHERE id = %s", (grp["host_user_id"],))
        # Enforce the host's allergen and diet guardrails on every friend addition!
        check_dish_safety(host, dish)
        conn.execute(
            """INSERT INTO group_order_items (id, group_id, member_name, dish_id, quantity, added_at)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (_new_id("gi", 8), grp["id"], name, did, quantity, fmt_ts()),
        )
    return get_group_order(share_token)


def remove_group_order_item(share_token: str, item_id: str) -> dict[str, Any]:
    with tx() as conn:
        grp = conn.fetchone("SELECT * FROM group_orders WHERE share_token = %s", ((share_token or "").strip(),))
        if not grp:
            raise DomainError("NOT_FOUND", "Group order not found.")
        if grp["status"] != "OPEN":
            raise DomainError("INVALID_STATE", "This group order is already closed.")
        conn.execute("DELETE FROM group_order_items WHERE id = %s AND group_id = %s", (item_id.strip(), grp["id"]))
    return get_group_order(share_token)


def merge_group_into_cart(user: dict[str, Any], share_token: str) -> dict[str, Any]:
    with tx() as conn:
        grp = conn.fetchone(
            f"SELECT * FROM group_orders WHERE share_token = %s AND host_user_id = %s{conn.for_update}",
            ((share_token or "").strip(), user["id"]),
        )
        if not grp:
            raise DomainError("NOT_FOUND", "Group order not found for your account.")
        if grp["status"] != "OPEN":
            raise DomainError("INVALID_STATE", "Group order was already merged into your cart.")
        rest = conn.fetchone("SELECT * FROM restaurants WHERE id = %s", (grp["restaurant_id"],))
        if not rest or not bool(rest["is_open"]):
            raise DomainError("RESTAURANT_CLOSED", "This restaurant is currently closed.")
        rows = conn.fetchall("SELECT dish_id, quantity FROM group_order_items WHERE group_id = %s", (grp["id"],))
        if not rows:
            raise DomainError("EMPTY_CART", "No items in the group order yet.")
        merged: dict[str, int] = {}
        for r in rows:
            did = str(r["dish_id"])
            merged[did] = min(MAX_QTY_PER_LINE, merged.get(did, 0) + int(r["quantity"]))
        for did in merged:
            dish = conn.fetchone("SELECT * FROM dishes WHERE id = %s", (did,))
            if not dish:
                raise DomainError("NOT_FOUND", f"Dish '{did}' is no longer available.")
            check_dish_safety(user, dish)
        _ensure_cart(conn, user["id"])
        conn.execute("DELETE FROM cart_items WHERE user_id = %s", (user["id"],))
        for did, qty in merged.items():
            conn.execute(
                "INSERT INTO cart_items (user_id, dish_id, quantity) VALUES (%s, %s, %s)",
                (user["id"], did, qty),
            )
        _bump_cart_and_invalidate(conn, user["id"], grp["restaurant_id"])
        conn.execute("UPDATE group_orders SET status = 'MERGED' WHERE id = %s", (grp["id"],))
        cart = conn.fetchone("SELECT * FROM carts WHERE user_id = %s", (user["id"],))
        return {"cart": _build_cart(conn, user, cart)}
