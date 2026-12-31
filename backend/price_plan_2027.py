"""Listino 2027 concordato (artefatto «Prezzi 2027 Appartamento Matteo»), dal 1° aprile al 31 ottobre.

Viene scritto una sola volta nel calendario prezzi (db.price_overrides) e solo sulle date
che non hanno già un prezzo: le modifiche fatte da Admin → Prezzi restano intatte.
"""
from datetime import date, timedelta

# (inizio, fine incluse, prezzo sito diretto, prezzo Booking listino)
# Sito diretto = prezzo che vede l'ospite Genius su Booking (listino × 0,9) meno 10 €,
# arrotondato all'euro in basso: la differenza è sempre di almeno 10 €.
PLAN_2027 = [
    ("2027-04-01", "2027-04-30", 57, 75),  # Genius 67,50 € − 10 € (prima 65 €)
    ("2027-05-01", "2027-05-31", 66, 85),  # Genius 76,50 € − 10 € (prima 70 €)
    ("2027-06-01", "2027-06-20", 75, 95),  # Genius 85,50 € − 10 € (prima 80 €)
    ("2027-06-21", "2027-06-30", 84, 105),  # Genius 94,50 € − 10 € (prima 90 €)
    ("2027-07-01", "2027-07-12", 93, 115),  # Genius 103,50 € − 10 € (prima 100 €)
    ("2027-07-13", "2027-07-31", 102, 125),  # Genius 112,50 € − 10 € (prima 105 €)
    ("2027-08-01", "2027-08-06", 107, 130),  # Genius 117 € − 10 € (prima 110 €)
    ("2027-08-07", "2027-08-20", 125, 150),  # Genius 135 € − 10 € (prima 125 €)
    ("2027-08-21", "2027-08-31", 107, 130),  # Genius 117 € − 10 € (prima 110 €)
    ("2027-09-01", "2027-09-05", 80, 100),  # Genius 90 € − 10 € (prima 85 €)
    ("2027-09-06", "2027-09-30", 71, 90),  # Genius 81 € − 10 € (prima 75 €)
    ("2027-10-01", "2027-10-31", 66, 85),  # Genius 76,50 € − 10 € (prima 70 €)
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


# Dicembre 2026: prezzo sito ricalcolato (Genius − 10 €). Aggiorna solo i giorni che hanno
# ancora il vecchio prezzo del listino, così le modifiche fatte da Admin restano intatte.
OLD_SITE_PRICES = [65, 70, 80, 90, 100, 105, 110, 125, 110, 85, 75, 70]
META_V2 = "price_plan_2027_genius_minus_10"


async def apply_price_plan_v2(db) -> int:
    if await db.app_meta.find_one({"_id": META_V2}):
        return 0
    changed = 0
    for (start, end, site, _booking), old in zip(PLAN_2027, OLD_SITE_PRICES):
        res = await db.price_overrides.update_many(
            {"date": {"$gte": start, "$lte": end}, "price": float(old)},
            {"$set": {"price": float(site)}},
        )
        changed += res.modified_count
    await db.app_meta.update_one({"_id": META_V2}, {"$set": {"applied": True, "days_changed": changed}}, upsert=True)
    return changed


# Dicembre 2026, listino Booking definitivo. Su Booking è attivo uno sconto del 20%:
# sul sito il prezzo Booking mostrato è quello scontato e il prezzo sito è 10 € in meno.
# (inizio, fine incluse, listino Booking senza sconti)
LISTINO_BOOKING_2027 = [
    ("2027-04-01", "2027-05-31", 85),
    ("2027-06-01", "2027-06-20", 95),
    ("2027-06-21", "2027-06-30", 105),
    ("2027-07-01", "2027-07-12", 115),
    ("2027-07-13", "2027-07-31", 125),
    ("2027-08-01", "2027-08-08", 130),
    ("2027-08-09", "2027-08-22", 150),
    ("2027-08-23", "2027-08-31", 130),
    ("2027-09-01", "2027-09-05", 115),
    ("2027-09-06", "2027-09-12", 100),
    ("2027-09-13", "2027-09-30", 90),
    ("2027-10-01", "2027-10-31", 85),
]
BOOKING_DISCOUNT = 0.20
META_V3 = "price_plan_2027_booking_minus_20"


def _days(start, end):
    d, last = date.fromisoformat(start), date.fromisoformat(end)
    while d <= last:
        yield d.isoformat()
        d += timedelta(days=1)


def plan_v3_days():
    for start, end, listino in LISTINO_BOOKING_2027:
        booking = int(listino * (1 - BOOKING_DISCOUNT))  # prezzo che l'ospite paga su Booking
        for day in _days(start, end):
            yield day, float(booking - 10), float(booking)


async def apply_price_plan_v3(db) -> int:
    """Sostituisce i prezzi dei piani precedenti; i giorni modificati a mano da Admin restano."""
    if await db.app_meta.find_one({"_id": META_V3}):
        return 0
    previous = {}  # giorno -> coppie (sito, booking) scritte dai piani precedenti
    for (start, end, site, booking), old in zip(PLAN_2027, OLD_SITE_PRICES):
        for day in _days(start, end):
            previous[day] = {(float(site), float(booking)), (float(old), float(booking))}
    changed = 0
    for day, site, booking in plan_v3_days():
        doc = await db.price_overrides.find_one({"date": day}, {"_id": 0})
        if doc and (doc.get("price"), doc.get("booking_price")) not in previous.get(day, set()):
            continue  # prezzo messo a mano: non toccarlo
        await db.price_overrides.update_one(
            {"date": day}, {"$set": {"date": day, "price": site, "booking_price": booking}}, upsert=True
        )
        changed += 1
    await db.app_meta.update_one({"_id": META_V3}, {"$set": {"applied": True, "days_changed": changed}}, upsert=True)
    return changed
