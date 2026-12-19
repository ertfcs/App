"""Texts and practical info for the attractions (backend/assets/poi/content.json).

Applied at startup, each field at most once per attraction and only when it is empty
(the short default description counts as empty), so changes made in the admin are never overwritten.
`to_verify` lists the fields Matteo should double-check; the admin shows them as "Da verificare".
"""
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)
CONTENT = Path(__file__).parent / "assets" / "poi" / "content.json"
FIELDS = ("description", "hours", "price", "duration", "discount", "how_to", "notes", "must_see", "maps_query", "to_verify", "ticket_url")
# Translations are not edited in the admin: always refreshed. The app shows a translation only while the
# Italian text is still the one it was translated from (i18n_src); after an admin edit it shows the Italian text.
ALWAYS = ("i18n", "i18n_src")
MARKER = "poi_content_v1"
CONTENT_DATE = "2026-11-30"  # when the texts, hours and prices in content.json were compiled


async def apply_poi_content(db, default_descriptions: dict) -> int:
    if not CONTENT.exists():
        return 0
    content = json.loads(CONTENT.read_text(encoding="utf-8"))
    meta = await db.app_meta.find_one({"_id": MARKER}) or {"_id": MARKER, "applied": {}}
    applied = meta.get("applied", {})
    updated = 0
    for name, info in content.items():
        doc = await db.pois.find_one({"name": name}, {"_id": 0})
        if not doc:
            continue
        done = set(applied.get(name, []))
        patch = {}
        for field in FIELDS:
            if field not in info or field in done:
                continue
            current = doc.get(field)
            empty = current in (None, "", [], False)
            if field == "description" and current == default_descriptions.get(name):
                empty = True
            if empty:
                patch[field] = info[field]
            done.add(field)
        for field in ALWAYS:
            if field in info and doc.get(field) != info[field]:
                patch[field] = info[field]
        if not doc.get("info_updated"):
            patch["info_updated"] = info.get("info_updated") or CONTENT_DATE
        if patch:
            await db.pois.update_one({"name": name}, {"$set": patch})
            updated += 1
        applied[name] = sorted(done)
    await db.app_meta.update_one({"_id": MARKER}, {"$set": {"applied": applied}}, upsert=True)
    return updated


OLD_QC, NEW_QC = "Quattro Canti e Piazza Pretoria", "Quattro Canti"


async def split_quattro_canti(db) -> bool:
    """Rename the old combined attraction to "Quattro Canti", keeping its id, photo and admin edits.
    Texts still equal to the old built-in ones are cleared so the new texts are applied."""
    doc = await db.pois.find_one({"name": OLD_QC}, {"_id": 0})
    if not doc or await db.pois.find_one({"name": NEW_QC}):
        return False
    content = json.loads(CONTENT.read_text(encoding="utf-8")) if CONTENT.exists() else {}
    old_src = (doc.get("i18n_src") or {})
    patch = {"name": NEW_QC, "lat": 38.1159, "lng": 13.3614, "maps_query": "Quattro Canti, Palermo, Sicilia"}
    unset = {}
    for f in ("description", "duration", "notes"):
        if doc.get(f) and doc.get(f) == old_src.get(f):
            unset[f] = ""
    if doc.get("description") == "Cuore barocco di Palermo.":
        unset["description"] = ""
    upd = {"$set": patch}
    if unset:
        upd["$unset"] = unset
    await db.pois.update_one({"name": OLD_QC}, upd)
    meta = await db.app_meta.find_one({"_id": MARKER}) or {}
    applied = meta.get("applied", {})
    applied.pop(OLD_QC, None)
    applied.pop(NEW_QC, None)
    await db.app_meta.update_one({"_id": MARKER}, {"$set": {"applied": applied}}, upsert=True)
    logger.info("Split %s -> %s (content entry present: %s)", OLD_QC, NEW_QC, NEW_QC in content)
    return True


CORRECTIONS_DIR = Path(__file__).parent / "assets" / "poi"


async def apply_poi_corrections(db) -> int:
    """Bring outdated hours/prices up to date after each check against official sources (corrections_*.json,
    each file applied once). A field is replaced only while it still holds the old text ("" = still empty),
    so changes made in the admin are kept. Fields confirmed by official sources leave the "Da verificare" list."""
    total = 0
    for path in sorted(CORRECTIONS_DIR.glob("corrections_*.json")):
        total += await _apply_corrections_file(db, json.loads(path.read_text(encoding="utf-8")))
    return total


async def _apply_corrections_file(db, data: dict) -> int:
    marker = f"poi_corrections_{data['date']}"
    if await db.app_meta.find_one({"_id": marker}):
        return 0
    content = json.loads(CONTENT.read_text(encoding="utf-8")) if CONTENT.exists() else {}
    touched = set()
    for it in data["items"]:
        doc = await db.pois.find_one({"name": it["name"]}, {"_id": 0})
        new = (content.get(it["name"]) or {}).get(it["field"])
        if not doc or new is None:
            continue
        if (doc.get(it["field"]) or "") == it["old"] and doc.get(it["field"]) != new:
            await db.pois.update_one({"name": it["name"]}, {"$set": {it["field"]: new}})
            touched.add(it["name"])
    for name, fields in data.get("verified", {}).items():
        doc = await db.pois.find_one({"name": name}, {"_id": 0, "to_verify": 1})
        if doc is None:
            continue
        left = [f for f in (doc.get("to_verify") or []) if f not in fields]
        await db.pois.update_one({"name": name}, {"$set": {"to_verify": left}})
        touched.add(name)
    if touched:
        await db.pois.update_many({"name": {"$in": sorted(touched)}}, {"$set": {"info_updated": data["date"]}})
    await db.app_meta.update_one({"_id": marker}, {"$set": {"done": sorted(touched)}}, upsert=True)
    logger.info("POI corrections %s applied to %d attractions", data["date"], len(touched))
    return len(touched)


