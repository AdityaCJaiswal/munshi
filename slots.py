"""Pure slot maths. No network and no database, so it can be tested on its own.

All dates ("2026-12-05") and times ("18:00") here are Indian wall-clock values.
"""
from datetime import date, datetime

STEP = 15  # minutes between possible start times
ACTIVE = ("booked", "confirmed")  # statuses that occupy a chair
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def opening(shop: dict, day: str) -> tuple[int, int] | None:
    """Opening and closing time on `day` as minutes after midnight, or None if closed."""
    if day in shop.get("closed_dates", []):
        return None
    hours = shop["hours"].get(_WEEKDAYS[date.fromisoformat(day).weekday()])
    return (_minutes(hours[0]), _minutes(hours[1])) if hours else None


def free_starts(shop: dict, bookings: list[dict], duration: int, day: str, now: datetime) -> list[str]:
    """Start times on `day` where a `duration`-minute service fits the hours and the capacity."""
    hours = opening(shop, day)
    today = now.date().isoformat()
    if not hours or day < today:
        return []
    earliest = now.hour * 60 + now.minute if day == today else -1
    busy = [
        (_minutes(b["time"]), _minutes(b["time"]) + b["duration_min"])
        for b in bookings
        if b["date"] == day and b["status"] in ACTIVE
    ]
    starts = []
    for start in range(hours[0], hours[1] - duration + 1, STEP):
        if start <= earliest:
            continue
        # Free if, at every 15-minute step of the service, fewer bookings overlap than there are chairs.
        ticks = range(start, start + duration, STEP)
        if all(sum(begin <= tick < end for begin, end in busy) < shop["capacity"] for tick in ticks):
            starts.append(_hhmm(start))
    return starts


def is_free(shop: dict, bookings: list[dict], duration: int, day: str, at: str, now: datetime) -> bool:
    return at in free_starts(shop, bookings, duration, day, now)


def as_ranges(starts: list[str]) -> str:
    """['10:00', '10:15', '10:30', '11:15'] -> '10:00-10:30, 11:15'"""
    minutes = [_minutes(s) for s in starts]
    out, i = [], 0
    while i < len(starts):
        j = i
        while j + 1 < len(starts) and minutes[j + 1] - minutes[j] == STEP:
            j += 1
        out.append(starts[i] if i == j else f"{starts[i]}-{starts[j]}")
        i = j + 1
    return ", ".join(out)


def nearest(starts: list[str], wanted: str, count: int = 3) -> list[str]:
    """The `count` free start times closest to the one the customer asked for."""
    target = _minutes(wanted)
    return sorted(sorted(starts, key=lambda s: abs(_minutes(s) - target))[:count])
