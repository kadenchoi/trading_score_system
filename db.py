from __future__ import annotations

import sqlite3
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, List, Optional

DB_PATH = Path(__file__).with_name("trades.db")


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str):
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    with connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                shares REAL NOT NULL,
                entry_price REAL NOT NULL,
                entry_date TEXT NOT NULL,
                buy_score INTEGER,
                buy_grade TEXT,
                initial_stop REAL NOT NULL,
                current_stop REAL NOT NULL,
                t1 REAL NOT NULL,
                t2 REAL NOT NULL,
                t3 REAL NOT NULL,
                highest_price REAL NOT NULL,
                atr_at_entry REAL,
                t1_hit INTEGER DEFAULT 0,
                t2_hit INTEGER DEFAULT 0,
                t3_hit INTEGER DEFAULT 0,
                status TEXT DEFAULT 'OPEN',
                notes TEXT DEFAULT '',
                strategy TEXT DEFAULT 'middle',
                strategy_snapshot TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS trade_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                position_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                price REAL,
                note TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(position_id) REFERENCES positions(id)
            )
            """
        )
        # Migration path for databases created by v1.
        _ensure_column(conn, "positions", "strategy", "TEXT DEFAULT 'middle'")
        _ensure_column(conn, "positions", "strategy_snapshot", "TEXT DEFAULT ''")
        conn.execute("UPDATE positions SET strategy='middle' WHERE strategy IS NULL OR strategy='' ")


def add_position(
    ticker: str,
    shares: float,
    entry_price: float,
    entry_date: str,
    buy_score: int,
    buy_grade: str,
    plan: Dict[str, float],
    strategy: str,
    strategy_snapshot: str,
    notes: str = "",
) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO positions (
                ticker, shares, entry_price, entry_date, buy_score, buy_grade,
                initial_stop, current_stop, t1, t2, t3, highest_price,
                atr_at_entry, notes, strategy, strategy_snapshot, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticker.upper(), shares, entry_price, entry_date, buy_score, buy_grade,
                plan["initial_stop"], plan["initial_stop"],
                plan["t1"], plan["t2"], plan["t3"],
                entry_price, plan["atr"], notes, strategy, strategy_snapshot, now, now,
            ),
        )
        pid = cur.lastrowid
        conn.execute(
            """
            INSERT INTO trade_events(position_id, event_type, price, note, created_at)
            VALUES (?, 'BUY', ?, ?, ?)
            """,
            (pid, entry_price, f"[{strategy}] {notes}".strip(), now),
        )
        return int(pid)


def get_open_positions() -> List[Dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM positions WHERE status='OPEN' ORDER BY created_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_position(position_id: int) -> Optional[Dict[str, Any]]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM positions WHERE id=?", (position_id,)).fetchone()
    return dict(row) if row else None


def update_position_state(
    position_id: int,
    highest_price: float,
    current_stop: float,
    t1_hit: bool,
    t2_hit: bool,
    t3_hit: bool,
):
    now = datetime.now().isoformat(timespec="seconds")
    with connect() as conn:
        conn.execute(
            """
            UPDATE positions
            SET highest_price=?, current_stop=?, t1_hit=?, t2_hit=?, t3_hit=?, updated_at=?
            WHERE id=?
            """,
            (highest_price, current_stop, int(t1_hit), int(t2_hit), int(t3_hit), now, position_id),
        )


def add_event(position_id: int, event_type: str, price: float | None = None, note: str = ""):
    now = datetime.now().isoformat(timespec="seconds")
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO trade_events(position_id, event_type, price, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (position_id, event_type, price, note, now),
        )


def close_position(position_id: int, exit_price: float, note: str = ""):
    now = datetime.now().isoformat(timespec="seconds")
    with connect() as conn:
        conn.execute("UPDATE positions SET status='CLOSED', updated_at=? WHERE id=?", (now, position_id))
        conn.execute(
            """
            INSERT INTO trade_events(position_id, event_type, price, note, created_at)
            VALUES (?, 'CLOSE', ?, ?, ?)
            """,
            (position_id, exit_price, note, now),
        )


def get_events(position_id: int) -> List[Dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM trade_events WHERE position_id=? ORDER BY created_at", (position_id,)
        ).fetchall()
    return [dict(r) for r in rows]
