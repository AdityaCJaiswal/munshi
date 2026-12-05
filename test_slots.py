"""Checks for slots.py. Run: python test_slots.py"""
from datetime import datetime

import slots

SHOP = {
    "capacity": 2,
    "closed_dates": ["2026-12-10"],
    "hours": {d: ["10:00", "20:00"] for d in ("mon", "wed", "thu", "fri", "sat", "sun")} | {"tue": None},
}
SAT = "2026-12-05"
MORNING = datetime(2026, 12, 5, 9, 0)


def booking(at, duration=30, status="booked", day=SAT):
    return {"date": day, "time": at, "duration_min": duration, "status": status}


# An empty day: first start at opening, last start leaves room for the whole service.
assert slots.free_starts(SHOP, [], 30, SAT, MORNING)[0] == "10:00"
assert slots.free_starts(SHOP, [], 30, SAT, MORNING)[-1] == "19:30"
assert slots.free_starts(SHOP, [], 45, SAT, MORNING)[-1] == "19:15"

# Closed weekday (Tuesday), closed date, and days already past.
assert slots.free_starts(SHOP, [], 30, "2026-12-08", MORNING) == []
assert slots.free_starts(SHOP, [], 30, "2026-12-10", MORNING) == []
assert slots.free_starts(SHOP, [], 30, "2026-12-04", MORNING) == []

# Today: times that have already passed are not offered.
afternoon = datetime(2026, 12, 5, 14, 22)
assert slots.free_starts(SHOP, [], 30, SAT, afternoon)[0] == "14:30"
assert not slots.is_free(SHOP, [], 30, SAT, "14:15", afternoon)

# Capacity 2: one booking leaves the slot free, two fill it.
one = [booking("18:00")]
two = [booking("18:00"), booking("18:00")]
assert slots.is_free(SHOP, one, 30, SAT, "18:00", MORNING)
assert not slots.is_free(SHOP, two, 30, SAT, "18:00", MORNING)

# Overlap: a 45-minute service cannot start where it would run into a full slot.
assert not slots.is_free(SHOP, two, 45, SAT, "17:30", MORNING)
assert slots.is_free(SHOP, two, 45, SAT, "17:15", MORNING)
assert slots.is_free(SHOP, two, 30, SAT, "18:30", MORNING)

# Cancelled bookings and bookings on other days free the chair.
assert slots.is_free(SHOP, [booking("18:00"), booking("18:00", status="cancelled")], 30, SAT, "18:00", MORNING)
assert slots.is_free(SHOP, [booking("18:00"), booking("18:00", day="2026-12-06")], 30, SAT, "18:00", MORNING)

# Times off the 15-minute grid or malformed are never free.
assert not slots.is_free(SHOP, [], 30, SAT, "18:10", MORNING)
assert not slots.is_free(SHOP, [], 30, SAT, "6pm", MORNING)

assert slots.as_ranges(["10:00", "10:15", "10:30", "11:15"]) == "10:00-10:30, 11:15"
assert slots.as_ranges([]) == ""
assert slots.nearest(["10:00", "17:30", "18:15", "19:00"], "18:00") == ["17:30", "18:15", "19:00"]

print("slots: all checks passed")
