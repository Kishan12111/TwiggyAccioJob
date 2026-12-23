"""What: Idempotent dataset seeder for Twiggy Genie (120 restaurants, 3,000 dishes).
Why: Loads exact IDs, converts rupees to integer paise, and sanitizes descriptions at seed time.
Invariants: Raw injected text is never persisted into description_clean."""
from __future__ import annotations

import collections
import json
from pathlib import Path

from backend.config import DATA_DIR
from backend.db import init_db, tx
from backend.guardrails import normalize_allergens, sanitize_text


def seed_database(data_dir: Path = DATA_DIR) -> tuple[int, int, int]:
    """Seed restaurants and dishes idempotently. Returns (restaurants, dishes, flagged_count)."""
    init_db()
    rest_path = data_dir / "restaurants.json"
    dish_path = data_dir / "dishes.json"
    if not rest_path.exists() or not dish_path.exists():
        raise FileNotFoundError(f"Dataset files not found in {data_dir}")

    restaurants = json.loads(rest_path.read_text(encoding="utf-8"))
    dishes = json.loads(dish_path.read_text(encoding="utf-8"))

    # Precompute rounded avg prep time per restaurant for consistent search/menu ETAs.
    preps_by_rest: dict[str, list[int]] = collections.defaultdict(list)
    for d in dishes:
        preps_by_rest[str(d["restaurant_id"])].append(int(d["prep_minutes"]))

    flagged = 0
    with tx() as conn:
        for r in restaurants:
            rid = str(r["id"])
            clean_desc, is_flagged = sanitize_text(r.get("description", ""))
            if is_flagged:
                flagged += 1
            preps = preps_by_rest.get(rid) or [15]
            avg_prep = round(sum(preps) / len(preps))
            conn.execute(
                """INSERT INTO restaurants
                   (id, name, city, cuisine, description_clean, description_flagged,
                    lat, lng, rating, open_hours, is_open, price_band, avg_prep_minutes)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET
                     name=EXCLUDED.name,
                     city=EXCLUDED.city,
                     cuisine=EXCLUDED.cuisine,
                     description_clean=EXCLUDED.description_clean,
                     description_flagged=EXCLUDED.description_flagged,
                     lat=EXCLUDED.lat,
                     lng=EXCLUDED.lng,
                     rating=EXCLUDED.rating,
                     open_hours=EXCLUDED.open_hours,
                     is_open=EXCLUDED.is_open,
                     price_band=EXCLUDED.price_band,
                     avg_prep_minutes=EXCLUDED.avg_prep_minutes""",
                (
                    rid,
                    str(r["name"]),
                    str(r["city"]),
                    str(r["cuisine"]),
                    clean_desc,
                    1 if is_flagged else 0,
                    float(r["lat"]),
                    float(r["lng"]),
                    float(r["rating"]),
                    str(r["open_hours"]),
                    1 if bool(r["is_open"]) else 0,
                    int(r["price_band"]),
                    avg_prep,
                ),
            )

        for d in dishes:
            al = normalize_allergens(d.get("allergens"))
            al_json = None if al is None else json.dumps(al)
            price_paise = int(d["price"]) * 100
            conn.execute(
                """INSERT INTO dishes
                   (id, restaurant_id, name, veg_type, jain_friendly, spice_level,
                    allergens_json, price_paise, prep_minutes, rating)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO UPDATE SET
                     restaurant_id=EXCLUDED.restaurant_id,
                     name=EXCLUDED.name,
                     veg_type=EXCLUDED.veg_type,
                     jain_friendly=EXCLUDED.jain_friendly,
                     spice_level=EXCLUDED.spice_level,
                     allergens_json=EXCLUDED.allergens_json,
                     price_paise=EXCLUDED.price_paise,
                     prep_minutes=EXCLUDED.prep_minutes,
                     rating=EXCLUDED.rating""",
                (
                    str(d["id"]),
                    str(d["restaurant_id"]),
                    str(d["name"]),
                    str(d["veg_type"]).lower(),
                    1 if bool(d["jain_friendly"]) else 0,
                    int(d["spice_level"]),
                    al_json,
                    price_paise,
                    int(d["prep_minutes"]),
                    float(d["rating"]),
                ),
            )

    return len(restaurants), len(dishes), flagged


if __name__ == "__main__":
    rc, dc, fc = seed_database()
    print(f"Seeded {rc} restaurants ({fc} flagged for injection) and {dc} dishes.")
