"""Writes the demo shop to Firestore. Run once: python seed.py"""
import config
import store

OPEN = ["10:00", "20:00"]
SHOP = {
    "name": "Jaiswal Salon",
    "address": "Near Civil Court Metro Station, Shivajinagar, Pune",
    "hours": {"mon": OPEN, "tue": None, "wed": OPEN, "thu": OPEN, "fri": OPEN, "sat": OPEN, "sun": OPEN},
    "closed_dates": [],
    "capacity": 2,  # customers served at the same time
    "services": [
        {"name": "Haircut", "price": 200, "duration_min": 30},
        {"name": "Facial", "price": 500, "duration_min": 45},
        {"name": "Beard trim", "price": 100, "duration_min": 15},
    ],
    "faqs": [
        {"q": "How can I pay?", "a": "Cash or UPI at the shop."},
        {"q": "Do I need an appointment?", "a": "Walk-ins are welcome, but a booking guarantees your slot."},
    ],
    "nearest_station": "Civil Court",
    "walk_minutes": 6,
}

store.save_shop(SHOP)
print(f"Seeded shop '{config.SHOP_ID}' as {SHOP['name']}")
