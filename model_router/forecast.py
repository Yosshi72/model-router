"""Short-term estimates from observed official windows, independent of run counts."""
import sqlite3
import time
from dataclasses import dataclass

from .history import database


@dataclass(frozen=True)
class Forecast:
    period: int
    remaining: float
    hours: float
    pace: float | None

    @property
    def early(self):
        return self.pace is not None and self.pace * self.hours > self.remaining > 0

    def describe(self):
        unit, scale = ("日", 24) if self.period >= 1440 else ("時間", 1)
        target = self.remaining * scale / self.hours
        text = (f"{self.period}分枠  リセットまで {self.hours:.2f}時間  "
                f"推奨上限 {target:.2f}ポイント/{unit}")
        if not self.remaining:
            return text + "  残量なし"
        if self.pace is None:
            return text + "  予測に必要な観測データが不足しています"
        text += f"  消費 {self.pace * scale:.2f}ポイント/{unit}"
        if self.early:
            return text + f"  約{self.remaining / self.pace:.2f}時間後に枯渇する見込み（ECO 推奨）"
        return text + "  現在のペースならリセットまで利用可能"


def observe(limits, now=None):
    now = time.time() if now is None else now
    forecasts = []
    try:
        with database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS samples(
                scope TEXT, slot TEXT, period INTEGER, reset INTEGER, t REAL, used REAL,
                PRIMARY KEY(scope, slot, period, reset, t))""")
            db.execute("CREATE INDEX IF NOT EXISTS samples_time ON samples(t)")
            db.execute("DELETE FROM samples WHERE t < ?", (now - 30 * 86400,))
            for slot in ("primary", "secondary"):
                window = limits.get(slot) or {}
                minutes = window.get("windowDurationMins")
                reset = window.get("resetsAt")
                used = window.get("usedPercent")
                if type(used) not in (int, float) or not 0 <= used <= 100:
                    continue
                if type(minutes) is not int or minutes <= 0:
                    minutes = 0
                if type(reset) is not int:
                    reset = 0
                key = (limits.get("limitId") or "", slot, minutes, reset)
                db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?)", (*key, now, used))
                if not minutes or not now < reset <= now + minutes * 60 + 60:
                    continue
                rows = db.execute("""SELECT t, used FROM samples WHERE scope=? AND slot=?
                    AND period=? AND reset=? AND t BETWEEN ? AND ? ORDER BY t DESC""",
                                  (*key, now - 3600, now))
                first, previous = now, used
                for t, value in rows:
                    if value > previous:
                        break
                    first, previous = t, value
                pace = (used - previous) * 3600 / (now - first) if now - first >= 300 else None
                forecasts.append(Forecast(minutes, 100 - used, (reset - now) / 3600, pace))
    except (sqlite3.Error, OSError, OverflowError):
        return []
    return forecasts
