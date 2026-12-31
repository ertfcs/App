"""Controllo periodico di prezzi e orari (cantine, attrazioni, spiagge).

Gratis: il sito legge le pagine ufficiali e confronta solo le righe che parlano di prezzi, orari,
aperture e divieti. Se cambiano, la pagina va in «Da verificare» nell'admin e parte un avviso WhatsApp.
Claude entra solo quando l'admin preme «Analizza con Claude» su una pagina: niente spese automatiche.

Calendario: il 1° di ogni mese; da giugno a settembre anche il 15.
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Awaitable, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

import httpx

from wineries_seed import WINERIES

logger = logging.getLogger(__name__)
TZ = ZoneInfo("Europe/Rome")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "it-IT,it;q=0.9,en;q=0.8"}
NO_TEXT = ("Nessun prezzo o orario leggibile in automatico su questa pagina (probabilmente li carica con JavaScript): "
           "controllala a mano")
CHECK_EVERY_S = 6 * 3600
MAX_LINES = 400
CLAUDE_CENTS_PER_PAGE = 5  # stima mostrata all'admin

_KEYWORDS = re.compile(
    r"€|\beur\b|\beuro\b|\d{1,2}[:.]\d{2}|\b(orari\w*|apert\w*|apertur\w*|chius\w*|prezz\w*|bigliett\w*|ingress\w*|"
    r"tariff\w*|gratuit\w*|gratis|ridott\w*|intero|degustazion\w*|visit[ae]\b|lun(edì)?|mart(edì)?|merc(oledì)?|"
    r"giov(edì)?|ven(erdì)?|sab(ato)?|dom(enica)?|festiv\w*|divieto|vietat\w*|parchegg\w*|balneazion\w*|ztl|"
    r"opening|hours|closed|ticket\w*|price\w*|admission)\b",
    re.IGNORECASE,
)
_BLOCK = re.compile(r"<\s*(br|/p|/div|/li|/h[1-6]|/tr|/td|/th|/section|/article|p|li|tr|h[1-6])\b[^>]*>", re.I)


# ------------------------------------------------------------------ calendario
def period_key(now: datetime) -> str:
    """Un controllo per periodo: mese intero, oppure metà mese da giugno a settembre."""
    d = now.astimezone(TZ)
    if 6 <= d.month <= 9:
        return f"{d.year}-{d.month:02d}-{'a' if d.day < 15 else 'b'}"
    return f"{d.year}-{d.month:02d}"


def next_check(now: datetime) -> str:
    d = now.astimezone(TZ)
    if 6 <= d.month <= 9 and d.day < 15:
        return f"{d.year}-{d.month:02d}-15"
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return f"{y}-{m:02d}-01"


# ------------------------------------------------------------------ testo della pagina
def relevant_lines(page_html: str) -> List[str]:
    """Le righe visibili che parlano di prezzi, orari, aperture o divieti (senza doppioni)."""
    t = re.sub(r"(?is)<(script|style|noscript|svg|template|head)\b.*?</\1>", " ", page_html or "")
    t = re.sub(r"(?s)<!--.*?-->", " ", t)
    t = _BLOCK.sub("\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t).replace("\u00a0", " ")
    out: List[str] = []
    seen = set()
    for raw in t.split("\n"):
        line = re.sub(r"\s+", " ", raw).strip()
        if not (3 <= len(line) <= 400) or not _KEYWORDS.search(line):
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
        if len(out) >= MAX_LINES:
            break
    return out


def lines_hash(lines: List[str]) -> str:
    return hashlib.sha256("\n".join(sorted(l.lower() for l in lines)).encode()).hexdigest()


# ------------------------------------------------------------------ cosa si controlla
async def seed_wineries(db) -> int:
    n = 0
    for w in WINERIES:
        if not await db.wineries.find_one({"key": w["key"]}, {"_id": 1}):
            await db.wineries.insert_one(dict(w))
            n += 1
    return n


def _block(text: str) -> str:
    return (text or "").strip()


async def list_sources(db) -> List[dict]:
    """Ogni pagina da sorvegliare, con i valori che il sito mostra oggi."""
    src: List[dict] = []
    async for w in db.wineries.find({}, {"_id": 0}).sort("n", 1):
        if w.get("url"):
            src.append({"id": f"winery:{w['key']}", "kind": "winery", "ref": w["key"], "label": w["name"],
                        "url": w["url"], "price": "\n".join(w.get("experiences") or []), "hours": w.get("when") or ""})
    async for p in db.pois.find({"ticket_url": {"$nin": [None, ""]}},
                                {"_id": 0, "id": 1, "name": 1, "ticket_url": 1, "price": 1, "hours": 1}).sort("name", 1):
        if p.get("id"):
            src.append({"id": f"poi:{p['id']}", "kind": "poi", "ref": p["id"], "label": p.get("name") or "",
                        "url": p["ticket_url"], "price": _block(p.get("price")), "hours": _block(p.get("hours"))})
    async for e in db.watch_extra.find({}, {"_id": 0}).sort("label", 1):
        src.append({"id": f"extra:{e['id']}", "kind": e.get("kind") or "other", "ref": e["id"], "label": e.get("label") or "",
                    "url": e["url"], "price": "", "hours": "", "note": e.get("note") or ""})
    return src


# ------------------------------------------------------------------ controllo gratuito
async def _fetch_lines(client: httpx.AsyncClient, url: str) -> List[str]:
    for attempt in (1, 2):  # un secondo tentativo per i siti lenti o che chiudono la connessione
        try:
            r = await client.get(url)
            r.raise_for_status()
            return relevant_lines(r.text)
        except (httpx.TransportError, httpx.HTTPStatusError):
            if attempt == 2:
                raise
            await asyncio.sleep(5)
    return []


async def check_source(db, client: httpx.AsyncClient, s: dict) -> str:
    """Controlla una pagina. Ritorna il nuovo stato: new | same | changed | error."""
    now = datetime.now(timezone.utc).isoformat()
    st = await db.watch_state.find_one({"_id": s["id"]}) or {}
    try:
        lines = await _fetch_lines(client, s["url"])
    except Exception as e:  # pagina giù, bloccata o lenta: lo diciamo all'admin, senza avvisi
        msg = str(e)[:200] or type(e).__name__
        await db.watch_state.update_one({"_id": s["id"]}, {"$set": {
            "url": s["url"], "checked_at": now, "error": f"Pagina non raggiungibile ({msg})"}}, upsert=True)
        return "error"
    if not lines:
        await db.watch_state.update_one({"_id": s["id"]}, {"$set": {
            "url": s["url"], "checked_at": now, "error": NO_TEXT}}, upsert=True)
        return "error"
    h = lines_hash(lines)
    base = {"url": s["url"], "checked_at": now, "error": None}
    if not st.get("hash") or st.get("url") != s["url"]:
        await db.watch_state.update_one({"_id": s["id"]}, {"$set": {
            **base, "hash": h, "lines": lines, "status": "ok", "added": [], "removed": [], "proposal": None}}, upsert=True)
        return "new"
    if st["hash"] == h:
        await db.watch_state.update_one({"_id": s["id"]}, {"$set": base})
        return "same"
    new = {l.lower() for l in lines}
    # Se la pagina era già «da verificare», il confronto resta con la versione approvata l'ultima volta.
    ref_lines = st.get("ref_lines") if st.get("status") == "changed" and st.get("ref_lines") else (st.get("lines") or [])
    ref = {l.lower() for l in ref_lines}
    added = [l for l in lines if l.lower() not in ref][:30]
    removed = [l for l in ref_lines if l.lower() not in new][:30]
    if not added and not removed:  # tornata com'era: niente da verificare
        await db.watch_state.update_one({"_id": s["id"]}, {"$set": {
            **base, "hash": h, "lines": lines, "ref_lines": None, "status": "ok", "added": [], "removed": []}})
        return "same"
    await db.watch_state.update_one({"_id": s["id"]}, {"$set": {
        **base, "hash": h, "lines": lines, "ref_lines": ref_lines, "status": "changed",
        "changed_at": now, "proposal": None, "added": added, "removed": removed,
    }})
    return "changed"


async def run_check(db, notify: Optional[Callable[[str], Awaitable[None]]] = None) -> dict:
    sources = await list_sources(db)
    counts = {"new": 0, "same": 0, "changed": 0, "error": 0}
    changed: List[str] = []
    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True, headers=HEADERS) as client:
        for s in sources:
            res = await check_source(db, client, s)
            counts[res] += 1
            if res == "changed":
                changed.append(s["label"])
            await asyncio.sleep(0.5)  # gentile con i siti delle cantine e dei musei
    now = datetime.now(timezone.utc)
    await db.app_meta.update_one({"_id": "price_watch"}, {"$set": {
        "last_run": now.isoformat(), "last_period": period_key(now), "last_counts": counts}}, upsert=True)
    if changed and notify:
        names = ", ".join(changed[:6]) + (f" e altre {len(changed) - 6}" if len(changed) > 6 else "")
        text = (f"🔎 *Controllo prezzi e orari*\n🏠 Appartamento Matteo\n\n"
                f"{len(changed)} {'pagina cambiata' if len(changed) == 1 else 'pagine cambiate'}: {names}.\n"
                f"Apri Admin → Verifiche prezzi e orari.")
        try:
            await notify(text)
        except Exception as e:
            logger.warning("Avviso WhatsApp del controllo prezzi non inviato: %s", e)
    return {"checked": len(sources), **counts, "changed_labels": changed}


async def refresh_loop(db, notify) -> None:
    await asyncio.sleep(120)  # lascia finire l'avvio
    while True:
        try:
            await seed_wineries(db)
            meta = await db.app_meta.find_one({"_id": "price_watch"}) or {}
            if meta.get("last_period") != period_key(datetime.now(timezone.utc)):
                res = await run_check(db, notify)
                logger.info("Controllo prezzi e orari: %s", res)
        except Exception as e:
            logger.warning("Controllo prezzi e orari non riuscito (riprovo più tardi): %s", e)
        await asyncio.sleep(CHECK_EVERY_S)


# ------------------------------------------------------------------ Claude, solo su richiesta
CLAUDE_SYSTEM = (
    "Confronti i prezzi e gli orari pubblicati da una guida per ospiti con il testo attuale della pagina ufficiale. "
    "Usa SOLO informazioni presenti nel testo della pagina: non inventare e non dedurre. "
    "Mantieni lo stile della guida: italiano, frasi brevi, **grassetto** sui prezzi, una esperienza per riga. "
    "Se la pagina non permette di capire un valore, lascia quello della guida e dillo nella nota."
)


def claude_prompt(s: dict, lines: List[str]) -> str:
    page = "\n".join(lines)[:12000]
    return (
        f"Luogo: {s['label']}\nPagina ufficiale: {s['url']}\n\n"
        f"PREZZI/ESPERIENZE oggi nella guida:\n{s.get('price') or '(nessuno)'}\n\n"
        f"ORARI oggi nella guida:\n{s.get('hours') or '(nessuno)'}\n\n"
        f"RIGHE DELLA PAGINA UFFICIALE che parlano di prezzi, orari o aperture:\n{page}\n\n"
        "Rispondi solo con un oggetto JSON, senza altro testo:\n"
        '{"changed": true|false, "price": "testo aggiornato dei prezzi (righe separate da \\n)", '
        '"hours": "testo aggiornato degli orari", "note": "cosa è cambiato, in una o due frasi, o cosa non è chiaro"}'
    )


def parse_claude_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError("Claude non ha restituito un JSON")
    d = json.loads(m.group(0))
    return {"changed": bool(d.get("changed")), "price": str(d.get("price") or ""),
            "hours": str(d.get("hours") or ""), "note": str(d.get("note") or "")}


async def source_by_id(db, sid: str) -> Optional[dict]:
    for s in await list_sources(db):
        if s["id"] == sid:
            return s
    return None


async def apply_values(db, s: dict, price: Optional[str], hours: Optional[str]) -> None:
    """Scrive i valori accettati dall'admin dove il sito li mostra."""
    if s["kind"] == "winery":
        patch: Dict[str, object] = {}
        if price is not None:
            patch["experiences"] = [l.strip() for l in price.split("\n") if l.strip()]
        if hours is not None:
            patch["when"] = hours.strip()
        if patch:
            await db.wineries.update_one({"key": s["ref"]}, {"$set": patch})
    elif s["kind"] == "poi":
        patch = {}
        if price is not None:
            patch["price"] = price.strip()
        if hours is not None:
            patch["hours"] = hours.strip()
        if patch:
            await db.pois.update_one({"id": s["ref"]}, {"$set": patch})


async def mark_verified(db, sid: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    await db.watch_state.update_one({"_id": sid}, {"$set": {
        "status": "ok", "verified_at": now, "added": [], "removed": [], "proposal": None, "ref_lines": None}}, upsert=True)


def new_extra(label: str, url: str, kind: str, note: str = "") -> dict:
    return {"id": uuid.uuid4().hex[:12], "label": label.strip(), "url": url.strip(), "kind": kind, "note": note.strip()}
