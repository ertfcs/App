"""Official bathing-water data for each beach, from the Ministry of Health's Portale Acque.

Each beach is linked to one or more official monitoring areas in assets/poi/beach_bathing_areas.json
(checked by hand against the area names). The live status of an area (open / banned), its quality
class and the latest sample are fetched from the portal and cached in Mongo for CACHE_HOURS, so bans
show up on the site within half a day without anyone editing the beach.
"""
import asyncio
import json
import logging
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

PORTAL = "https://www.portaleacque.salute.gov.it/PortaleAcquePubblico"
SOURCE_URL = PORTAL + "/mappa"
CACHE_HOURS = 12
# The portal answers JSON only when the Accept header is empty (that is what its own map page sends).
HEADERS = {"Accept": "", "User-Agent": "Mozilla/5.0 (compatible; guide-site bathing info)"}

_MAP = json.loads((Path(__file__).parent / "assets" / "poi" / "beach_bathing_areas.json").read_text(encoding="utf-8"))
BEACHES: dict = _MAP["beaches"]

# Quality class as the portal labels it (popolaQualitAcqua in its area pop-up).
CLASSES = {
    "0": "na", "1": "excellent", "2": "good", "3": "sufficient", "4": "poor",
    "5": "insufficiently_sampled", "6": "new", "7": "changes", "11": "closed",
}

_locks: dict = {}


def _portal_ssl() -> ssl.SSLContext:
    # Certificates are still verified; only the cipher floor is lowered, because the portal's server
    # offers ciphers that OpenSSL 3's default security level rejects (handshake failure otherwise).
    ctx = ssl.create_default_context()
    ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
    return ctx


_SSL = _portal_ssl()


def _parse_area(raw: dict) -> dict:
    bean = raw.get("areaBalneazioneBean") or {}
    samples = raw.get("analisi") or []
    last = samples[0] if samples else None
    stato = bean.get("stato")
    desc = (bean.get("statoDesc") or "").strip()
    return {
        "stato": stato,
        "stato_desc": desc,
        # 1 = Balneabile; every other state the portal uses is a ban or "not for bathing".
        "open": stato == 1,
        "classe": str(bean.get("classe") or "0"),
        "quality": CLASSES.get(str(bean.get("classe") or "0"), "na"),
        "season_from": bean.get("dataInizioStagioneBalneare"),
        "season_to": bean.get("dataFineStagioneBalneare"),
        "last_sample": last.get("dataAnalisi") if last else None,
        "last_sample_over_limits": bool(last.get("flagOltreLimiti")) if last else None,
    }


async def _fetch(code: int) -> dict:
    async with httpx.AsyncClient(timeout=20.0, headers=HEADERS, verify=_SSL) as client:
        r = await client.get(f"{PORTAL}/datiArea", params={"codiceArea": code, "tipoArea": "AB", "isFuoriNorma": ""})
        r.raise_for_status()
        raw = r.json()
    if raw.get("resultCode") not in (None, "OK") or not raw.get("areaBalneazioneBean"):
        raise ValueError(f"portal answer without area data for {code}")
    return _parse_area(raw)


async def area_status(db, code: int) -> dict | None:
    """Cached status of one monitoring area; refreshed after CACHE_HOURS, stale copy kept if the portal is down."""
    now = datetime.now(timezone.utc)
    cached = await db.bathing_cache.find_one({"code": code}, {"_id": 0})
    if cached and datetime.fromisoformat(cached["checked_at"]) > now - timedelta(hours=CACHE_HOURS):
        return cached
    lock = _locks.setdefault(code, asyncio.Lock())
    async with lock:
        cached = await db.bathing_cache.find_one({"code": code}, {"_id": 0})
        if cached and datetime.fromisoformat(cached["checked_at"]) > now - timedelta(hours=CACHE_HOURS):
            return cached
        try:
            data = await _fetch(code)
        except Exception as e:  # portal down or changed: keep showing the last verified copy with its date
            log.warning("bathing: area %s not refreshed: %s", code, e)
            return cached
        doc = {"code": code, **data, "checked_at": now.isoformat()}
        await db.bathing_cache.update_one({"code": code}, {"$set": doc}, upsert=True)
        return doc


async def beach_bathing(db, beach_id: str) -> dict | None:
    entry = BEACHES.get(beach_id)
    if not entry:
        return None
    statuses = await asyncio.gather(*(area_status(db, a["code"]) for a in entry["areas"]))
    areas = []
    for a, st in zip(entry["areas"], statuses):
        if not st:
            continue
        st = {k: v for k, v in st.items() if k != "code"}
        areas.append({**a, **st})
    return {
        "match": entry["match"],  # "same" = the beach's own monitoring point(s), "near" = closest official point
        "areas": areas,
        "source": "Portale Acque – Ministero della Salute",
        "source_url": SOURCE_URL,
    }


REFRESH_EVERY_S = 3600  # how often the background loop looks for areas older than CACHE_HOURS


async def refresh_all(db) -> int:
    """Re-read every monitoring area whose copy is older than CACHE_HOURS, one at a time."""
    codes = sorted({a["code"] for e in BEACHES.values() for a in e["areas"]})
    now = datetime.now(timezone.utc)
    fresh = {d["code"] async for d in db.bathing_cache.find(
        {"checked_at": {"$gt": (now - timedelta(hours=CACHE_HOURS)).isoformat()}}, {"_id": 0, "code": 1})}
    done = 0
    for code in codes:
        if code in fresh:
            continue
        if await area_status(db, code):
            done += 1
        await asyncio.sleep(1)  # gentle on the Ministry's server
    return done


async def refresh_loop(db) -> None:
    """Keep every beach's official data fresh even when nobody opens its page."""
    await asyncio.sleep(60)  # let the server finish starting
    while True:
        try:
            n = await refresh_all(db)
            if n:
                log.info("bathing: %d monitoring areas refreshed from Portale Acque", n)
        except Exception as e:
            log.warning("bathing: background refresh failed, retrying later: %s", e)
        await asyncio.sleep(REFRESH_EVERY_S)


async def summary(db) -> dict:
    """Short status of every beach for the beach list, from the cached copies only (kept fresh by refresh_loop)."""
    cache = {d["code"]: d async for d in db.bathing_cache.find({}, {"_id": 0})}
    out = {}
    for beach_id, entry in BEACHES.items():
        areas = [cache[a["code"]] for a in entry["areas"] if a["code"] in cache]
        if not areas:
            continue
        banned = [a for a in areas if not a.get("open")]
        if not banned:
            state = "open"
        elif entry["match"] == "near":
            state = "ban_near"
        elif len(banned) == len(areas):
            state = "ban"
        else:
            state = "ban_part"
        out[beach_id] = {"state": state, "quality": areas[0].get("quality", "na")}
    return out
