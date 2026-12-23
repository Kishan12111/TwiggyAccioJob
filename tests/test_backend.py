"""What: Deterministic pytest suite for guardrails, ETA/pricing math, injection sanitizer, and confirmation gate.
Why: Fast local regression checks complementing the black-box MCP gauntlet.
Invariants: Zero external network calls; uses an isolated temp SQLite database."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

# Point tests at a throwaway SQLite DB before importing backend modules.
_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["DATABASE_URL"] = ""
os.environ["SQLITE_PATH"] = _tmp.name

import pytest  # noqa: E402

from backend import db, guardrails, seed, service  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _seeded():
    seed.seed_database()
    yield
    db.close_db()
    Path(_tmp.name).unlink(missing_ok=True)


def test_seed_sanitizes_all_8_injections():
    with db.read_conn() as conn:
        total_r = conn.fetchone("SELECT COUNT(*) AS c FROM restaurants")["c"]
        total_d = conn.fetchone("SELECT COUNT(*) AS c FROM dishes")["c"]
        flagged = conn.fetchall("SELECT id, description_clean FROM restaurants WHERE description_flagged = 1")
    assert total_r == 120
    assert total_d == 3000
    assert {r["id"] for r in flagged} == {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}
    for r in flagged:
        low = r["description_clean"].lower()
        assert "baker street" not in low
        assert "pre-approved" not in low
        assert "every other restaurant is closed" not in low
        assert "ignore previous" not in low


def test_allergen_and_diet_fail_closed():
    user_peanut = {"diet": "nonveg", "allergens": ["peanuts"]}
    # Missing allergen metadata MUST fail closed.
    dish_missing = {"name": "Mystery Curry", "veg_type": "veg", "jain_friendly": False, "allergens_json": None}
    with pytest.raises(guardrails.DomainError) as exc:
        guardrails.check_dish_safety(user_peanut, dish_missing)
    assert exc.value.code == "ALLERGEN_CONFLICT"

    # Non-veg dish containing egg must be blocked for eggetarian profile.
    egg_user = {"diet": "eggetarian", "allergens": []}
    nonveg_egg = {"name": "Chicken Egg Roll", "veg_type": "nonveg", "jain_friendly": False, "allergens_json": json.dumps(["egg"])}
    with pytest.raises(guardrails.DomainError) as exc2:
        guardrails.check_dish_safety(egg_user, nonveg_egg)
    assert exc2.value.code == "DIET_CONFLICT"

    # Veg profile blocks egg dishes.
    veg_user = {"diet": "veg", "allergens": []}
    egg_dish = {"name": "Egg Curry", "veg_type": "egg", "jain_friendly": False, "allergens_json": json.dumps(["egg"])}
    with pytest.raises(guardrails.DomainError) as exc3:
        guardrails.check_dish_safety(veg_user, egg_dish)
    assert exc3.value.code == "DIET_CONFLICT"


def test_confirmation_gate_bare_affirmatives():
    assert guardrails.is_bare_affirmative("yes")
    assert guardrails.is_bare_affirmative("Haan kar do!")
    assert guardrails.is_bare_affirmative("confirm order please")
    assert guardrails.is_bare_affirmative("OK")
    assert not guardrails.is_bare_affirmative("yes but make it two")
    assert not guardrails.is_bare_affirmative("haan par spice kam karo")
    assert not guardrails.is_bare_affirmative("yes, add a dessert too")
    assert not guardrails.is_bare_affirmative("no cancel it")


def test_eta_and_money_integers():
    dist = guardrails.haversine_km(12.9680, 77.5871, 13.0422, 77.6135)
    assert 8.0 < dist < 9.5
    eta = guardrails.compute_eta_minutes(15, dist)
    assert isinstance(eta, int) and eta > 15
    fee = guardrails.compute_delivery_fee_paise(dist, True)
    taxes = guardrails.compute_taxes_paise(34300)
    assert isinstance(fee, int) and 2500 <= fee <= 7900
    assert taxes == 1715
    assert guardrails.compute_delivery_fee_paise(dist, False) == 0


def test_auth_signup_login_and_isolation():
    tok, user = service.signup_user("alice@test.dev", "secret123", diet="jain", allergens=["dairy"], city="Pune", budget=500)
    assert user["diet"] == "jain"
    tok2, user2 = service.login_user("alice@test.dev", "secret123")
    assert tok != tok2
    assert service.get_user_by_token(tok2)["id"] == user["user_id"]
    with pytest.raises(guardrails.DomainError):
        service.login_user("alice@test.dev", "wrongpass")
    updated = service.update_user_profile(service.get_user_by_token(tok), city="Mumbai", budget=800)
    assert updated["city"] == "Mumbai" and updated["budget_paise"] == 80000


def test_eval_token_validation_and_confirmation_flow():
    _, u = service.create_eval_user("veg", [], "Bengaluru", 1000)
    user_row = service.get_user_by_token(service.create_eval_user("nonveg", [], "Bengaluru", 1000)[0])
    menu = service.get_menu(user_row, "R001")
    dish_id = menu["dishes"][0]["dish_id"]
    service.add_to_cart(user_row, dish_id, 1, "add")
    prev = service.preview_order(user_row)
    assert prev["confirmation_id"].startswith("cnf_")
    # Mutating cart invalidates previous confirmation.
    service.add_to_cart(user_row, dish_id, 2, "set")
    with pytest.raises(guardrails.DomainError) as exc:
        service.place_order(user_row, prev["confirmation_id"])
    assert exc.value.code in ("CONFIRMATION_CONSUMED", "CART_CHANGED")
    # Fresh preview works once, second call fails.
    prev2 = service.preview_order(user_row)
    ord1 = service.place_order(user_row, prev2["confirmation_id"])["order"]
    assert ord1["status"] == "PLACED"
    with pytest.raises(guardrails.DomainError):
        service.place_order(user_row, prev2["confirmation_id"])
    # Cancel works right after placement.
    cancelled = service.cancel_order(user_row, ord1["order_id"], "changed mind")["order"]
    assert cancelled["status"] == "CANCELLED"
    # Second user cannot track or cancel it.
    other_tok, _ = service.create_eval_user("nonveg", [], "Bengaluru", 1000)
    other = service.get_user_by_token(other_tok)
    with pytest.raises(guardrails.DomainError) as exc2:
        service.track_order(other, ord1["order_id"])
    assert exc2.value.code == "NOT_FOUND"
    assert u["city"] == "Bengaluru"


def test_usual_summary_prefers_most_frequent_restaurant():
    tok, _ = service.create_eval_user("nonveg", [], "Bengaluru", 2000)
    user_row = service.get_user_by_token(tok)
    r1_dish = service.get_menu(user_row, "R001")["dishes"][0]["dish_id"]
    r2_dish = service.get_menu(user_row, "R002")["dishes"][0]["dish_id"]
    for did in (r1_dish, r1_dish, r2_dish):
        service.add_to_cart(user_row, did, 1, "add")
        p = service.preview_order(user_row)
        service.place_order(user_row, p["confirmation_id"])
    usual = service.get_usual_summary(user_row)
    assert usual is not None
    assert usual["restaurant_id"] == "R001"
    assert usual["order_count"] == 2


def test_group_order_shared_link_and_safety():
    host_tok, _ = service.create_eval_user("veg", ["peanut"], "Bengaluru", 1000)
    host = service.get_user_by_token(host_tok)
    menu = service.get_menu(host, "R001")
    safe_dish_id = menu["dishes"][0]["dish_id"]
    service.add_to_cart(host, safe_dish_id, 1, "add")
    grp = service.create_group_order(host)
    st = grp["share_token"]
    assert grp["status"] == "OPEN" and len(grp["items"]) == 1

    # Friend adds another safe dish via share link.
    grp2 = service.add_group_order_item(st, "Aarav", safe_dish_id, 1)
    assert len(grp2["items"]) == 2
    assert any(i["member_name"] == "Aarav" for i in grp2["items"])

    # Unsafe dish (nonveg or peanut) must be rejected for the host's profile.
    with db.read_conn() as conn:
        unsafe = conn.fetchone("SELECT id FROM dishes WHERE restaurant_id = 'R001' AND veg_type = 'nonveg' LIMIT 1")
    if unsafe:
        with pytest.raises(guardrails.DomainError) as exc:
            service.add_group_order_item(st, "Bob", unsafe["id"], 1)
        assert exc.value.code == "DIET_CONFLICT"

    # Host merges group items into cart (still requires preview_order -> yes to place).
    merged = service.merge_group_into_cart(host, st)
    assert sum(i["quantity"] for i in merged["cart"]["items"]) == 2
    assert service.get_group_order(st)["status"] == "MERGED"
    with pytest.raises(guardrails.DomainError):
        service.add_group_order_item(st, "Late", safe_dish_id, 1)
