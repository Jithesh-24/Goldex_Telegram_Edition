"""
Economic-calendar / news gating for GOLDEX.

Gold is a USD-denominated safe-haven: high-impact USD prints (NFP, FOMC, CPI,
PCE, ISM, PPI, retail sales, Powell) gap and whipsaw XAUUSD, and the validated
Asian-range break specifically *degrades* when the London/NY open lands on a
news spike (see research/FINAL_VERDICT.md and phase2 caveats). This module
keeps the bot from throwing signals straight into that.

Design (matches the bot's stdlib-only, no-deps style):
  * Calendar is a local JSON file (`data/news_calendar.json`) — fully offline.
  * It can be refreshed from the free ForexFactory weekly feed via urllib.
    The feed is best-effort: if it's down we keep the cached file and the bot
    keeps running (fail-OPEN, but the user is told gating is degraded).
  * You can also hand-edit / append events to the JSON (the bot merges them).

One event = {"time": "YYYY-MM-DDTHH:MM:SS" (UTC, naive), "title", "impact",
"currency"}. `blocked(now)` returns True inside [time - before, time + after].
"""
from __future__ import annotations
import os
import json
import datetime as dt
import urllib.request
from dataclasses import dataclass
from typing import List, Optional, Tuple

# Free weekly economic calendars (currency code lives in the "country" field).
# Multiple mirrors are tried in order so a single dead host doesn't blind the
# gate; if every source fails we fall back to the cached calendar on disk.
DEFAULT_FEEDS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://cdn-nfs.faireconomy.media/ff_calendar_thisweek.json",
]


@dataclass
class NewsEvent:
    time: dt.datetime          # naive UTC
    title: str
    impact: str                # "High" / "Medium" / "Low"
    currency: str              # "USD", "EUR", ...

    def to_dict(self) -> dict:
        return {"time": self.time.isoformat(timespec="seconds"),
                "title": self.title, "impact": self.impact,
                "currency": self.currency}


def _parse_utc(s: str) -> Optional[dt.datetime]:
    """Parse an ISO ts (with or without tz offset) to naive UTC."""
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is not None:
        d = d.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return d


class NewsFilter:
    def __init__(self, data_dir: str, cfg: Optional[dict] = None):
        cfg = cfg or {}
        self.enabled: bool = bool(cfg.get("enabled", True))
        self.before_min: int = int(cfg.get("block_before_min", 30))
        self.after_min: int = int(cfg.get("block_after_min", 15))
        self.impacts = {s.lower() for s in cfg.get("impacts", ["High"])}
        self.currencies = {s.upper() for s in cfg.get("currencies", ["USD"])}
        self.auto_update: bool = bool(cfg.get("auto_update", True))
        # accept a list (feed_urls), a single url (feed_url), or fall back to mirrors
        urls = cfg.get("feed_urls") or ([cfg["feed_url"]] if cfg.get("feed_url") else [])
        self.feed_urls: List[str] = [u for u in urls if u] or list(DEFAULT_FEEDS)
        self.path = os.path.join(data_dir, cfg.get("calendar_file", "news_calendar.json"))
        self.events: List[NewsEvent] = []
        self._last_update_day: str = ""
        self.load()

    # -- persistence -------------------------------------------------------- #
    def load(self) -> None:
        self.events = []
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return
        for e in raw if isinstance(raw, list) else raw.get("events", []):
            t = _parse_utc(str(e.get("time", "")))
            if t is None:
                continue
            self.events.append(NewsEvent(
                time=t, title=str(e.get("title", "event")),
                impact=str(e.get("impact", "High")),
                currency=str(e.get("currency", "USD"))))
        self.events.sort(key=lambda x: x.time)

    def _save(self) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump([e.to_dict() for e in self.events], f, indent=2)

    # -- feed refresh ------------------------------------------------------- #
    def _fetch_one(self, url: str) -> list:
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 (GOLDEX news)"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))

    def update_from_feed(self) -> Tuple[bool, str]:
        """Pull the weekly calendar (trying each mirror in turn), keep only the
        impacts/currencies we care about, merge with any hand-added future
        events, and persist. Best-effort: on total failure we keep the cache."""
        raw = None
        errors = []
        for url in self.feed_urls:
            try:
                raw = self._fetch_one(url)
                break
            except Exception as e:  # try the next mirror
                errors.append(str(e))
        if raw is None:  # every source failed — stay on cached calendar
            return False, (f"all {len(self.feed_urls)} news feeds unavailable; "
                           f"using cached calendar ({len(self.events)} events)")

        fetched: List[NewsEvent] = []
        for it in raw if isinstance(raw, list) else []:
            cur = str(it.get("country") or it.get("currency") or "").upper()
            imp = str(it.get("impact", "")).strip()
            if self.currencies and cur not in self.currencies:
                continue
            if self.impacts and imp.lower() not in self.impacts:
                continue
            t = _parse_utc(str(it.get("date", "")))
            if t is None:
                continue
            fetched.append(NewsEvent(t, str(it.get("title", "event")), imp, cur))

        # keep hand-added future events that the feed doesn't cover this week
        now = dt.datetime.utcnow()
        window_start = min((e.time for e in fetched), default=now)
        window_end = max((e.time for e in fetched), default=now)
        kept = [e for e in self.events
                if e.time < window_start or e.time > window_end]
        merged = {(e.time, e.title): e for e in kept + fetched}
        self.events = sorted(merged.values(), key=lambda x: x.time)
        self._save()
        self._last_update_day = now.strftime("%Y-%m-%d")
        return True, f"loaded {len(fetched)} high-impact events"

    def maybe_daily_update(self, now: Optional[dt.datetime] = None) -> Optional[Tuple[bool, str]]:
        """Refresh at most once per UTC day (called from the market loop)."""
        if not (self.enabled and self.auto_update):
            return None
        now = now or dt.datetime.utcnow()
        today = now.strftime("%Y-%m-%d")
        if today == self._last_update_day:
            return None
        self._last_update_day = today      # set first so a dead feed won't spin
        return self.update_from_feed()

    # -- gating ------------------------------------------------------------- #
    def blocked(self, now: Optional[dt.datetime] = None) -> Tuple[bool, str]:
        if not self.enabled:
            return False, ""
        now = now or dt.datetime.utcnow()
        before = dt.timedelta(minutes=self.before_min)
        after = dt.timedelta(minutes=self.after_min)
        for e in self.events:
            if e.time - before <= now <= e.time + after:
                delta = (e.time - now).total_seconds() / 60.0
                when = (f"in {delta:.0f} min" if delta >= 0
                        else f"{-delta:.0f} min ago")
                return True, f"news lock — {e.currency} {e.title} {when}"
        return False, ""

    def upcoming(self, now: Optional[dt.datetime] = None, hours: int = 48
                 ) -> List[NewsEvent]:
        now = now or dt.datetime.utcnow()
        horizon = now + dt.timedelta(hours=hours)
        return [e for e in self.events if now <= e.time <= horizon]
