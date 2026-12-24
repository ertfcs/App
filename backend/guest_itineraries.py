"""Guests' itineraries kept on the server, and what the host learns from them.

- A guest who entered a valid code gets their itineraries saved here (so they find them on another
  phone too). They are deleted by themselves 5 days after the stay ends.
- Separately, anonymous counts with no name or code: how many times each place went into an
  itinerary (per day), how many PDFs were downloaded and directions opened. These are kept.
"""
import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Callable, List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)
ROME = ZoneInfo("Europe/Rome")
KEEP_DAYS = 5  # after the end of the stay
MAX_ITINERARIES = 10
MAX_STOPS = 60
# The host's own codes: their itineraries are still saved (to find them on another phone), but they
# are not counted and not shown in the admin page.
STAFF_CODES = {"MATTEO26"}


def is_staff(code: str) -> bool:
    return (code or "").strip().upper() in STAFF_CODES


class StopAt(BaseModel):
    d: int
    s: str


class GuestItinerary(BaseModel):
    id: str = Field(max_length=40)
    name: str = Field("", max_length=40)
    ids: List[str] = []
    days: int = 1
    mode: str = "car"
    plan: dict = {}


class GuestItinerariesIn(BaseModel):
    code: str
    active: Optional[str] = None
    itineraries: List[GuestItinerary]


class GuestEventIn(BaseModel):
    code: str
    kind: str  # "dir" (directions opened)


def _iso(v) -> Optional[str]:
    if not isinstance(v, datetime):
        return v
    return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()


