"""What: Central runtime configuration and domain constants.
Why: Keeps env parsing, pricing, city centroids, and lifecycle timings in one place.
Invariants: All money constants are integer paise; stage timings are strictly increasing."""
from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
SQLITE_PATH = Path(os.getenv("SQLITE_PATH", str(ROOT_DIR / "twiggy.db")))
DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT_DIR / "data" / "twiggy_genie_v1")))

CONFIRMATION_TTL_SECONDS = int(os.getenv("CONFIRMATION_TTL_SECONDS", "300"))
SIM_SPEED = max(0.1, float(os.getenv("SIM_SPEED", "1.0")))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b").strip()
LLM_PROVIDER_ORDER = [
    p.strip().lower()
    for p in os.getenv("LLM_PROVIDER_ORDER", "gemini,groq").split(",")
    if p.strip()
]

# Internal URL the Genie agent uses to dogfood our exact /mcp endpoint.
PORT = int(os.getenv("PORT", "8000"))
MCP_INTERNAL_URL = os.getenv("MCP_INTERNAL_URL", f"http://127.0.0.1:{PORT}/mcp").strip()

CORS_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",")
    if o.strip()
]

# Money & policy constants (integer paise only).
HIGH_VALUE_PAISE = 200_000          # ₹2,000
DEFAULT_BUDGET_PAISE = 100_000      # ₹1,000
PACKING_BUFFER_MIN = 3
AVG_SPEED_KMH = 20.0
MIN_TRAVEL_MIN = 5
DELIVERY_BASE_PAISE = 2500          # ₹25
DELIVERY_PER_KM_PAISE = 400         # ₹4/km
DELIVERY_CAP_PAISE = 7900           # ₹79
GST_RATE_NUM = 5                    # 5% integer rounding
MAX_QTY_PER_LINE = 20

# Order lifecycle stages and offsets (seconds at SIM_SPEED=1.0).
LIFECYCLE = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
STAGE_SECONDS = [0, 30, 90, 180, 300]
CANCELLABLE_STATES = {"PLACED", "ACCEPTED"}

VALID_DIETS = {"veg", "jain", "eggetarian", "nonveg"}
DEFAULT_CITY = "Bengaluru"

# Verified centroids of the 6 dataset cities.
CITY_CENTERS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.96801, 77.58710),
    "Chennai": (13.06893, 80.27467),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Mumbai": (19.05897, 72.87822),
    "Pune": (18.51159, 73.87447),
}
