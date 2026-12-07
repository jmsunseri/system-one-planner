"""Local spend ledger: one row per paid call, caps checked before the request goes out.

A cap of ``-1`` means no cap and ``0`` blocks every call, matching the ``system-one`` plugin so a user
who has learned one number has learned both.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .errors import CapExceeded

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS spend ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, day TEXT NOT NULL, "
    "provider TEXT, model TEXT, usd REAL NOT NULL, tag TEXT)"
)


@dataclass(frozen=True)
class Caps:
    total: float = 5.0
    daily: float = 0.5
    per_call: float = 0.05


class Ledger:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    @staticmethod
    def _day(now: float | None = None) -> str:
        return datetime.fromtimestamp(time.time() if now is None else now).date().isoformat()

    def spent(self, *, now: float | None = None) -> tuple[float, float]:
        """``(all time, today)`` in USD."""
        with self._connect() as db:
            total = db.execute("SELECT COALESCE(SUM(usd), 0) FROM spend").fetchone()[0]
            day = db.execute(
                "SELECT COALESCE(SUM(usd), 0) FROM spend WHERE day = ?", (self._day(now),)
            ).fetchone()[0]
        return float(total), float(day)

    def check(self, est_usd: float, caps: Caps) -> None:
        """Raise before spending anything. ``est_usd`` is the whole call's estimate."""
        if 0 <= caps.per_call < est_usd:
            raise CapExceeded(f"a single call estimated at ${est_usd:.6f} exceeds the per-call cap")
        total, day = self.spent()
        if 0 <= caps.total < total + est_usd:
            raise CapExceeded(f"total spend ${total:.4f} + ${est_usd:.6f} exceeds the total cap")
        if 0 <= caps.daily < day + est_usd:
            raise CapExceeded(f"today's spend ${day:.4f} + ${est_usd:.6f} exceeds the daily cap")

    def record(self, usd: float, *, provider: str = "", model: str = "", tag: str = "") -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO spend (ts, day, provider, model, usd, tag) VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), self._day(), provider, model, float(usd), tag),
            )