CHANGES_DIR = Path(__file__).parent / "assets" / "poi"


async def apply_poi_changes(db) -> None:
    """Rename and remove attractions decided with Matteo, one file per decision (changes_*.json, each applied once)."""
    for path in sorted(CHANGES_DIR.glob("changes_*.json")):
        await _apply_changes_file(db, json.loads(path.read_text(encoding="utf-8")))


async def _apply_changes_file(db, data: dict) -> None:
    """A renamed attraction keeps its id, photo, beach link and admin edits; texts still equal to the old built-in
    ones are cleared so the new texts in content.json are applied. Removed attractions are deleted from the catalog."""
    marker = f"poi_changes_{data['date']}"
    if await db.app_meta.find_one({"_id": marker}):
        return
    meta = await db.app_meta.find_one({"_id": MARKER}) or {}
    applied = meta.get("applied", {})
    for old_name, info in data.get("rename", {}).items():
        doc = await db.pois.find_one({"name": old_name}, {"_id": 0})
        if not doc or await db.pois.find_one({"name": info["new"]}):
            continue
        unset = {f: "" for f, v in info.get("old", {}).items() if f in doc and doc.get(f) == v}
        if doc.get("description") and doc.get("description") == info.get("old_default"):
            unset["description"] = ""
        upd = {"$set": {"name": info["new"],
                        **({"lat": info["lat"], "lng": info["lng"]} if "lat" in info else {}),
                        **({"category": info["category"]} if info.get("category") else {})}}
        if unset:
            upd["$unset"] = unset
        await db.pois.update_one({"name": old_name}, upd)
        applied.pop(old_name, None)
        applied.pop(info["new"], None)
        logger.info("Renamed attraction %s -> %s", old_name, info["new"])
    # Same name, new category (only while it is still the old one) and new texts: a text still equal to the
    # old built-in one is cleared, so the new one in content.json is applied; admin edits are kept.
    for name, info in data.get("update", {}).items():
        doc = await db.pois.find_one({"name": name}, {"_id": 0})
        if not doc:
            continue
        upd = {}
        if info.get("category") and doc.get("category") == info.get("from_category", doc.get("category")):
            upd["$set"] = {"category": info["category"]}
        unset = {f: "" for f, v in info.get("old", {}).items() if doc.get(f) == v}
        # Plain values (town, coordinates): set only while the attraction still has the old value.
        fix = {f: pair[1] for f, pair in info.get("set", {}).items() if doc.get(f) == pair[0]}
        if fix:
            upd.setdefault("$set", {}).update(fix)
        if unset:
            upd["$unset"] = unset
            applied[name] = [f for f in applied.get(name, []) if f not in unset]
        if upd:
            await db.pois.update_one({"name": name}, upd)
            logger.info("Updated attraction %s", name)
    for name in data.get("remove", []):
        res = await db.pois.delete_one({"name": name})
        applied.pop(name, None)
        if res.deleted_count:
            logger.info("Removed attraction %s", name)
    await db.app_meta.update_one({"_id": MARKER}, {"$set": {"applied": applied}}, upsert=True)
    await db.app_meta.update_one({"_id": marker}, {"$set": {"done": True}}, upsert=True)


BEACH_ROLES = Path(__file__).parent / "assets" / "poi" / "beach_roles_2026_12.json"


async def apply_beach_roles(db) -> None:
    """Once: link beach attractions to the Beaches section, as decided with Matteo (December 2026).
    "both" = attraction that is also a beach; "beach" = shown only in the Beaches section (the attraction is
    kept, hidden from the attractions list, so it can be brought back from the admin). Attractions whose
    role was already set in the admin are left alone."""
    if not BEACH_ROLES.exists():
        return
    data = json.loads(BEACH_ROLES.read_text(encoding="utf-8"))
    marker = f"beach_roles_{data['date']}"
    if await db.app_meta.find_one({"_id": marker}):
        return
    for name, (role, beach_id) in data.get("roles", {}).items():
        res = await db.pois.update_one(
            {"name": name, "$or": [{"beach_role": {"$exists": False}}, {"beach_role": None}]},
            {"$set": {"beach_role": role, "beach_id": beach_id}},
        )
        if res.modified_count:
            logger.info("Attraction %s -> %s (%s)", name, role, beach_id)
    for beach_id in data.get("hide_beaches", []):  # beach cards prepared but not shown yet (e.g. closed)
        if not await db.beach_overrides.find_one({"id": beach_id}):
            await db.beach_overrides.insert_one({"id": beach_id, "hidden": True})
    await db.app_meta.update_one({"_id": marker}, {"$set": {"done": True}}, upsert=True)
