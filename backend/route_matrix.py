"""Travel times and distances between the places of the guide, by road (car) and on foot.

They are asked once to openrouteservice (key in ORS_API_KEY) for every pair of places plus the apartment,
and kept in one settings document. Guests then get them instantly, offline too, at no cost per guest.
The table is rebuilt when the host adds, moves or deletes a place, once a month, or from the admin.
Without a key (or before the first build) guests' phones estimate from the straight-line distance.
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException

logger = logging.getLogger(__name__)

DOC_ID = "route_matrix"
# api.openrouteservice.org was switched off on 2026-11-24 (HTTP 410): same key, new address
ORS = "https://api.heigit.org"
PROFILES = {"car": "driving-car", "foot": "foot-walking"}
HOME_ADDRESS = "Via Gioacchino Rossini 40, 90040 Trappeto PA, Italia"
HOME_FALLBACK = (38.0690, 13.0380)  # centre of Trappeto, until the exact address is found
MAX_CELLS = 3500  # openrouteservice: sources x destinations per request (standard plan)
REFRESH_DAYS = 30


def _key() -> str:
    return (os.environ.get("ORS_API_KEY") or "").strip()


def build_router(db, get_current_admin, now_iso: Callable[[], str]) -> APIRouter:
    r = APIRouter()
    state: dict = {"task": None, "again": False, "error": None}

    async def home(client: httpx.AsyncClient) -> tuple:
        doc = await db.settings.find_one({"_id": DOC_ID}, {"home": 1, "home_exact": 1}) or {}
        if doc.get("home_exact") and doc.get("home"):
            return tuple(doc["home"])
        try:
            res = await client.get(f"{ORS}/pelias/v1/search", params={"text": HOME_ADDRESS, "size": 1, "boundary.country": "IT"},
                                   headers={"Authorization": _key()})
            lng, lat = res.json()["features"][0]["geometry"]["coordinates"]
            if abs(lat - HOME_FALLBACK[0]) < 0.05 and abs(lng - HOME_FALLBACK[1]) < 0.05:  # must really be in Trappeto
                return (lat, lng)
        except Exception as e:
            logger.warning("Apartment address not found: %s", e)
        return HOME_FALLBACK

    async def build() -> dict:
        pois = await db.pois.find({}, {"_id": 0, "id": 1, "lat": 1, "lng": 1}).to_list(2000)
        pois = [p for p in pois if isinstance(p.get("lat"), (int, float)) and isinstance(p.get("lng"), (int, float))]
        async with httpx.AsyncClient(timeout=60) as client:
            h = await home(client)
            ids = ["home"] + [p["id"] for p in pois]
            locs = [[h[1], h[0]]] + [[p["lng"], p["lat"]] for p in pois]
            n = len(locs)
            step = max(1, MAX_CELLS // n)
            out: dict = {}
            for name, profile in PROFILES.items():
                secs: list = [None] * n
                metres: list = [None] * n
                for start in range(0, n, step):
                    src = list(range(start, min(n, start + step)))
                    for attempt in range(4):
                        res = await client.post(f"{ORS}/openrouteservice/v2/matrix/{profile}", headers={"Authorization": _key()},
                                                json={"locations": locs, "sources": src, "metrics": ["duration", "distance"]})
                        if res.status_code == 429 and attempt < 3:  # 40 requests a minute at most
                            await asyncio.sleep(20)
                            continue
                        break
                    if res.status_code != 200:
                        raise RuntimeError(f"openrouteservice {res.status_code}: {res.text[:200]}")
                    j = res.json()
                    for k, i in enumerate(src):
                        secs[i] = [None if v is None else round(v) for v in j["durations"][k]]
                        metres[i] = [None if v is None else round(v) for v in j["distances"][k]]
                    await asyncio.sleep(2)
                out[name] = {"s": secs, "m": metres}
        doc = {"ids": ids, "home": list(h), "home_exact": h != HOME_FALLBACK, "car": out["car"], "foot": out["foot"],
               "updated_at": now_iso(), "error": None}
        await db.settings.update_one({"_id": DOC_ID}, {"$set": doc}, upsert=True)
        return doc

    def spawn(delay: float = 0) -> None:
        """Rebuild in the background; several edits close together give one rebuild."""
        if not _key():
            return
        t = state.get("task")
        if t and not t.done():
            state["again"] = True
            return

        async def run():
            await asyncio.sleep(delay)
            while True:
                state["again"] = False
                try:
                    await build()
                    state["error"] = None
                except Exception as e:
                    state["error"] = str(e)[:300]
                    logger.warning("Route table not rebuilt: %s", e)
                    await db.settings.update_one({"_id": DOC_ID}, {"$set": {"error": state["error"]}}, upsert=True)
                if not state["again"]:
                    break
        state["task"] = asyncio.create_task(run())

    def pick(doc: dict, want: list) -> dict:
        index = {pid: i for i, pid in enumerate(doc.get("ids") or [])}
        rows = [index[p] for p in want if p in index]
        found = [p for p in want if p in index]
        res = {"ids": found, "home": doc.get("home"), "updated_at": doc.get("updated_at")}
        def cell(table: list, a: int, b: int):
            row = table[a] if a < len(table) else None
            return row[b] if row and b < len(row) else None

        for name in PROFILES:
            m = doc.get(name) or {}
            res[name] = {k: [[cell(m.get(k) or [], a, b) for b in rows] for a in rows] for k in ("s", "m")}
        return res

    @r.get("/routes")
    async def routes(ids: str = ""):
        """Times (seconds) and distances (metres) between the apartment ("home") and the chosen places."""
        want = ["home"] + [x for x in dict.fromkeys(ids.split(",")) if x and x != "home"][:60]
        doc = await db.settings.find_one({"_id": DOC_ID}, {"_id": 0}) or {}
        if not doc.get("ids"):
            return {"ids": [], "home": doc.get("home") or list(HOME_FALLBACK), "updated_at": None}
        return pick(doc, want)

    @r.get("/admin/routes")
    async def admin_status(_: str = Depends(get_current_admin)):
        doc = await db.settings.find_one({"_id": DOC_ID}, {"_id": 0, "ids": 1, "updated_at": 1, "error": 1, "home_exact": 1}) or {}
        t = state.get("task")
        return {"key": bool(_key()), "places": max(0, len(doc.get("ids") or []) - 1), "updated_at": doc.get("updated_at"),
                "error": doc.get("error"), "running": bool(t and not t.done()), "home_exact": bool(doc.get("home_exact"))}

    @r.post("/admin/routes/refresh")
    async def admin_refresh(_: str = Depends(get_current_admin)):
        if not _key():
            raise HTTPException(status_code=400, detail="Manca la chiave ORS_API_KEY su Render")
        spawn()
        return {"ok": True}

    async def on_start():
        state["start"] = asyncio.current_task()
        await asyncio.sleep(45)
        try:
            doc = await db.settings.find_one({"_id": DOC_ID}, {"updated_at": 1, "ids": 1}) or {}
            old = doc.get("updated_at")
            n = await db.pois.count_documents({})
            stale = not old or datetime.fromisoformat(old) < datetime.now(timezone.utc) - timedelta(days=REFRESH_DAYS)
            if stale or len(doc.get("ids") or []) != n + 1:
                spawn()
        except Exception as e:
            logger.warning("Route table check failed: %s", e)

    r.on_start = on_start  # type: ignore[attr-defined]
    r.places_changed = lambda: spawn(60)  # type: ignore[attr-defined]
    return r
