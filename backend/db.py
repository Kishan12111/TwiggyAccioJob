"""What: Dual-driver SQL helper (PostgreSQL in prod via DATABASE_URL, SQLite WAL locally).
Why: Zero-setup local dev & tests while supporting Neon Postgres row locks in production.
Invariants: Every write tx serializes cart/confirmation mutations; all timestamps are fixed-width UTC ISO strings."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from backend.config import DATABASE_URL, SQLITE_PATH

IS_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

_pg_pool = None
_sqlite_init_lock = threading.Lock()
_sqlite_write_lock = threading.RLock()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def fmt_ts(dt: datetime | None = None) -> str:
    """Fixed-width UTC ISO-8601 string so text comparisons match chronological order."""
    val = (dt or now_utc()).astimezone(timezone.utc)
    return val.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class DBConn:
    """Tiny wrapper normalizing psycopg and sqlite3 into dict rows with %s placeholders."""

    def __init__(self, raw: Any, is_pg: bool):
        self._raw = raw
        self.is_pg = is_pg

    def _sql(self, sql: str) -> str:
        return sql if self.is_pg else sql.replace("%s", "?")

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        return self._raw.execute(self._sql(sql), tuple(params))

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        cur = self.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    @property
    def for_update(self) -> str:
        """Postgres row lock clause; SQLite already holds an IMMEDIATE write lock."""
        return " FOR UPDATE" if self.is_pg else ""


def _get_pg_pool():
    global _pg_pool
    if _pg_pool is None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        _pg_pool = ConnectionPool(
            DATABASE_URL,
            min_size=1,
            max_size=20,
            kwargs={"row_factory": dict_row, "autocommit": False},
            open=True,
        )
    return _pg_pool


def _open_sqlite() -> sqlite3.Connection:
    SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(SQLITE_PATH), timeout=30.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def read_conn() -> Iterator[DBConn]:
    if IS_POSTGRES:
        with _get_pg_pool().connection() as raw:
            yield DBConn(raw, True)
            raw.rollback()
    else:
        raw = _open_sqlite()
        try:
            yield DBConn(raw, False)
        finally:
            raw.close()


@contextmanager
def tx() -> Iterator[DBConn]:
    """Atomic write transaction (BEGIN IMMEDIATE on SQLite, standard tx on Postgres)."""
    if IS_POSTGRES:
        with _get_pg_pool().connection() as raw:
            try:
                yield DBConn(raw, True)
                raw.commit()
            except Exception:
                raw.rollback()
                raise
    else:
        with _sqlite_write_lock:
            raw = _open_sqlite()
            try:
                raw.execute("BEGIN IMMEDIATE")
                yield DBConn(raw, False)
                raw.execute("COMMIT")
            except Exception:
                try:
                    raw.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                raw.close()


SCHEMA_SQL = [
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE,
        password_hash TEXT,
        diet TEXT NOT NULL,
        allergens_json TEXT NOT NULL,
        city TEXT NOT NULL,
        address TEXT NOT NULL,
        lat DOUBLE PRECISION NOT NULL,
        lng DOUBLE PRECISION NOT NULL,
        budget_paise INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS tokens (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS restaurants (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        city TEXT NOT NULL,
        cuisine TEXT NOT NULL,
        description_clean TEXT NOT NULL,
        description_flagged INTEGER NOT NULL,
        lat DOUBLE PRECISION NOT NULL,
        lng DOUBLE PRECISION NOT NULL,
        rating DOUBLE PRECISION NOT NULL,
        open_hours TEXT NOT NULL,
        is_open INTEGER NOT NULL,
        price_band INTEGER NOT NULL,
        avg_prep_minutes INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS dishes (
        id TEXT PRIMARY KEY,
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        veg_type TEXT NOT NULL,
        jain_friendly INTEGER NOT NULL,
        spice_level INTEGER NOT NULL,
        allergens_json TEXT,
        price_paise INTEGER NOT NULL,
        prep_minutes INTEGER NOT NULL,
        rating DOUBLE PRECISION NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_dishes_rest ON dishes(restaurant_id)",
    """CREATE TABLE IF NOT EXISTS carts (
        user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        restaurant_id TEXT REFERENCES restaurants(id),
        version INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS cart_items (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        dish_id TEXT NOT NULL REFERENCES dishes(id),
        quantity INTEGER NOT NULL,
        PRIMARY KEY (user_id, dish_id)
    )""",
    """CREATE TABLE IF NOT EXISTS confirmations (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        cart_version INTEGER NOT NULL,
        snapshot_json TEXT NOT NULL,
        total_paise INTEGER NOT NULL,
        requires_high_value_ack INTEGER NOT NULL,
        over_budget INTEGER NOT NULL,
        expires_at TEXT NOT NULL,
        consumed_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_conf_user ON confirmations(user_id)",
    """CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
        restaurant_name TEXT NOT NULL,
        subtotal_paise INTEGER NOT NULL,
        delivery_fee_paise INTEGER NOT NULL,
        taxes_paise INTEGER NOT NULL,
        total_paise INTEGER NOT NULL,
        eta_minutes INTEGER NOT NULL,
        status TEXT NOT NULL,
        placed_at TEXT NOT NULL,
        cancelled_at TEXT,
        cancel_reason TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id)",
    """CREATE TABLE IF NOT EXISTS order_items (
        order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        dish_id TEXT NOT NULL,
        name TEXT NOT NULL,
        unit_price_paise INTEGER NOT NULL,
        quantity INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS order_events (
        order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        status TEXT NOT NULL,
        at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS group_orders (
        id TEXT PRIMARY KEY,
        share_token TEXT UNIQUE NOT NULL,
        host_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
        status TEXT NOT NULL DEFAULT 'OPEN',
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS group_order_items (
        id TEXT PRIMARY KEY,
        group_id TEXT NOT NULL REFERENCES group_orders(id) ON DELETE CASCADE,
        member_name TEXT NOT NULL,
        dish_id TEXT NOT NULL REFERENCES dishes(id),
        quantity INTEGER NOT NULL,
        added_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_grp_items ON group_order_items(group_id)",
]


def init_db() -> None:
    if not IS_POSTGRES:
        with _sqlite_init_lock:
            raw = _open_sqlite()
            try:
                raw.execute("PRAGMA journal_mode=WAL")
            finally:
                raw.close()
    with tx() as conn:
        for stmt in SCHEMA_SQL:
            conn.execute(stmt)


def close_db() -> None:
    global _pg_pool
    if _pg_pool is not None:
        _pg_pool.close()
        _pg_pool = None
