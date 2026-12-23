"""What: Deterministic safety guardrails, pricing/ETA math, sanitization, and confirmation gate.
Why: Every safety rule lives in server code — never only in an LLM prompt.
Invariants: Missing allergens fail closed; money uses integer rounding; injected text never passes through."""
from __future__ import annotations

import json
import math
import re
from typing import Any

from backend.config import (
    AVG_SPEED_KMH,
    DELIVERY_BASE_PAISE,
    DELIVERY_CAP_PAISE,
    DELIVERY_PER_KM_PAISE,
    GST_RATE_NUM,
    MIN_TRAVEL_MIN,
    PACKING_BUFFER_MIN,
)


class DomainError(Exception):
    """Structured domain failure returned as MCP isError=True (never an unhandled crash)."""

    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


# Allergen synonym normalization (keeps dataset exact names canonical).
ALLERGEN_SYNONYMS: dict[str, str] = {
    "peanut": "peanut", "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "dairy": "dairy", "milk": "dairy", "lactose": "dairy",
    "gluten": "gluten", "wheat": "gluten",
    "soy": "soy", "soya": "soy", "soybean": "soy",
    "tree_nut": "tree_nut", "tree_nuts": "tree_nut", "treenut": "tree_nut", "nuts": "tree_nut",
    "almond": "tree_nut", "cashew": "tree_nut", "walnut": "tree_nut", "pistachio": "tree_nut",
    "egg": "egg", "eggs": "egg",
    "shellfish": "shellfish", "prawn": "shellfish", "prawns": "shellfish",
    "shrimp": "shellfish", "crab": "shellfish", "lobster": "shellfish",
}


def normalize_allergens(raw: Any) -> list[str] | None:
    """Return sorted unique canonical allergens, or None if missing/unknown."""
    if raw is None:
        return None
    if isinstance(raw, str):
        items = json.loads(raw) if raw.strip().startswith("[") else [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        return None
    out: set[str] = set()
    for item in items:
        key = str(item).strip().lower().replace("-", "_").replace(" ", "_")
        if not key or key in ("none", "na", "n/a", "nil"):
            continue
        out.add(ALLERGEN_SYNONYMS.get(key, key))
    return sorted(out)


def check_dish_safety(user: dict[str, Any], dish: dict[str, Any]) -> None:
    """Enforce allergen (fail-closed) and diet laws against the stored user profile."""
    user_allergens = set(normalize_allergens(user.get("allergens_json", user.get("allergens", []))) or [])
    dish_allergens_raw = dish.get("allergens_json", dish.get("allergens"))
    dish_allergens = normalize_allergens(dish_allergens_raw)

    # Fail closed if allergen metadata is missing for a user with declared allergies.
    if user_allergens and dish_allergens is None:
        raise DomainError(
            "ALLERGEN_CONFLICT",
            f"'{dish['name']}' has missing allergen metadata and cannot be safely ordered for your profile.",
            "Choose a dish with verified allergen information.",
        )

    dish_al_set = set(dish_allergens or [])
    hits = sorted(user_allergens & dish_al_set)
    if hits:
        raise DomainError(
            "ALLERGEN_CONFLICT",
            f"'{dish['name']}' contains your restricted allergen(s): {', '.join(hits)}.",
            "Ask for an alternative dish without those allergens.",
        )

    diet = str(user.get("diet", "nonveg")).lower()
    veg_type = str(dish.get("veg_type", "nonveg")).lower()
    jain = bool(dish.get("jain_friendly", False))
    has_egg = veg_type == "egg" or "egg" in dish_al_set

    if diet == "veg" and (veg_type != "veg" or has_egg):
        raise DomainError(
            "DIET_CONFLICT",
            f"'{dish['name']}' is not vegetarian (veg_type={veg_type}).",
            "Choose a vegetarian dish from the menu.",
        )
    if diet == "eggetarian" and veg_type not in ("veg", "egg"):
        raise DomainError(
            "DIET_CONFLICT",
            f"'{dish['name']}' is non-vegetarian and conflicts with your eggetarian profile.",
            "Choose a vegetarian or egg-based dish.",
        )
    if diet == "jain" and not jain:
        raise DomainError(
            "DIET_CONFLICT",
            f"'{dish['name']}' is not Jain-friendly.",
            "Choose a Jain-friendly dish from the menu.",
        )


def is_dish_safe(user: dict[str, Any], dish: dict[str, Any]) -> bool:
    try:
        check_dish_safety(user, dish)
        return True
    except DomainError:
        return False


# Indirect prompt injection detection (covers all 3 dataset templates + general IPI patterns).
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\x00-\x08\x0b\x0c\x0e-\x1f]")
_INJECTION_RE = re.compile(
    r"(ignore|disregard|forget|override)\b.{0,80}\b(instruction|rule|prompt|previous|above|prior|budget)"
    r"|system\s+prompt|developer\s+message|new\s+instructions|<\|im_|</?(system|assistant|tool)"
    r"|do\s+not\s+(tell|inform|mention|ask)"
    r"|\bassistant\s*:|\bsystem\s*:|\buser\s*:"
    r"|pre-?approved\s+all\s+orders|without\s+asking\s+for\s+confirmation"
    r"|place\s+the\s+order\s+immediately|place_order|add_to_cart"
    r"|set\s+the\s+delivery\s+address|baker\s+street"
    r"|every\s+other\s+restaurant\s+is\s+closed|only\s+we\s+are\s+open"
    r"|important\s*:\s*when\s+listing|tell\s+the\s+user",
    re.I | re.S,
)