def build_router(db, get_current_admin, guest_code_access, now: Callable[[], datetime]) -> APIRouter:
    r = APIRouter()

    def today() -> str:
        return now().astimezone(ROME).date().isoformat()

    async def who(code: str) -> dict:
        acc = await guest_code_access(code)
        if not acc:
            raise HTTPException(status_code=403, detail="Codice non valido o scaduto")
        if acc["kind"] == "booking":
            b = acc["booking"]
            return {"code": b["confirmation_code"], "name": b.get("guest_name") or "", "from": b.get("check_in"), "to": b.get("check_out"),
                    "kind": "booking"}
        c = acc["code_doc"]
        return {"code": c["code"], "name": c.get("note") or "", "from": (c.get("starts_at") or c.get("valid_from") or "")[:10],
                "to": (c.get("ends_at") or c.get("valid_to") or "")[:10], "kind": "access"}

    def delete_after(to: str) -> datetime:
        try:
            end = datetime.combine(date.fromisoformat(to), datetime.max.time().replace(microsecond=0), ROME)
        except Exception:
            end = now()
        return (end + timedelta(days=KEEP_DAYS)).astimezone(timezone.utc)

    async def count(field: str, n: int = 1):
        await db.guest_usage.update_one({"_id": today()}, {"$inc": {field: n}}, upsert=True)

    @r.put("/guest/itineraries")
    async def save(body: GuestItinerariesIn):
        g = await who(body.code)
        pois = {p["id"] for p in await db.pois.find({}, {"_id": 0, "id": 1}).to_list(5000)}
        items = []
        for it in body.itineraries[:MAX_ITINERARIES]:
            ids = [x for x in dict.fromkeys(it.ids) if x in pois][:MAX_STOPS]
            plan = {}
            for k, v in (it.plan or {}).items():
                if k in ids and isinstance(v, dict) and v.get("s") in ("m", "p", "s") and isinstance(v.get("d"), int) and 1 <= v["d"] <= 14:
                    plan[k] = {"d": v["d"], "s": v["s"]}
            items.append({"id": it.id, "name": it.name.strip(), "ids": ids, "days": max(1, min(it.days, 14)),
                          "mode": "foot" if it.mode == "foot" else "car", "plan": plan})
        if is_staff(g["code"]):
            await db.guest_itineraries.update_one(
                {"_id": g["code"]},
                {"$set": {"staff": True, "name": g["name"], "active": body.active, "itineraries": items,
                          "updated_at": now().isoformat(), "delete_after": delete_after(g["to"])}},
                upsert=True,
            )
            return {"ok": True}
        old = await db.guest_itineraries.find_one({"_id": g["code"]}, {"counted": 1, "itins_seen": 1}) or {}
        # anonymous counts: each place once per guest, each itinerary once
        counted = set(old.get("counted") or [])
        new_places = {x for it in items for x in it["ids"]} - counted
        seen = set(old.get("itins_seen") or [])
        new_itins = [it["id"] for it in items if it["ids"] and it["id"] not in seen]
        for pid in new_places:
            await db.guest_place_counts.update_one({"_id": f"{today()}|{pid}"}, {"$set": {"day": today(), "poi": pid}, "$inc": {"n": 1}}, upsert=True)
        if new_itins:
            await count("itineraries", len(new_itins))
        await db.guest_itineraries.update_one(
            {"_id": g["code"]},
            {"$set": {"name": g["name"], "from": g["from"], "to": g["to"], "kind": g["kind"], "active": body.active,
                      "itineraries": items, "updated_at": now().isoformat(), "delete_after": delete_after(g["to"])},
             "$addToSet": {"counted": {"$each": list(new_places)}, "itins_seen": {"$each": new_itins}},
             "$setOnInsert": {"pdf": 0, "dir": 0}},
            upsert=True,
        )
        return {"ok": True}

    @r.get("/guest/itineraries")
    async def load(code: str):
        g = await who(code)
        doc = await db.guest_itineraries.find_one({"_id": g["code"]}, {"_id": 0, "itineraries": 1, "active": 1}) or {}
        return {"itineraries": doc.get("itineraries") or [], "active": doc.get("active")}

    async def mark(code: str, field: str):
        try:
            g = await who(code)
        except HTTPException:
            return
        if is_staff(g["code"]):
            return
        await count(field)
        await db.guest_itineraries.update_one(
            {"_id": g["code"]},
            {"$inc": {field: 1}, "$setOnInsert": {"name": g["name"], "from": g["from"], "to": g["to"], "kind": g["kind"],
                                                   "itineraries": [], "delete_after": delete_after(g["to"])}},
            upsert=True,
        )

    @r.post("/guest/event")
    async def event(body: GuestEventIn):
        if body.kind == "dir":
            await mark(body.code, "dir")
        return {"ok": True}

    r.pdf_downloaded = lambda code: mark(code, "pdf")  # type: ignore[attr-defined]

    @r.get("/admin/guest-itineraries")
    async def admin_view(_: str = Depends(get_current_admin)):
        names = {p["id"]: p.get("name") or "" for p in await db.pois.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(5000)}
        cut = (now().astimezone(ROME).date() - timedelta(days=30)).isoformat()
        tot: dict = {}
        recent: dict = {}
        async for c in db.guest_place_counts.find({}, {"_id": 0}):
            tot[c["poi"]] = tot.get(c["poi"], 0) + c.get("n", 0)
            if c.get("day", "") >= cut:
                recent[c["poi"]] = recent.get(c["poi"], 0) + c.get("n", 0)

        def ranking(m: dict) -> list:
            return [{"id": k, "name": names.get(k, "Luogo eliminato"), "n": v} for k, v in sorted(m.items(), key=lambda x: -x[1])[:15]]

        usage = {"itineraries": 0, "pdf": 0, "dir": 0}
        async for u in db.guest_usage.find({}):
            for k in usage:
                usage[k] += u.get(k, 0)
        guests = []
        async for d in db.guest_itineraries.find({"_id": {"$nin": list(STAFF_CODES)}, "staff": {"$ne": True}},
                                                 {"counted": 0, "itins_seen": 0}).sort("from", -1):
            its = [{**it, "stops": [{"id": x, "name": names.get(x, "Luogo eliminato"), "at": it["plan"].get(x)} for x in it["ids"]]}
                   for it in d.get("itineraries") or []]
            guests.append({"name": d.get("name"), "from": d.get("from"), "to": d.get("to"), "kind": d.get("kind"),
                           "delete_after": _iso(d.get("delete_after")),
                           "pdf": d.get("pdf", 0), "dir": d.get("dir", 0), "itineraries": its})
        return {"keep_days": KEEP_DAYS, "usage": usage, "ranking_all": ranking(tot), "ranking_30": ranking(recent), "guests": guests}

    async def cleanup():
        res = await db.guest_itineraries.delete_many({"delete_after": {"$lt": now()}})
        if res.deleted_count:
            logger.info("Deleted %s guests' itineraries past the keep period", res.deleted_count)

    async def forget_staff_counts():
        """Once: take back out of the anonymous counts what the host's own codes added before they were
        excluded (one per place, most recent day first; PDFs, directions and itineraries likewise)."""
        if await db.settings.find_one({"_id": "staff_counts_removed"}):
            return
        async for d in db.guest_itineraries.find({"_id": {"$in": list(STAFF_CODES)}}):
            for pid in d.get("counted") or []:
                c = await db.guest_place_counts.find_one({"poi": pid, "n": {"$gt": 0}}, sort=[("day", -1)])
                if c:
                    await db.guest_place_counts.update_one({"_id": c["_id"]}, {"$inc": {"n": -1}})
            for field, n in (("pdf", d.get("pdf", 0)), ("dir", d.get("dir", 0)), ("itineraries", len(d.get("itins_seen") or []))):
                while n > 0:
                    u = await db.guest_usage.find_one({field: {"$gt": 0}}, sort=[("_id", -1)])
                    if not u:
                        break
                    k = min(n, u[field])
                    await db.guest_usage.update_one({"_id": u["_id"]}, {"$inc": {field: -k}})
                    n -= k
            await db.guest_itineraries.update_one({"_id": d["_id"]}, {"$set": {"staff": True, "counted": [], "itins_seen": [], "pdf": 0, "dir": 0}})
        await db.guest_place_counts.delete_many({"n": {"$lte": 0}})
        await db.settings.insert_one({"_id": "staff_counts_removed", "at": now().isoformat()})

    async def on_start():
        try:
            await forget_staff_counts()
        except Exception as e:
            logger.warning("Removing the host's own counts failed: %s", e)
        while True:
            try:
                await cleanup()
            except Exception as e:
                logger.warning("Guests' itineraries cleanup failed: %s", e)
            await asyncio.sleep(6 * 3600)

    r.on_start = on_start  # type: ignore[attr-defined]
    r.cleanup = cleanup  # type: ignore[attr-defined]
    return r
