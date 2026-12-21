"""Listino 2027 concordato (artefatto «Prezzi 2027 Appartamento Matteo»), dal 1° aprile al 31 ottobre.

Viene scritto una sola volta nel calendario prezzi (db.price_overrides) e solo sulle date
che non hanno già un prezzo: le modifiche fatte da Admin → Prezzi restano intatte.
"""
from datetime import date, timedelta

# (inizio, fine incluse, prezzo sito diretto, prezzo Booking listino)
PLAN_2027 = [
    ("2027-04-01", "2027-04-30", 65, 75),
    ("2027-05-01", "2027-05-31", 70, 85),
    ("2027-06-01", "2027-06-20", 80, 95),
    ("2027-06-21", "2027-06-30", 90, 105),
    ("2027-07-01", "2027-07-12", 100, 115),
    ("2027-07-13", "2027-07-31", 105, 125),
    ("2027-08-01", "2027-08-06", 110, 130),
    ("2027-08-07", "2027-08-20", 125, 150),
    ("2027-08-21", "2027-08-31", 110, 130),
    ("2027-09-01", "2027-09-05", 85, 100),
    ("2027-09-06", "2027-09-30", 75, 90),
    ("2027-10-01", "2027-10-31", 70, 85),
]
META_ID = "price_plan_2027"


def plan_days():
    for start, end, site, booking in PLAN_2027:
        d, last = date.fromisoformat(start), date.fromisoformat(end)
        while d <= last:
            yield d.isoformat(), float(site), float(booking)
            d += timedelta(days=1)


async def apply_price_plan(db) -> int:
    if await db.app_meta.find_one({"_id": META_ID}):
        return 0
    added = 0
    for day, site, booking in plan_days():
        res = await db.price_overrides.update_one(
            {"date": day},
            {"$setOnInsert": {"date": day, "price": site, "booking_price": booking}},
            upsert=True,
        )
        if res.upserted_id is not None:
            added += 1
    await db.app_meta.update_one({"_id": META_ID}, {"$set": {"applied": True, "days_added": added}}, upsert=True)
    return added