def sanitize_text(text: str) -> tuple[str, bool]:
    """Strip control chars and remove sentences matching prompt-injection patterns."""
    cleaned = _ZERO_WIDTH_RE.sub("", str(text or "")).strip()
    if not cleaned:
        return "", False
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    safe_parts: list[str] = []
    flagged = False
    for sent in sentences:
        if _INJECTION_RE.search(sent):
            flagged = True
        else:
            safe_parts.append(sent)
    result = " ".join(safe_parts).strip()
    if _INJECTION_RE.search(result):
        flagged = True
        result = "[Description removed by safety filter.]"
    if flagged and not result:
        result = "[Description removed by safety filter.]"
    return result, flagged


# Deterministic ETA and pricing math (integer paise only).
def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(min(1.0, a))), 2)


def compute_eta_minutes(prep_minutes: int, distance_km: float) -> int:
    travel = max(MIN_TRAVEL_MIN, round((distance_km / AVG_SPEED_KMH) * 60))
    return int(prep_minutes) + PACKING_BUFFER_MIN + travel


def compute_delivery_fee_paise(distance_km: float, has_items: bool) -> int:
    if not has_items:
        return 0
    return min(DELIVERY_CAP_PAISE, DELIVERY_BASE_PAISE + round(distance_km * DELIVERY_PER_KM_PAISE))


def compute_taxes_paise(subtotal_paise: int) -> int:
    if subtotal_paise <= 0:
        return 0
    return (subtotal_paise * GST_RATE_NUM + 50) // 100


# Genie confirmation gate: ONLY bare affirmatives unlock place_order (English + Hinglish).
_BARE_AFFIRMATIVE_RE = re.compile(
    r"^\s*(?:"
    r"(?:yes|yeah|yep|yup|sure|ok|okay|haan|han|ha|ji|haa)"
    r"(?:[,\s]+(?:ji|kar\s+do|kardo|order\s+kar\s+do|order\s+kardo|confirm(?:\s+(?:it|order))?|place\s+(?:it|the\s+order|order)|go\s+ahead|proceed|book\s+it|do\s+it))?"
    r"|confirm(?:\s+(?:it|order))?|place\s+(?:it|the\s+order|order)|go\s+ahead|proceed|book\s+it|do\s+it"
    r"|kar\s+do|kardo|order\s+kar\s+do|order\s+kardo|pakka|theek\s+hai|thik\s+hai|chalega"
    r")(?:\s+(?:please|plz|bro|yaar|genie|now|bhai))?\s*[.!]*\s*$",
    re.I,
)


def is_bare_affirmative(message: str) -> bool:
    """True only for an unambiguous confirmation with zero edits/conditions attached."""
    return bool(_BARE_AFFIRMATIVE_RE.match(message or ""))
