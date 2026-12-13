"""Abuse and cost protection (spec §6.10, D-11): a per-IP rate limit and a daily LLM spend cap
computed from the token counts Claude reports."""

import json
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

import httpx

from core.storage.sqlite import connect

DAY_S = 86_400
MINUTE_S = 60

SPEND_DDL = """
CREATE TABLE IF NOT EXISTS spend (
    day TEXT NOT NULL, model TEXT NOT NULL, input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL, usd REAL NOT NULL, at TEXT NOT NULL
);
"""


class RateLimiter:
    """Sliding windows per client IP, in memory (one API machine, spec §11.2)."""

    def __init__(
        self, per_minute: int, per_day: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.per_minute, self.per_day, self.clock = per_minute, per_day, clock
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, ip: str) -> tuple[bool, int]:
        """(allowed, seconds to wait if not). Counts the request when it is allowed."""
        now = self.clock()
        with self.lock:
            hits = self.hits[ip]
            while hits and hits[0] <= now - DAY_S:
                hits.popleft()
            last_minute = [t for t in hits if t > now - MINUTE_S]
            if len(last_minute) >= self.per_minute:
                return False, int(last_minute[0] + MINUTE_S - now) + 1
            if len(hits) >= self.per_day:
                return False, int(hits[0] + DAY_S - now) + 1
            hits.append(now)
            return True, 0


class SpendMeter:
    """Today's LLM spend (UTC day) in `app.db`. Prices are USD per million tokens
    (`limits.prices`); a model without a price is charged at the most expensive one."""

    def __init__(self, db_path: Path, cap_usd: float, prices: Mapping[str, tuple[float, float]]):
        self.db_path, self.cap_usd, self.prices = db_path, cap_usd, prices
        self.fallback_price = max(prices.values(), default=(15.0, 75.0))

    def record(self, model: str, input_tokens: int, output_tokens: int) -> float:
        price_in, price_out = self.prices.get(model, self.fallback_price)
        usd = (input_tokens * price_in + output_tokens * price_out) / 1_000_000
        self.add(model, usd, input_tokens, output_tokens)
        return usd

    def add(self, model: str, usd: float, input_tokens: int = 0, output_tokens: int = 0) -> None:
        """Record a cost directly (services that don't report tokens, e.g. Cohere)."""
        now = datetime.now(UTC)
        with connect(self.db_path, SPEND_DDL) as conn:
            conn.execute(
                "INSERT INTO spend VALUES (?,?,?,?,?,?)",
                (now.date().isoformat(), model, input_tokens, output_tokens, usd, now.isoformat()),
            )

    def record_usage(self, model: str, usage: object) -> None:
        """From an Anthropic `usage` object or dict (cache reads and writes count as input)."""
        get = usage.get if isinstance(usage, dict) else lambda k, d=0: getattr(usage, k, d)
        tokens_in = sum(
            int(get(k, 0) or 0)
            for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        )
        self.record(model, tokens_in, int(get("output_tokens", 0) or 0))

    def today_usd(self) -> float:
        with connect(self.db_path, SPEND_DDL) as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(usd), 0) AS usd FROM spend WHERE day = ?",
                (datetime.now(UTC).date().isoformat(),),
            ).fetchone()
        return float(row["usd"])

    def exceeded(self) -> bool:
        return self.today_usd() >= self.cap_usd

    def http_hook(self) -> Callable[[httpx.Response], None]:
        """An httpx response hook that records every non-streamed Claude Messages call.
        Streamed answers report their usage themselves (`ClaudeAnswerModel.on_usage`)."""

        def hook(response: httpx.Response) -> None:
            if not response.request.url.path.endswith("/messages") or response.status_code != 200:
                return
            if "text/event-stream" in response.headers.get("content-type", ""):
                return
            response.read()
            try:
                data = json.loads(response.content)
                self.record_usage(data.get("model", ""), data.get("usage") or {})
            except (ValueError, TypeError):
                return

        return hook
