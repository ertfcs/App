from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

import os
import uuid
import secrets
import logging
import string
import asyncio
import json
import base64
import collections
import io
import html
import re
import time
import unicodedata
from io import BytesIO
from datetime import datetime, timezone, timedelta, date
from zoneinfo import ZoneInfo
from typing import Dict, List, Optional

import jwt
import bcrypt
import httpx
from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request, UploadFile, File
from fastapi.responses import FileResponse, Response
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field

from llm_client import LlmChat, UserMessage

# Carmelo IA helpers
from poi_tickets import apply_poi_tickets
from price_plan_2027 import apply_price_plan, apply_price_plan_v2, apply_price_plan_v3
from faq_drafts import apply_faq_drafts, apply_faq_fixes, apply_host_fixes
from poi_content import apply_beach_roles, apply_poi_changes, apply_poi_content, apply_poi_corrections, split_quattro_canti
import seo
import bathing
import price_watch

from carmelo_content import (
    SUPPORTED_LANGS,
    FAQ_CATEGORIES,
    FAQ_SEED_STUBS,
    slugify as content_slugify,
    get_text_for_lang,
    translate_faq as content_translate_faq,
    search_faqs as content_search_faqs,
)


import object_storage

# ============================================================
# Setup
# ============================================================
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

JWT_SECRET = os.environ['JWT_SECRET']
JWT_ALGORITHM = "HS256"
ADMIN_USERNAME = os.environ['ADMIN_USERNAME']
ADMIN_PASSWORD = os.environ['ADMIN_PASSWORD']
LLM_API_KEY = ""  # non usata: la chiave è ANTHROPIC_API_KEY (vedi llm_client.py)

# The interactive API docs (/docs, /openapi.json) listed every endpoint to anyone: off in production.
app = FastAPI(title="Appartamento Matteo API", docs_url=None, redoc_url=None, openapi_url=None)
api = APIRouter(prefix="/api")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("appmatteo")


# ============================================================
# Helpers
# ============================================================
ROME = ZoneInfo("Europe/Rome")


def _rome_dt(v: str) -> datetime:
    """Parse "YYYY-MM-DDTHH:MM[:SS]" as Italian time (an offset in the string wins)."""
    d = datetime.fromisoformat(v.strip())
    return d if d.tzinfo else d.replace(tzinfo=ROME)


async def guest_code_access(code: str) -> Optional[dict]:
    """Who a guest code belongs to, if it is valid right now; None otherwise.
    - booking code: from the host's approval until 23:59:59 (Italian time) of the check-out day;
    - guest access code (discount_codes type "ai_access"): between starts_at and ends_at
      (older codes without a time: from valid_from 00:00 to valid_to 23:59:59)."""
    c = (code or "").strip().upper()[:40]
    if not c:
        return None
    now = now_utc()
    b = await db.bookings.find_one({"confirmation_code": c, "status": "approved"}, {"_id": 0})
    if b:
        try:
            end = datetime.combine(date.fromisoformat(b["check_out"]), datetime.max.time().replace(microsecond=0), ROME)
        except Exception:
            return None
        if now > end:
            return None
        return {"kind": "booking", "booking": b, "expires_at": end.astimezone(timezone.utc).isoformat()}
    ai = await db.discount_codes.find_one({"code": c, "active": True, "type": "ai_access"}, {"_id": 0})
    if not ai:
        return None
    try:
        start = _rome_dt(ai["starts_at"]) if ai.get("starts_at") else datetime.combine(date.fromisoformat(ai["valid_from"]), datetime.min.time(), ROME)
        end = _rome_dt(ai["ends_at"]) if ai.get("ends_at") else datetime.combine(date.fromisoformat(ai["valid_to"]), datetime.max.time().replace(microsecond=0), ROME)
    except Exception:
        return None
    if not (start <= now <= end):
        return None
    return {"kind": "ai_access", "code_doc": ai, "expires_at": end.astimezone(timezone.utc).isoformat()}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(pwd: str) -> str:
    return bcrypt.hashpw(pwd.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode(), hashed.encode())
    except Exception:
        return False


def create_token(username: str) -> str:
    payload = {
        "sub": username,
        "exp": now_utc() + timedelta(days=7),
        "iat": now_utc(),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


async def get_current_admin(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    token = None
    if auth.startswith("Bearer "):
        token = auth[7:]
    if not token:
        # fallback per download diretti (es. apertura PDF in nuova scheda su iPad)
        token = request.query_params.get("token")
    if not token:
        raise HTTPException(status_code=401, detail="Non autenticato")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("sub") != ADMIN_USERNAME:
            raise HTTPException(status_code=401, detail="Non autorizzato")
        return payload["sub"]
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token scaduto")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token non valido")


def gen_confirmation_code(length: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


# ============================================================
# WhatsApp notifications (CallMeBot)
# ============================================================
def _normalize_phone(raw: str) -> str:
    """Strip spaces/dashes/parens but keep leading +. CallMeBot accepts both with and without +."""
    if not raw:
        return ""
    s = str(raw).strip()
    has_plus = s.startswith("+")
    digits = "".join(ch for ch in s if ch.isdigit())
    return ("+" + digits) if has_plus else digits


async def _send_whatsapp_raw(phone: str, api_key: str, text: str) -> dict:
    """Low-level call to CallMeBot. Returns {ok, status, body}. Never raises."""
    p = _normalize_phone(phone)
    if not p or not api_key or not text:
        return {"ok": False, "status": 0, "body": "missing config (phone/api_key/text)"}
    url = "https://api.callmebot.com/whatsapp.php"
    params = {"phone": p, "text": text, "apikey": api_key}
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            r = await client.get(url, params=params)
            body = (r.text or "")[:300]
            # CallMeBot returns plain text. "Message queued" / "Message Sent" / etc. on success.
            ok = r.status_code == 200 and ("queue" in body.lower() or "sent" in body.lower() or "success" in body.lower())
            return {"ok": ok, "status": r.status_code, "body": body}
    except Exception as e:
        logging.warning(f"WhatsApp send failed: {e}")
        return {"ok": False, "status": 0, "body": str(e)[:200]}


async def send_whatsapp_notification(event: str, text: str) -> None:
    """High-level fire-and-forget notification. event is one of:
       'new_request' | 'approved' | 'rejected' | 'deleted' | 'manual' | 'price_watch' | 'test'.
       Looks up settings; if disabled or the event toggle is off, silently no-op."""
    cfg = await db.settings.find_one({"_id": "whatsapp"}, {"_id": 0})
    if not cfg or not cfg.get("enabled"):
        return
    if event != "test":
        toggle_map = {
            "new_request": "notify_new_request",
            "approved": "notify_approved",
            "manual": "notify_approved",  # treat manual-approved as an approval
            "rejected": "notify_rejected",
            "deleted": "notify_deleted",
        }
        key = toggle_map.get(event)
        if key and not cfg.get(key, False):
            return
        if event == "price_watch" and not cfg.get("notify_price_watch", True):
            return
    phone = cfg.get("phone", "")
    api_key = cfg.get("api_key", "")
    if not phone or not api_key:
        return
    await _send_whatsapp_raw(phone, api_key, text)


def _format_booking_message(title: str, b: dict) -> str:
    """Build a WhatsApp-formatted message body for a booking event."""
    name = b.get("guest_name") or "—"
    email = b.get("guest_email") or "—"
    phone = b.get("guest_phone") or "—"
    ci = b.get("check_in") or "—"
    co = b.get("check_out") or "—"
    guests = b.get("guests") or "—"
    total = ((b.get("quote") or {}).get("total")) or 0
    q = b.get("quote") or {}
    tax_line = None
    if q.get("tourist_tax") and q.get("tourist_tax_included") is False:
        tax_line = f"🏛️ Tassa di soggiorno a parte: € {float(q['tourist_tax']):.2f}"
    source = b.get("source") or "site"
    src_label = "Booking.com" if source == "booking" else "Sito"
    code = b.get("confirmation_code") or ""
    msg = b.get("message") or ""

    # CallMeBot supports WhatsApp markdown: *bold*, _italic_
    lines = [
        f"*{title}*",
        "🏠 Appartamento Matteo",
        "",
        f"👤 *{name}*",
        f"📅 {ci} → {co}",
        f"👥 {guests} ospiti",
        f"❓ Fuori periodo: prezzo da decidere" if q.get("on_request") else f"💰 € {total:.2f}",
    ]
    if tax_line:
        lines.append(tax_line)
    lines += [
        f"🌐 Sorgente: {src_label}",
        f"📧 {email}",
        f"📞 {phone}",
    ]
    if code:
        lines.append(f"🔑 Codice: {code}")
    if msg:
        lines.append(f"💬 _{msg[:200]}_")
    return "\n".join(lines)


def daterange(start: date, end: date):
    """Yield dates in [start, end). end is exclusive (checkout day)."""
    d = start
    while d < end:
        yield d
        d += timedelta(days=1)


# ============================================================
# Models
# ============================================================
class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    token: str
    username: str


class PhotoIn(BaseModel):
    data_url: str  # upload: base64 data URL; stored and returned: /api/files/... address
    filename: Optional[str] = None


class PhotoOut(BaseModel):
    id: str
    data_url: str
    filename: Optional[str] = None
    order: int = 0
    created_at: datetime


class PriceBulkIn(BaseModel):
    dates: List[str]  # YYYY-MM-DD
    price: Optional[float] = None  # site price
    booking_price: Optional[float] = None  # Booking.com price


class FeesIn(BaseModel):
    base_price_per_night: float = 80.0
    base_booking_price_per_night: float = 95.0
    base_guests: int = 2
    extra_person_per_night: float = 15.0
    ac_per_night: float = 5.0
    tourist_tax_per_person_per_night: float = 2.0
    cleaning_fee: float = 40.0
    booking_url: str = "https://www.booking.com/hotel/it/appartamento-matteo-trappeto.it.html?chal_t=1781608143459&force_referer=https%3A%2F%2Fwww.google.com%2F"


class CustomFeeIn(BaseModel):
    name: str
    amount: float
    mode: str  # "per_night" | "per_stay"


class PropertyIn(BaseModel):
    name: str
    location: str
    rooms: int
    bathrooms: int
    kitchen: int
    living_room: int
    max_guests: int
    description: str
    amenities: List[str]


class PhotoOrderIn(BaseModel):
    ids: List[str]


class PoiIn(BaseModel):
    name: str
    category: str  # "art" | "beach" | "nature"
    lat: float
    lng: float
    description: Optional[str] = None
    town: Optional[str] = None
    province: Optional[str] = None  # "PA" | "TP"
    # Rich itinerary fields
    price: Optional[str] = None        # es. "€6 (ridotto €3)"
    hours: Optional[str] = None        # es. "09:00–19:30"
    duration: Optional[str] = None     # es. "2–3 ore"
    best_time: Optional[str] = None    # momento migliore per la visita: "" (qualsiasi) | "morning" | "afternoon" | "evening"
    discount: Optional[str] = None     # es. "Gratis 1ª domenica del mese"
    notes: Optional[str] = None        # info utili: es. "Ingresso gratis, ma tetti a pagamento"
    ticket_url: Optional[str] = None   # sito per i biglietti
    maps_url: Optional[str] = None     # link Google Maps per le indicazioni (se vuoto, generato dalle coordinate)
    image_url: Optional[str] = None    # foto (URL o data URL)
    how_to: Optional[str] = None       # come arrivare / mezzi (es. "In auto da Trappeto circa 40 min")
    maps_query: Optional[str] = None   # testo per la ricerca su Google Maps (indirizzo o nome + comune)
    must_see: Optional[bool] = None    # ★ Imperdibile
    tourism: Optional[str] = None      # admin only: "high" | "medium" | "low" ("" = none); never sent to guests
    to_verify: Optional[List[str]] = None  # campi da ricontrollare (solo admin)
    i18n: Optional[dict] = None        # traduzioni {lingua: {campo: testo}} (non modificate dall'admin)
    i18n_src: Optional[dict] = None    # testo italiano da cui è stata fatta ogni traduzione
    image_credit: Optional[str] = None  # "Foto: ..." shown on the photo (required by some licences)
    # Link with the Beaches section: "attraction" (only here), "both" (attraction and beach), "beach" (only in the
    # Beaches section: hidden from the attractions list). beach_id = linked beach; "new" creates one from this card.
    beach_role: Optional[str] = None
    beach_id: Optional[str] = None


class DiscountCodeIn(BaseModel):
    code: str
    type: str = "discount"  # "discount" | "ai_access"
    percent: Optional[float] = None  # required for discount type
    valid_from: str  # YYYY-MM-DD
    valid_to: str    # YYYY-MM-DD
    active: bool = True
    # Guest access codes only: start and end with the time, Italian time ("YYYY-MM-DDTHH:MM[:SS]").
    starts_at: Optional[str] = None
    ends_at: Optional[str] = None
    note: Optional[str] = None  # e.g. the guest's name


class BookingIn(BaseModel):
    guest_name: str
    guest_email: str
    guest_phone: Optional[str] = None
    check_in: str   # YYYY-MM-DD
    check_out: str  # YYYY-MM-DD
    guests: int
    extras: Optional[dict] = None  # {"ac": bool}
    discount_code: Optional[str] = None
    message: Optional[str] = None
    found_via: Optional[str] = None   # «Come ci hai conosciuto?» (FOUND_VIA)
    channel: Optional[str] = None     # where the guest's first visit came from (set by the site, see visit_channel)


class VerifyCodeIn(BaseModel):
    code: str


class ManualBookingIn(BaseModel):
    guest_name: str
    guest_email: Optional[str] = ""
    guest_phone: Optional[str] = None
    check_in: str   # YYYY-MM-DD
    check_out: str  # YYYY-MM-DD
    guests: int = 2
    total_amount: float  # gross amount in EUR
    source: str         # "site" or "booking"
    status: Optional[str] = "approved"  # manual bookings are typically already confirmed
    notes: Optional[str] = None


class VisitIn(BaseModel):
    session_id: str
    path: Optional[str] = "/"
    referrer: Optional[str] = None
    code: Optional[str] = None  # guest code remembered on the device (staff test codes are not counted)
    utm: Optional[str] = None   # utm_source of the link that brought the visitor (first visit of the device)


class StaffDeviceIn(BaseModel):
    session_id: str


class CommissionRatesIn(BaseModel):
    state_pct: float = 21.0       # Tassa di Stato
    booking_pct: float = 15.0     # Commissione Booking
    vat_pct: float = 3.7          # IVA
    bank_pct: float = 1.5         # Transazioni bancarie


class WhatsAppSettingsIn(BaseModel):
    enabled: bool = False
    phone: str = "+393881611514"  # default to Matteo's primary number
    api_key: str = ""             # CallMeBot api key
    notify_new_request: bool = True
    notify_approved: bool = True
    notify_rejected: bool = False
    notify_deleted: bool = False
    notify_price_watch: bool = True  # pagine di prezzi/orari cambiate (controllo mensile)


class WhatsAppTestIn(BaseModel):
    text: Optional[str] = None


SEED_DIR_BASE = Path(__file__).parent


def _read_seed_image(rel_path: str):
    """Foto di partenza salvate nel progetto (backend/assets/seed/)."""
    p = SEED_DIR_BASE / rel_path
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    return p.read_bytes(), mime


# ============================================================
# Startup
# ============================================================
@app.on_event("startup")
async def startup_event():
    # Indexes
    await db.photos.create_index("order")
    await db.price_overrides.create_index("date", unique=True)
    await db.discount_codes.create_index("code", unique=True)
    await db.bookings.create_index("confirmation_code")
    await db.bookings.create_index("check_in")
    await db.visits.create_index("session_id")
    await db.visits.create_index("created_at")
    await db.marketing_content.create_index("created_at")
    await db.image_variants.create_index([("path", 1), ("width", 1)], unique=True)

    # Seed admin
    existing = await db.admin.find_one({"username": ADMIN_USERNAME})
    if not existing:
        await db.admin.insert_one({
            "username": ADMIN_USERNAME,
            "password_hash": hash_password(ADMIN_PASSWORD),
            "created_at": now_utc().isoformat(),
        })
        logger.info("Admin seeded: %s", ADMIN_USERNAME)
    else:
        # Keep hash in sync with env (allows password rotation via env)
        if not verify_password(ADMIN_PASSWORD, existing["password_hash"]):
            await db.admin.update_one(
                {"username": ADMIN_USERNAME},
                {"$set": {"password_hash": hash_password(ADMIN_PASSWORD)}}
            )
            logger.info("Admin password updated from env")

    # Seed default fees if missing
    fees = await db.settings.find_one({"_id": "fees"})
    if not fees:
        defaults = FeesIn().model_dump()
        defaults["_id"] = "fees"
        await db.settings.insert_one(defaults)

    # Seed default commission rates if missing
    rates = await db.settings.find_one({"_id": "commission_rates"})
    if not rates:
        defaults = CommissionRatesIn().model_dump()
        defaults["_id"] = "commission_rates"
        await db.settings.insert_one(defaults)

    # Dicembre 2026: "Quattro Canti e Piazza Pretoria" diviso in due schede. La scheda esistente diventa
    # "Quattro Canti" (stesso id: itinerari e preferiti restano validi); "Piazza Pretoria e Fontana Pretoria"
    # viene aggiunta dal seed qui sotto. Solo se il nome non è stato già cambiato dall'admin.
    await split_quattro_canti(db)
    # Dicembre 2026: schede rinominate, unite o tolte con Matteo (assets/poi/changes_*.json).
    await apply_poi_changes(db)
    # Dicembre 2026: spiagge-attrazioni collegate alla sezione Spiagge ("both") o mostrate solo lì ("beach").
    await apply_beach_roles(db)

    # Seed POIs: inserimento idempotente per nome (case-insensitive).
    # Ad ogni avvio aggiunge solo i POI di DEFAULT_POIS che non esistono ancora,
    # così è facile estendere il catalogo senza dover azzerare il DB.
    existing_names = set()
    async for doc in db.pois.find({}, {"name": 1, "_id": 0}):
        n = (doc.get("name") or "").strip().lower()
        if n:
            existing_names.add(n)
    to_insert = [
        {**p, "id": str(uuid.uuid4())}
        for p in DEFAULT_POIS
        if (p.get("name") or "").strip().lower() not in existing_names
    ]
    if to_insert:
        await db.pois.insert_many(to_insert)
        logger.info("Seeded %d new POIs (total catalog now: %d)",
                    len(to_insert), len(existing_names) + len(to_insert))
    await seed_booking_window()
    n_plan = await apply_price_plan(db)
    if n_plan:
        logger.info("Listino 2027: %d giorni inseriti nel calendario prezzi", n_plan)
    n_plan2 = await apply_price_plan_v2(db)
    if n_plan2:
        logger.info("Listino 2027: prezzo sito aggiornato su %d giorni (Genius − 10 €)", n_plan2)
    n_plan3 = await apply_price_plan_v3(db)
    if n_plan3:
        logger.info("Listino 2027: prezzi aggiornati su %d giorni (Booking −20%%, sito −10 €)", n_plan3)
    n_faq = await apply_faq_drafts(db)
    n_faq += await apply_faq_fixes(db)
    n_faq += await apply_host_fixes(db)
    asyncio.create_task(translate_published_faqs())
    await remove_salinelle_once()
    if n_faq:
        logger.info("FAQ: %d bozze preparate per l'host", n_faq)
    n_reset = await reset_visits_once()
    if n_reset:
        logger.info("Statistiche: %d visite azzerate (copiate in visits_archive)", n_reset)
    n_tickets = await apply_poi_tickets(db)
    if n_tickets:
        logger.info("Ticket info filled for %d POIs", n_tickets)
    n_content = await apply_poi_content(db, {p["name"]: p.get("description") for p in DEFAULT_POIS})
    if n_content:
        logger.info("Texts and practical info filled for %d POIs", n_content)
    await apply_poi_corrections(db)
    try:
        n_photos = await apply_poi_photos()
        n_photos += await apply_poi_photo_replacements()
        n_photos += await apply_house_photo_replacements()
        if n_photos:
            logger.info("Attached %d bundled photos to attractions", n_photos)
        n_beach = await apply_beach_photos()
        n_beach += await apply_beach_photo_replacements()
        if n_beach:
            logger.info("Attached %d bundled photos to beaches", n_beach)
        n_dish = await apply_dish_photos()
        if n_dish:
            logger.info("Attached %d bundled photos to dishes", n_dish)
    except Exception as e:
        logger.warning("Bundled attraction photos not attached (will retry at next start): %s", e)
    await apply_poi_tourism()
    # official bathing-water data of every beach, re-read from the Ministry every 12 hours
    app.state.bathing_task = asyncio.create_task(bathing.refresh_loop(db))
    # prices and hours of wineries/attractions: free page comparison, 1st of the month (and the 15th in Jun–Sep)
    await price_watch.seed_wineries(db)
    app.state.price_watch_task = asyncio.create_task(
        price_watch.refresh_loop(db, lambda text: send_whatsapp_notification("price_watch", text)))
    n_anchor = await apply_beach_itinerary_anchors()
    if n_anchor:
        logger.info("Beaches that can now be added to the itinerary: %d", n_anchor)
    n_zones = await apply_beach_zones()
    if n_zones:
        logger.info("Linked %d beaches to their reserve or island", n_zones)

    # Seed foto Galleria privata (Dashboard → Galleria) dal batch fornito dall'host.
    # Idempotente e "definitivo": usa un registro persistente delle seed_key
    # già consumate (in db.settings._id="private_photos_seed_log"), così una
    # volta seedata una foto NON viene mai più re-inserita — anche se l'admin
    # la elimina dalla dashboard.
    # Portabilità: se qualcuno copia il codice, al primo avvio le foto vengono
    # aggiunte automaticamente. Ai riavvii successivi (o dopo eliminazione)
    # il seed le salta grazie al log persistente.
    GALLERY_SEED = [
        # Batch fornito dall'host (luglio 2026) — Galleria privata Dashboard
        ("galleria_grotta_madonna_lourdes_belvedere.jpg",
         "assets/seed/galleria_grotta_madonna_lourdes_belvedere.jpg"),
        ("galleria_vista_porto_palme_cactus_alba.jpg",
         "assets/seed/galleria_vista_porto_palme_cactus_alba.jpg"),
        ("galleria_balcone_fiorito_petunie_porto.jpg",
         "assets/seed/galleria_balcone_fiorito_petunie_porto.jpg"),
        ("galleria_palma_porticciolo_mare_montagne.jpg",
         "assets/seed/galleria_palma_porticciolo_mare_montagne.jpg"),
        ("galleria_cartello_kiss_me_please_porto.jpg",
         "assets/seed/galleria_cartello_kiss_me_please_porto.jpg"),
        # Batch 2 (luglio 2026) — altre foto iconiche di Trappeto
        ("galleria_belvedere_kiss_me_panchina_rossa.jpg",
         "assets/seed/galleria_belvedere_kiss_me_panchina_rossa.jpg"),
        ("galleria_trappeto_porto_vista_monte_cofano.jpg",
         "assets/seed/galleria_trappeto_porto_vista_monte_cofano.jpg"),
        ("galleria_parco_giochi_bambini_trappeto.jpg",
         "assets/seed/galleria_parco_giochi_bambini_trappeto.jpg"),
        ("galleria_murales_madonna_pescatori_trappeto.jpg",
         "assets/seed/galleria_murales_madonna_pescatori_trappeto.jpg"),
        ("galleria_porticciolo_pescatori_barche_trappeto.jpg",
         "assets/seed/galleria_porticciolo_pescatori_barche_trappeto.jpg"),
    ]
    # Seed_key "legacy" del repo originale che NON devono più essere seedate né
    # ripristinate (l'host non le ha fornite e non le vuole più).
    LEGACY_PRIVATE_SEED_KEYS_TO_PURGE = [
        "edicola_madonna_trappeto.jpg",
        "cartello_kiss_me_please_trappeto.jpg",
        "panchina_rossa_belvedere_trappeto.jpg",
        "vicolo_fiorito_porto_trappeto.jpg",
        "porticciolo_ficodindia_trappeto.jpg",
    ]
    # Rimuovi da MongoDB le foto legacy (una tantum, se ancora presenti)
    try:
        purge_res = await db.private_photos.delete_many(
            {"seed_key": {"$in": LEGACY_PRIVATE_SEED_KEYS_TO_PURGE}}
        )
        if purge_res.deleted_count:
            logger.info("Purged %d legacy private photos", purge_res.deleted_count)
    except Exception as e:
        logger.warning("Legacy private photos purge error: %s", e)
    # Log persistente delle seed_key già utilizzate per la Galleria privata.
    priv_seed_log_doc = await db.settings.find_one({"_id": "private_photos_seed_log"}, {"_id": 0}) or {}
    consumed_priv_seed_keys = set(priv_seed_log_doc.get("consumed", []))
    # Backfill: se una foto è ancora presente in db.private_photos con quella
    # seed_key ma non è nel log, aggiungila subito al log persistente. Così
    # se l'admin la elimina in seguito, non tornerà al prossimo riavvio.
    existing_priv_seed_keys = set()
    async for d in db.private_photos.find({"seed_key": {"$exists": True}}, {"seed_key": 1, "_id": 0}):
        if d.get("seed_key"):
            existing_priv_seed_keys.add(d["seed_key"])
    if existing_priv_seed_keys - consumed_priv_seed_keys:
        consumed_priv_seed_keys = consumed_priv_seed_keys.union(existing_priv_seed_keys)
        await db.settings.update_one(
            {"_id": "private_photos_seed_log"},
            {"$set": {"consumed": list(consumed_priv_seed_keys), "updated_at": now_utc().isoformat()}},
            upsert=True,
        )

    missing = [(fn, url) for (fn, url) in GALLERY_SEED if fn not in consumed_priv_seed_keys]
    if missing:
        newly_consumed_priv = []
        try:
            # Usa max(order)+1 per evitare collisioni quando ci sono già foto
            # inserite (es. dopo cancellazioni parziali).
            max_priv = await db.private_photos.find_one({}, sort=[("order", -1)])
            base_order = (max_priv.get("order", -1) + 1) if max_priv else 0
            async with httpx.AsyncClient(timeout=20.0) as http_seed:
                for i, (filename, url) in enumerate(missing):
                    try:
                        raw_bytes, mime = _read_seed_image(url)
                        data_url = await store_photo_bytes(raw_bytes, mime, filename)
                        await db.private_photos.insert_one({
                            "id": str(uuid.uuid4()),
                            "seed_key": filename,
                            "data_url": data_url,
                            "filename": filename,
                            "order": base_order + i,
                            "created_at": now_utc().isoformat(),
                        })
                        newly_consumed_priv.append(filename)
                    except Exception as e:
                        logger.warning("Gallery seed failed for %s: %s", filename, e)
            if newly_consumed_priv:
                all_consumed_priv = list(consumed_priv_seed_keys.union(newly_consumed_priv))
                await db.settings.update_one(
                    {"_id": "private_photos_seed_log"},
                    {"$set": {"consumed": all_consumed_priv, "updated_at": now_utc().isoformat()}},
                    upsert=True,
                )
                logger.info("Seeded %d foto in Galleria privata", len(newly_consumed_priv))
        except Exception as e:
            logger.warning("Gallery seed error: %s", e)

    # Seed foto Sezione Pubblica (visibili sul sito) dal batch fornito dall'host.
    # Idempotente e "definitivo": usa un registro persistente delle seed_key
    # già consumate (in db.settings), così una volta seedata una foto NON
    # viene mai più re-inserita — anche se l'admin la elimina dalla dashboard.
    # Portabilità: se qualcuno copia il codice, al primo avvio le foto vengono
    # aggiunte automaticamente. Ai riavvii successivi (o dopo eliminazione
    # dall'interfaccia) il seed le salta.
    PUBLIC_PHOTOS_SEED = [
        ("appartamento_matteo_soggiorno_orologio.jpg",
         "assets/seed/appartamento_matteo_soggiorno_orologio.jpg"),
        ("appartamento_matteo_salotto_relax.jpg",
         "assets/seed/appartamento_matteo_salotto_relax.jpg"),
        ("appartamento_matteo_camera_matrimoniale.jpg",
         "assets/seed/appartamento_matteo_camera_matrimoniale.jpg"),
        ("appartamento_matteo_cucina_soggiorno.jpg",
         "assets/seed/appartamento_matteo_cucina_soggiorno.jpg"),
        ("appartamento_matteo_camera_singola.jpg",
         "assets/seed/appartamento_matteo_camera_singola.jpg"),
    ]
    # Log persistente delle seed_key già utilizzate (una tantum, per sempre).
    seed_log_doc = await db.settings.find_one({"_id": "public_photos_seed_log"}, {"_id": 0}) or {}
    consumed_seed_keys = set(seed_log_doc.get("consumed", []))
    # Compat/backfill: se una foto è ancora presente in db.photos con quella
    # seed_key ma non è nel log, aggiungila subito al log persistente. Così, se
    # l'admin la elimina in seguito, non tornerà al prossimo riavvio.
    existing_seed_keys_in_photos = set()
    async for d in db.photos.find({"seed_key": {"$exists": True}}, {"seed_key": 1, "_id": 0}):
        if d.get("seed_key"):
            existing_seed_keys_in_photos.add(d["seed_key"])
    if existing_seed_keys_in_photos - consumed_seed_keys:
        consumed_seed_keys = consumed_seed_keys.union(existing_seed_keys_in_photos)
        await db.settings.update_one(
            {"_id": "public_photos_seed_log"},
            {"$set": {"consumed": list(consumed_seed_keys), "updated_at": now_utc().isoformat()}},
            upsert=True,
        )

    missing_public = [(fn, url) for (fn, url) in PUBLIC_PHOTOS_SEED if fn not in consumed_seed_keys]
    if missing_public:
        newly_consumed = []
        try:
            # Usa max(order)+1 per evitare collisioni quando ci sono già foto
            # inserite (es. dopo cancellazioni parziali).
            max_pub = await db.photos.find_one({}, sort=[("order", -1)])
            base_order_pub = (max_pub.get("order", -1) + 1) if max_pub else 0
            async with httpx.AsyncClient(timeout=20.0) as http_seed_pub:
                for i, (filename, url) in enumerate(missing_public):
                    try:
                        raw_bytes, mime = _read_seed_image(url)
                        data_url = await store_photo_bytes(raw_bytes, mime, filename)
                        await db.photos.insert_one({
                            "id": str(uuid.uuid4()),
                            "seed_key": filename,
                            "data_url": data_url,
                            "filename": filename,
                            "order": base_order_pub + i,
                            "created_at": now_utc().isoformat(),
                        })
                        newly_consumed.append(filename)
                    except Exception as e:
                        logger.warning("Public photos seed failed for %s: %s", filename, e)
            if newly_consumed:
                # Aggiorna il registro persistente: queste seed_key non verranno
                # più re-inserite, anche se l'admin le elimina dalla dashboard.
                all_consumed = list(consumed_seed_keys.union(newly_consumed))
                await db.settings.update_one(
                    {"_id": "public_photos_seed_log"},
                    {"$set": {"consumed": all_consumed, "updated_at": now_utc().isoformat()}},
                    upsert=True,
                )
                logger.info("Seeded %d foto in Sezione Pubblica", len(newly_consumed))
        except Exception as e:
            logger.warning("Public photos seed error: %s", e)

    # Photos saved before December 2026 kept the whole image (base64) inside the database document,
    # so every page that listed photos downloaded all of them at once. Move them to file storage.
    try:
        moved = await move_inline_photos_to_files()
        if moved:
            logger.info("Moved %d photos from the database to file storage", moved)
    except Exception as e:
        logger.warning("Photo move to file storage failed (will retry at next start): %s", e)

    # Guest reviews saved before automatic translation: bundled translations first, then Claude for the rest
    try:
        n = await apply_bundled_review_translations()
        if n:
            logger.info("Applied bundled translations to %d reviews", n)
    except Exception as e:
        logger.warning("Bundled review translations failed: %s", e)
    _spawn_review_translation()


# ============================================================
# Abuse limits (per visitor connection, kept in memory: one server process)
# ============================================================
_hits: Dict[str, List[float]] = {}


def client_ip(request: Request) -> str:
    """The visitor's address. Render sits behind Cloudflare, which sets CF-Connecting-IP itself."""
    h = request.headers
    ip = h.get("cf-connecting-ip") or h.get("x-forwarded-for", "").split(",")[0].strip()
    return ip or (request.client.host if request.client else "unknown")


def _recent(key: str, window: float) -> List[float]:
    now = time.monotonic()
    if len(_hits) > 20000:  # forget idle visitors so memory stays small
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > 3600]:
            _hits.pop(k, None)
    lst = [t for t in _hits.get(key, []) if now - t < window]
    _hits[key] = lst
    return lst


def too_many(bucket: str) -> HTTPException:
    return HTTPException(status_code=429, detail={
        "code": "too_many",
        "message": "Troppe richieste in poco tempo: riprova tra un'ora o scrivici su WhatsApp.",
        "bucket": bucket,
    })


def rate_check(request: Request, bucket: str, limit: int, window: float, record: bool = True) -> str:
    """Refuse when this visitor already used `limit` hits of `bucket` within `window` seconds.
    With record=False only checks; call rate_record() to count a hit (e.g. only failed attempts)."""
    key = f"{bucket}:{client_ip(request)}"
    if len(_recent(key, window)) >= limit:
        raise too_many(bucket)
    if record:
        _hits[key].append(time.monotonic())
    return key


def rate_record(key: str) -> None:
    _hits.setdefault(key, []).append(time.monotonic())


LOGIN_MAX_FAILS, LOGIN_LOCK_S = 5, 15 * 60
CODE_MAX_FAILS = 30          # wrong guest/discount codes per hour
BOOKING_MAX_PER_HOUR = 5
QUESTION_MAX_PER_HOUR = 10


# ============================================================
# Auth
# ============================================================
@api.post("/auth/login", response_model=TokenOut)
async def login(body: LoginIn, request: Request):
    key = f"login:{client_ip(request)}"
    if len(_recent(key, LOGIN_LOCK_S)) >= LOGIN_MAX_FAILS:
        raise HTTPException(status_code=429, detail="Troppi tentativi sbagliati: riprova tra 15 minuti.")
    admin = await db.admin.find_one({"username": ADMIN_USERNAME})
    if (body.username.strip().lower() != ADMIN_USERNAME.lower()
            or not admin or not verify_password(body.password[:200], admin["password_hash"])):
        rate_record(key)
        logger.warning("Failed admin login from %s", client_ip(request))
        raise HTTPException(status_code=401, detail="Credenziali non valide")
    _hits.pop(key, None)
    token = create_token(ADMIN_USERNAME)
    return TokenOut(token=token, username=ADMIN_USERNAME)


@api.get("/auth/me")
async def me(user: str = Depends(get_current_admin)):
    return {"username": user}


# ============================================================
# Property info (static for now)
# ============================================================
@api.get("/property")
async def get_property(lang: str = "it"):
    info = await db.settings.find_one({"_id": "property"})
    if not info:
        info = {
            "_id": "property",
            "name": "Appartamento Matteo",
            "location": "Trappeto (PA), Sicilia",
            "rooms": 2,
            "bathrooms": 1,
            "kitchen": 1,
            "living_room": 1,
            "max_guests": 5,
            "description": "Accogliente appartamento immerso nella tranquillità del borgo marinaro di Trappeto, a pochi passi dal mare cristallino della costa nord-occidentale della Sicilia.",
            "amenities": ["Wi-Fi gratuito", "Aria condizionata", "Cucina attrezzata", "TV", "Lavatrice", "Terrazza"],
        }
        await db.settings.insert_one(info)
    info.pop("_id", None)
    saved_tr = info.pop("i18n", None) or {}
    lang = (lang or "it")[:2].lower()
    if lang != "it":  # the host writes in Italian; translations made when saved, else the ready ones in assets/owner_i18n.json
        tr = lambda t: (saved_tr.get(lang) or {}).get(t) or owner_text(t, lang)  # noqa: E731
        info["description"] = tr(info.get("description") or "")
        info["amenities"] = [tr(a) for a in info.get("amenities") or []]
    return info


PROPERTY_LANGS = ("en", "es", "fr", "de")


def _property_untranslated(texts: list, saved_tr: dict) -> list:
    """Italian texts of the house that still miss a translation in some language."""
    from house_manual import OWNER_I18N
    # very short words like "TV" are the same in every language
    return [t for t in texts if t and len(t) > 4 and any(
        not ((saved_tr.get(lg) or {}).get(t) or (OWNER_I18N.get(lg) or {}).get(t)) for lg in PROPERTY_LANGS)]


async def _translate_property_texts(texts: list) -> dict:
    """Translate the host's Italian texts (description, amenities) into en/es/fr/de with Claude: {lang: {it: tr}}."""
    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"property-i18n-{uuid.uuid4()}",
        system_message=(
            "You translate short Italian texts of a holiday apartment's website (description, amenities). "
            "Reply ONLY with a JSON object: {\"en\": {\"<italian text>\": \"<translation>\", ...}, \"es\": {...}, \"fr\": {...}, \"de\": {...}}, "
            "with every Italian text as a key in every language. Keep meaning and tone; keep names of people and places; "
            "do not add or remove information."
        ),
    )
    raw = (await chat.send_message(UserMessage(text=json.dumps(texts, ensure_ascii=False))) or "").strip()
    out = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    return {lg: {k: str(v) for k, v in (out.get(lg) or {}).items() if k in texts and str(v).strip()} for lg in PROPERTY_LANGS}


@api.put("/property")
async def update_property(body: PropertyIn, _: str = Depends(get_current_admin)):
    data = body.model_dump()
    data["description"] = data["description"].strip()
    data["amenities"] = [a.strip() for a in data["amenities"] if a.strip()]
    old = await db.settings.find_one({"_id": "property"}, {"_id": 0, "i18n": 1}) or {}
    saved_tr = old.get("i18n") or {}
    todo = _property_untranslated([data["description"], *data["amenities"]], saved_tr)
    error = None
    if todo:
        from llm_client import ai_configured
        if not ai_configured():
            error = "Traduzione automatica non disponibile (manca la chiave di Claude su Render)"
        else:
            try:
                new = await _translate_property_texts(todo)
                for lg in PROPERTY_LANGS:
                    saved_tr.setdefault(lg, {}).update(new.get(lg) or {})
            except Exception as e:  # the Italian text is saved anyway
                logger.warning("Property translation failed: %s", e)
                error = "Traduzione automatica non riuscita: riprova a salvare più tardi"
    # keep only translations of texts still in use
    in_use = {data["description"], *data["amenities"]}
    data["i18n"] = {lg: {k: v for k, v in (saved_tr.get(lg) or {}).items() if k in in_use} for lg in PROPERTY_LANGS}
    await db.settings.update_one({"_id": "property"}, {"$set": data}, upsert=True)
    data.pop("i18n")
    data["untranslated"] = _property_untranslated([data["description"], *data["amenities"]], saved_tr)
    data["translation_error"] = error
    return data


@api.get("/admin/property")
async def admin_property(_: str = Depends(get_current_admin)):
    """The house as written by the host (Italian), with the texts that still miss a translation."""
    info = await get_property("it")
    doc = await db.settings.find_one({"_id": "property"}, {"_id": 0, "i18n": 1}) or {}
    info["untranslated"] = _property_untranslated([info.get("description") or "", *(info.get("amenities") or [])], doc.get("i18n") or {})
    return info


# ============================================================
# Photos
# The image itself lives in file storage (object_storage) and is served by /api/files/... with long
# caching; the photo document keeps only its address in "data_url" (name kept for compatibility).
# ============================================================
PHOTO_MAX_BYTES = 10 * 1024 * 1024


async def store_photo_bytes(data: bytes, mime: str, filename: Optional[str] = None) -> str:
    if not (mime or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="Carica un'immagine")
    if len(data) > PHOTO_MAX_BYTES:
        raise HTTPException(status_code=400, detail="Immagine troppo grande (max 10 MB)")
    ext = mime.split("/")[-1].replace("jpeg", "jpg")
    path = f"{object_storage.APP_NAME}/photos/{uuid.uuid4()}.{ext}"
    res = await asyncio.to_thread(object_storage.put_object, path, data, mime)
    await db.files.insert_one({
        "id": str(uuid.uuid4()),
        "storage_path": res["path"],
        "original_filename": filename,
        "content_type": mime,
        "size": len(data),
        "is_deleted": False,
        "created_at": now_utc().isoformat(),
    })
    asyncio.create_task(prepare_image_variants([res["path"]]))
    return f"/api/files/{res['path']}"


async def store_photo(data_url: str, filename: Optional[str] = None) -> str:
    """Save an uploaded photo (data URL) to file storage and return its /api/files address."""
    if data_url.startswith("/api/files/"):
        return data_url
    if not data_url.startswith("data:") or "," not in data_url:
        raise HTTPException(status_code=400, detail="Formato immagine non valido")
    header, b64 = data_url.split(",", 1)
    mime = header[5:].split(";")[0] or "image/jpeg"
    try:
        data = base64.b64decode(b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Immagine non valida")
    return await store_photo_bytes(data, mime, filename)


async def photo_bytes(data_url: str) -> tuple:
    """(bytes, mime) of a photo, whether it is still inline or already in file storage."""
    if data_url.startswith("/api/files/"):
        return await asyncio.to_thread(object_storage.get_object, data_url[len("/api/files/"):])
    header, b64 = data_url.split(",", 1)
    return base64.b64decode(b64), header[5:].split(";")[0] or "image/jpeg"


# Content type of each file being served, so a photo request needs no database read for it.
# Only files that exist are remembered; a deleted file is forgotten in release_photo_file.
_file_types: dict = {}


async def release_photo_file(data_url: Optional[str]) -> None:
    """Stop serving a deleted photo's file when no other photo uses it."""
    if not data_url or not data_url.startswith("/api/files/"):
        return
    for coll in (db.photos, db.private_photos):
        if await coll.find_one({"data_url": data_url}, {"_id": 1}):
            return
    path = data_url[len("/api/files/"):]
    await db.files.update_one({"storage_path": path}, {"$set": {"is_deleted": True}})
    _file_types.pop(path, None)


async def move_inline_photos_to_files() -> int:
    moved = 0
    for coll in (db.photos, db.private_photos):
        async for doc in coll.find({"data_url": {"$regex": "^data:"}}, {"_id": 0, "id": 1, "data_url": 1, "filename": 1}):
            url = await store_photo(doc["data_url"], doc.get("filename"))
            await coll.update_one({"id": doc["id"]}, {"$set": {"data_url": url}})
            moved += 1
    return moved


POI_PHOTOS = ROOT_DIR / "assets" / "poi" / "photos"


async def apply_poi_tourism() -> None:
    """Apply each bundled tourism_*.json once (marker in app_meta): the admin-only tourism levels and the
    places to mark as must-see. A level is set only where the admin has not chosen one yet."""
    for path in sorted((ROOT_DIR / "assets" / "poi").glob("tourism_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        marker = f"poi_tourism_{data['date']}"
        if await db.app_meta.find_one({"_id": marker}):
            continue
        for name in data.get("must_see_add", []):
            await db.pois.update_one({"name": name}, {"$set": {"must_see": True}})
        for name, level in data.get("levels", {}).items():
            if level in TOURISM_LEVELS:
                await db.pois.update_one({"name": name, "tourism": {"$in": [None, ""]}}, {"$set": {"tourism": level}})
        await db.app_meta.update_one({"_id": marker}, {"$set": {"applied_at": now_utc().isoformat()}}, upsert=True)
        logger.info("Tourism levels applied from %s", path.name)


async def apply_poi_photos() -> int:
    """Attach the attraction photos bundled in assets/poi/photos (photos.json: name -> file, credit).
    Each photo is attached once, only to an attraction that has no photo yet; if the admin later removes
    or replaces it, it is not added again."""
    index = POI_PHOTOS / "photos.json"
    if not index.exists():
        return 0
    done_doc = await db.app_meta.find_one({"_id": "poi_photos_seed"}) or {}
    done = set(done_doc.get("done", []))
    added = 0
    for name, info in json.loads(index.read_text(encoding="utf-8")).items():
        if name in done:
            continue
        doc = await db.pois.find_one({"name": name}, {"_id": 0, "id": 1, "image_url": 1})
        if doc is None:
            continue
        if not doc.get("image_url"):
            data = (POI_PHOTOS / info["file"]).read_bytes()
            url = await store_photo_bytes(data, "image/jpeg", info["file"])
            patch = {"image_url": url}
            if info.get("credit"):
                patch["image_credit"] = info["credit"]
            await db.pois.update_one({"name": name}, {"$set": patch})
            added += 1
        done.add(name)
        await db.app_meta.update_one({"_id": "poi_photos_seed"}, {"$set": {"done": sorted(done)}}, upsert=True)
    return added


async def apply_beach_zones() -> int:
    """Link beaches to the reserve or island they are part of (beach_zones_*.json: beach id -> attraction name).
    Each beach is linked once; a choice made later in the admin (even "none") is never overwritten."""
    done_doc = await db.app_meta.find_one({"_id": "beach_zones_seed"}) or {}
    done = set(done_doc.get("done", []))
    linked = 0
    for f in sorted((ROOT_DIR / "assets" / "poi").glob("beach_zones_*.json")):
        for beach_id, poi_name in json.loads(f.read_text(encoding="utf-8"))["zones"].items():
            if beach_id in done:
                continue
            poi = await db.pois.find_one({"name": poi_name}, {"_id": 0, "id": 1})
            if not poi:
                continue  # attraction renamed or removed: try again at the next start
            o = await db.beach_overrides.find_one({"id": beach_id}, {"_id": 0, "zone": 1}) or {}
            if "zone" not in o:
                await db.beach_overrides.update_one({"id": beach_id}, {"$set": {"id": beach_id, "zone": poi["id"]}}, upsert=True)
                linked += 1
            done.add(beach_id)
            await db.app_meta.update_one({"_id": "beach_zones_seed"}, {"$set": {"done": sorted(done)}}, upsert=True)
    return linked


async def apply_beach_itinerary_anchors() -> int:
    """Every built-in beach can be added to the itinerary: the itinerary holds attractions, so a beach with no
    linked attraction gets a hidden one (beach_role "beach": shown only in the Beaches section). Done once per
    beach; deleting it later in the admin is respected."""
    done_doc = await db.app_meta.find_one({"_id": "beach_anchor_seed"}) or {}
    done = set(done_doc.get("done", []))
    linked = {p["beach_id"] async for p in db.pois.find({"beach_role": {"$in": ["both", "beach"]}}, {"_id": 0, "beach_id": 1}) if p.get("beach_id")}
    names = {(p.get("name") or "").strip().lower() async for p in db.pois.find({}, {"_id": 0, "name": 1})}
    added = 0
    for b in seo.GUIDE["beaches"]:
        if b["id"] in done:
            continue
        if b["id"] not in linked:
            name = b["name"] if b["name"].strip().lower() not in names else f'{b["name"]} (spiaggia)'
            await db.pois.insert_one({
                "id": str(uuid.uuid4()), "name": name, "category": "beach", "lat": b["lat"], "lng": b["lng"],
                "town": b["location"], "province": b["prov"], "description": (b.get("text") or {}).get("it", {}).get("desc"),
                "beach_role": "beach", "beach_id": b["id"],
            })
            names.add(name.lower())
            added += 1
        done.add(b["id"])
    await db.app_meta.update_one({"_id": "beach_anchor_seed"}, {"$set": {"done": sorted(done)}}, upsert=True)
    return added


async def apply_poi_photo_replacements() -> int:
    """Once per file (photo_replace_*.json): give an attraction a new bundled photo, decided with Matteo,
    only while it still shows the exact old photo listed in "replaces"; a photo chosen in the admin is kept."""
    changed = 0
    for path in sorted(POI_PHOTOS.glob("photo_replace_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        marker = f"poi_photo_replace_{data['date']}"
        if await db.app_meta.find_one({"_id": marker}):
            continue
        for name, info in data.get("replace", {}).items():
            doc = await db.pois.find_one({"name": name}, {"_id": 0, "image_url": 1})
            if doc is None or doc.get("image_url") not in info.get("replaces", []):
                continue
            url = await store_photo_bytes((POI_PHOTOS / info["file"]).read_bytes(), "image/jpeg", info["file"])
            await db.pois.update_one({"name": name}, {"$set": {"image_url": url, "image_credit": info.get("credit")}})
            changed += 1
            logger.info("Replaced the photo of %s", name)
        await db.app_meta.update_one({"_id": marker}, {"$set": {"done": True}}, upsert=True)
    return changed


HOUSE_PHOTO_REPLACE = ROOT_DIR / "assets" / "seed" / "house_photo_replace.json"


async def apply_house_photo_replacements() -> int:
    """Once per entry: swap a photo of the house for a new one chosen by Matteo, keeping its place in the
    order, only while the old photo (exact file) is still there; a photo changed in the admin is kept."""
    if not HOUSE_PHOTO_REPLACE.exists():
        return 0
    done_doc = await db.app_meta.find_one({"_id": "house_photo_replace"}) or {}
    done = set(done_doc.get("done", []))
    changed = 0
    for old_url, info in json.loads(HOUSE_PHOTO_REPLACE.read_text(encoding="utf-8")).items():
        if old_url in done:
            continue
        if await db.photos.find_one({"data_url": old_url}, {"_id": 0, "id": 1}):
            data = (ROOT_DIR / "assets" / "seed" / info["file"]).read_bytes()
            url = await store_photo_bytes(data, "image/jpeg", info["file"])
            await db.photos.update_one({"data_url": old_url}, {"$set": {"data_url": url, "filename": info["file"]}})
            changed += 1
            logger.info("Replaced house photo %s", old_url)
        done.add(old_url)
        await db.app_meta.update_one({"_id": "house_photo_replace"}, {"$set": {"done": sorted(done)}}, upsert=True)
    return changed


async def apply_beach_photos() -> int:
    """Attach the beach photos bundled in assets/poi/photos (beach_photos.json: beach id -> file, credit).
    Each is attached once, only to a beach card without its own photo; an admin change is never overwritten."""
    index = POI_PHOTOS / "beach_photos.json"
    if not index.exists():
        return 0
    done_doc = await db.app_meta.find_one({"_id": "beach_photos_seed"}) or {}
    done = set(done_doc.get("done", []))
    added = 0
    for beach_id, info in json.loads(index.read_text(encoding="utf-8")).items():
        if beach_id in done:
            continue
        o = await db.beach_overrides.find_one({"id": beach_id}, {"_id": 0, "image": 1}) or {}
        if not o.get("image"):
            data = (POI_PHOTOS / info["file"]).read_bytes()
            url = await store_photo_bytes(data, "image/jpeg", info["file"])
            patch = {"id": beach_id, "image": url}
            if info.get("credit"):
                patch["image_credit"] = info["credit"]
            await db.beach_overrides.update_one({"id": beach_id}, {"$set": patch}, upsert=True)
            added += 1
        done.add(beach_id)
        await db.app_meta.update_one({"_id": "beach_photos_seed"}, {"$set": {"done": sorted(done)}}, upsert=True)
    return added

async def apply_beach_photo_replacements() -> int:
    """Once per beach (beach_photo_replace.json): swap a beach photo for a sharper version of the same picture,
    only while the beach still shows the exact old photo listed in "replaces"; a photo chosen in the admin is kept."""
    index = POI_PHOTOS / "beach_photo_replace.json"
    if not index.exists():
        return 0
    done_doc = await db.app_meta.find_one({"_id": "beach_photo_replace"}) or {}
    done = set(done_doc.get("done", []))
    changed = 0
    for beach_id, info in json.loads(index.read_text(encoding="utf-8")).items():
        if beach_id in done:
            continue
        o = await db.beach_overrides.find_one({"id": beach_id}, {"_id": 0, "image": 1}) or {}
        if o.get("image") in info.get("replaces", []):
            url = await store_photo_bytes((POI_PHOTOS / info["file"]).read_bytes(), "image/jpeg", info["file"])
            await db.beach_overrides.update_one({"id": beach_id}, {"$set": {"image": url}})
            changed += 1
            logger.info("Replaced the photo of beach %s", beach_id)
        done.add(beach_id)
        await db.app_meta.update_one({"_id": "beach_photo_replace"}, {"$set": {"done": sorted(done)}}, upsert=True)
    return changed

DISH_PHOTOS = ROOT_DIR / "assets" / "dishes" / "photos"


async def apply_dish_photos() -> int:
    """Attach the dish photos bundled in assets/dishes/photos (dish_photos.json: dish id -> file, credit).
    Each is attached once, only to a dish without its own photo; an admin change is never overwritten,
    except by an entry with a version "v", which replaces the photo once (used to swap a bundled photo)."""
    index = DISH_PHOTOS / "dish_photos.json"
    if not index.exists():
        return 0
    done_doc = await db.app_meta.find_one({"_id": "dish_photos_seed"}) or {}
    done = set(done_doc.get("done", []))
    added = 0
    for dish_id, info in json.loads(index.read_text(encoding="utf-8")).items():
        # "v": a newer bundled photo that replaces an earlier bundled one (applied once per version)
        key = f"{dish_id}@v{info['v']}" if info.get("v") else dish_id
        if key in done:
            continue
        o = await db.dish_overrides.find_one({"id": dish_id}, {"_id": 0, "image": 1}) or {}
        if not o.get("image") or info.get("v"):
            data = (DISH_PHOTOS / info["file"]).read_bytes()
            url = await store_photo_bytes(data, "image/jpeg", info["file"])
            patch = {"id": dish_id, "image": url}
            if info.get("credit"):
                patch["image_credit"] = info["credit"]
            await db.dish_overrides.update_one({"id": dish_id}, {"$set": patch}, upsert=True)
            added += 1
        done.add(key)
        await db.app_meta.update_one({"_id": "dish_photos_seed"}, {"$set": {"done": sorted(done)}}, upsert=True)
    return added


@api.get("/photos", response_model=List[PhotoOut])
async def list_photos():
    cur = db.photos.find({}, {"_id": 0}).sort("order", 1)
    items = await cur.to_list(200)
    return items


@api.post("/photos", response_model=PhotoOut)
async def upload_photo(body: PhotoIn, _: str = Depends(get_current_admin)):
    count = await db.photos.count_documents({})
    photo = {
        "id": str(uuid.uuid4()),
        "data_url": await store_photo(body.data_url, body.filename),
        "filename": body.filename,
        "order": count,
        "created_at": now_utc().isoformat(),
    }
    await db.photos.insert_one(photo)
    photo.pop("_id", None)
    return photo


@api.delete("/photos/{photo_id}")
async def delete_photo(photo_id: str, _: str = Depends(get_current_admin)):
    doc = await db.photos.find_one({"id": photo_id}, {"_id": 0, "data_url": 1})
    res = await db.photos.delete_one({"id": photo_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Foto non trovata")
    await release_photo_file((doc or {}).get("data_url"))
    return {"ok": True}


@api.put("/photos/reorder")
async def reorder_photos(body: PhotoOrderIn, _: str = Depends(get_current_admin)):
    for i, pid in enumerate(body.ids):
        await db.photos.update_one({"id": pid}, {"$set": {"order": i}})
    return {"ok": True}


# ============================================================
# Private photos (Galleria — non visibili al pubblico)
# ============================================================
@api.get("/gallery-photos", response_model=List[PhotoOut])
async def list_gallery_photos():
    """Public read of the admin 'Galleria' photos: the guest home shows them after the house photos."""
    cur = db.private_photos.find({}, {"_id": 0}).sort("order", 1)
    return await cur.to_list(500)


@api.get("/private-photos", response_model=List[PhotoOut])
async def list_private_photos(_: str = Depends(get_current_admin)):
    cur = db.private_photos.find({}, {"_id": 0}).sort("order", 1)
    return await cur.to_list(500)


@api.post("/private-photos", response_model=PhotoOut)
async def upload_private_photo(body: PhotoIn, _: str = Depends(get_current_admin)):
    count = await db.private_photos.count_documents({})
    photo = {
        "id": str(uuid.uuid4()),
        "data_url": await store_photo(body.data_url, body.filename),
        "filename": body.filename,
        "order": count,
        "created_at": now_utc().isoformat(),
    }
    await db.private_photos.insert_one(photo)
    photo.pop("_id", None)
    return photo


@api.delete("/private-photos/{photo_id}")
async def delete_private_photo(photo_id: str, _: str = Depends(get_current_admin)):
    doc = await db.private_photos.find_one({"id": photo_id}, {"_id": 0, "data_url": 1})
    res = await db.private_photos.delete_one({"id": photo_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Foto non trovata")
    await release_photo_file((doc or {}).get("data_url"))
    return {"ok": True}


@api.put("/private-photos/reorder")
async def reorder_private_photos(body: PhotoOrderIn, _: str = Depends(get_current_admin)):
    for i, pid in enumerate(body.ids):
        await db.private_photos.update_one({"id": pid}, {"$set": {"order": i}})
    return {"ok": True}


@api.post("/private-photos/{photo_id}/promote", response_model=PhotoOut)
async def promote_private_photo(photo_id: str, _: str = Depends(get_current_admin)):
    """Sposta una foto dalla galleria privata a quelle pubbliche."""
    src = await db.private_photos.find_one({"id": photo_id}, {"_id": 0})
    if not src:
        raise HTTPException(status_code=404, detail="Foto non trovata")
    count = await db.photos.count_documents({})
    dst = {
        "id": str(uuid.uuid4()),
        "data_url": src.get("data_url"),
        "filename": src.get("filename"),
        "order": count,
        "created_at": now_utc().isoformat(),
    }
    await db.photos.insert_one(dst)
    await db.private_photos.delete_one({"id": photo_id})
    dst.pop("_id", None)
    return dst


@api.post("/photos/{photo_id}/demote", response_model=PhotoOut)
async def demote_public_photo(photo_id: str, _: str = Depends(get_current_admin)):
    """Sposta una foto pubblica nella galleria privata (nasconde dal sito)."""
    src = await db.photos.find_one({"id": photo_id}, {"_id": 0})
    if not src:
        raise HTTPException(status_code=404, detail="Foto non trovata")
    count = await db.private_photos.count_documents({})
    dst = {
        "id": str(uuid.uuid4()),
        "data_url": src.get("data_url"),
        "filename": src.get("filename"),
        "order": count,
        "created_at": now_utc().isoformat(),
    }
    await db.private_photos.insert_one(dst)
    await db.photos.delete_one({"id": photo_id})
    dst.pop("_id", None)
    return dst


# ============================================================
# Custom fees
# ============================================================
@api.get("/custom-fees")
async def list_custom_fees():
    cur = db.custom_fees.find({}, {"_id": 0}).sort("name", 1)
    return await cur.to_list(100)


@api.post("/custom-fees")
async def create_custom_fee(body: CustomFeeIn, _: str = Depends(get_current_admin)):
    if body.mode not in ("per_night", "per_stay"):
        raise HTTPException(status_code=400, detail="Modalità non valida")
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Nome obbligatorio")
    doc = {
        "id": str(uuid.uuid4()),
        "name": body.name.strip(),
        "amount": body.amount,
        "mode": body.mode,
        "created_at": now_utc().isoformat(),
    }
    await db.custom_fees.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/custom-fees/{fee_id}")
async def update_custom_fee(fee_id: str, body: CustomFeeIn, _: str = Depends(get_current_admin)):
    if body.mode not in ("per_night", "per_stay"):
        raise HTTPException(status_code=400, detail="Modalità non valida")
    res = await db.custom_fees.update_one(
        {"id": fee_id},
        {"$set": {"name": body.name.strip(), "amount": body.amount, "mode": body.mode}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Costo non trovato")
    return {"ok": True}


@api.delete("/custom-fees/{fee_id}")
async def delete_custom_fee(fee_id: str, _: str = Depends(get_current_admin)):
    res = await db.custom_fees.delete_one({"id": fee_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Costo non trovato")
    return {"ok": True}


# ============================================================
# Fees / Settings
# ============================================================
@api.get("/fees")
async def get_fees():
    doc = await db.settings.find_one({"_id": "fees"}, {"_id": 0})
    if not doc:
        doc = FeesIn().model_dump()
    return doc


@api.put("/fees")
async def update_fees(body: FeesIn, _: str = Depends(get_current_admin)):
    data = body.model_dump()
    await db.settings.update_one({"_id": "fees"}, {"$set": data}, upsert=True)
    return data


# ============================================================
# Prices
# ============================================================
@api.get("/prices")
async def get_prices():
    cur = db.price_overrides.find({}, {"_id": 0})
    items = await cur.to_list(2000)
    return items


@api.post("/prices/bulk")
async def bulk_set_prices(body: PriceBulkIn, _: str = Depends(get_current_admin)):
    if not body.dates:
        return {"updated": 0}
    if body.price is None and body.booking_price is None:
        raise HTTPException(status_code=400, detail="Specifica almeno un prezzo")
    update_fields = {}
    if body.price is not None:
        update_fields["price"] = body.price
    if body.booking_price is not None:
        update_fields["booking_price"] = body.booking_price
    for d in body.dates:
        await db.price_overrides.update_one(
            {"date": d},
            {"$set": {"date": d, **update_fields}},
            upsert=True,
        )
    return {"updated": len(body.dates)}


@api.delete("/prices/bulk")
async def bulk_delete_prices(body: PriceBulkIn, _: str = Depends(get_current_admin)):
    # Reset: remove the overrides for those dates entirely (both site + booking)
    res = await db.price_overrides.delete_many({"date": {"$in": body.dates}})
    return {"deleted": res.deleted_count}


# ============================================================
# Discount codes
# ============================================================
@api.get("/discount-codes")
async def list_codes(_: str = Depends(get_current_admin)):
    cur = db.discount_codes.find({}, {"_id": 0}).sort("created_at", -1)
    items = await cur.to_list(500)
    # Ensure backward compat: items without type are treated as discount
    for it in items:
        it.setdefault("type", "discount")
    return items


@api.post("/discount-codes")
async def create_code(body: DiscountCodeIn, _: str = Depends(get_current_admin)):
    code = body.code.strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="Codice non valido")
    if body.type not in ("discount", "ai_access"):
        raise HTTPException(status_code=400, detail="Tipo non valido")
    if body.type == "discount" and (body.percent is None or body.percent <= 0):
        raise HTTPException(status_code=400, detail="Percentuale obbligatoria per i codici sconto")
    starts_at = ends_at = None
    if body.type == "ai_access" and (body.starts_at or body.ends_at):
        try:
            sa = _rome_dt(body.starts_at or f"{body.valid_from}T00:00")
            ea = _rome_dt(body.ends_at or f"{body.valid_to}T23:59:59")
        except Exception:
            raise HTTPException(status_code=400, detail="Data o ora non valida")
        if ea <= sa:
            raise HTTPException(status_code=400, detail="La fine deve essere dopo l'inizio")
        starts_at, ends_at = sa.isoformat(), ea.isoformat()
        body.valid_from, body.valid_to = sa.astimezone(ROME).date().isoformat(), ea.astimezone(ROME).date().isoformat()
    if body.valid_from > body.valid_to:
        raise HTTPException(status_code=400, detail="Date non valide")
    doc = {
        "id": str(uuid.uuid4()),
        "code": code,
        "type": body.type,
        "percent": body.percent if body.type == "discount" else None,
        "valid_from": body.valid_from,
        "valid_to": body.valid_to,
        "starts_at": starts_at,
        "ends_at": ends_at,
        "note": (body.note or "").strip()[:80] or None,
        "active": body.active,
        "created_at": now_utc().isoformat(),
    }
    try:
        await db.discount_codes.insert_one(doc)
    except Exception:
        raise HTTPException(status_code=400, detail="Codice già esistente")
    doc.pop("_id", None)
    return doc


@api.delete("/discount-codes/expired")
async def delete_expired_codes(_: str = Depends(get_current_admin)):
    today = now_utc().date().isoformat()
    res = await db.discount_codes.delete_many({"valid_to": {"$lt": today}})
    return {"deleted": res.deleted_count}


@api.delete("/discount-codes/{code_id}")
async def delete_code(code_id: str, _: str = Depends(get_current_admin)):
    res = await db.discount_codes.delete_one({"id": code_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Codice non trovato")
    return {"ok": True}


@api.get("/discount-codes/validate/{code}")
async def validate_code(code: str, request: Request):
    rl_key = rate_check(request, "code", CODE_MAX_FAILS, 3600, record=False)
    code = code[:40]
    today = now_utc().date().isoformat()
    doc = await db.discount_codes.find_one(
        {"code": code.upper(), "active": True, "type": "discount"}, {"_id": 0}
    )
    # Backward compat: also match codes that have no 'type' field
    if not doc:
        doc = await db.discount_codes.find_one(
            {"code": code.upper(), "active": True, "type": {"$exists": False}}, {"_id": 0}
        )
    if not doc:
        rate_record(rl_key)
        raise HTTPException(status_code=404, detail="Codice non valido")
    if doc["valid_from"] > today or doc["valid_to"] < today:
        raise HTTPException(status_code=400, detail="Codice scaduto o non ancora attivo")
    return doc


# ============================================================
# Availability + Pricing calculation
# ============================================================
async def get_blocked_dates(skip_booking_id: Optional[str] = None) -> set:
    """Dates blocked by approved bookings."""
    blocked = set()
    q = {"status": "approved"}
    if skip_booking_id:
        q["id"] = {"$ne": skip_booking_id}
    cur = db.bookings.find(q, {"_id": 0, "check_in": 1, "check_out": 1})
    async for b in cur:
        ci = date.fromisoformat(b["check_in"])
        co = date.fromisoformat(b["check_out"])
        for d in daterange(ci, co):
            blocked.add(d.isoformat())
    return blocked


# Booking window: guests can book only inside the open period (Admin → Prezzi).
BOOKING_WINDOW_DEFAULT = {"open_from": "2027-04-01", "open_to": "2027-10-31"}
CLOSED_HORIZON_DAYS = 800


class BookingWindowIn(BaseModel):
    open_from: Optional[str] = None  # YYYY-MM-DD, empty = no limit
    open_to: Optional[str] = None


async def get_booking_window() -> dict:
    doc = await db.settings.find_one({"_id": "booking_window"}, {"_id": 0}) or {}
    return {"open_from": doc.get("open_from") or None, "open_to": doc.get("open_to") or None}


async def get_closed_dates() -> set:
    """Dates outside the open period, from today for about two years (closed to guests)."""
    w = await get_booking_window()
    if not w["open_from"] and not w["open_to"]:
        return set()
    start = date.fromisoformat(w["open_from"]) if w["open_from"] else None
    end = date.fromisoformat(w["open_to"]) if w["open_to"] else None
    today = now_utc().date()
    closed = set()
    for i in range(CLOSED_HORIZON_DAYS):
        d = today + timedelta(days=i)
        if (start and d < start) or (end and d > end):
            closed.add(d.isoformat())
    return closed


async def seed_booking_window():
    if await db.app_meta.find_one({"_id": "booking_window_seeded"}):
        return
    if not await db.settings.find_one({"_id": "booking_window"}):
        await db.settings.insert_one({"_id": "booking_window", **BOOKING_WINDOW_DEFAULT})
    await db.app_meta.update_one({"_id": "booking_window_seeded"}, {"$set": {"done": True}}, upsert=True)


@api.get("/admin/booking-window")
async def admin_get_booking_window(_: str = Depends(get_current_admin)):
    return await get_booking_window()


@api.put("/admin/booking-window")
async def admin_set_booking_window(body: BookingWindowIn, _: str = Depends(get_current_admin)):
    vals = {}
    for k in ("open_from", "open_to"):
        v = (getattr(body, k) or "").strip()
        if v:
            try:
                date.fromisoformat(v)
            except ValueError:
                raise HTTPException(status_code=400, detail="Data non valida (usa AAAA-MM-GG)")
        vals[k] = v or None
    if vals["open_from"] and vals["open_to"] and vals["open_to"] < vals["open_from"]:
        raise HTTPException(status_code=400, detail="La data di fine è prima di quella di inizio")
    await db.settings.update_one({"_id": "booking_window"}, {"$set": vals}, upsert=True)
    return vals


MIN_NIGHTS = 6  # minimo per ogni prenotazione dal sito


async def on_request_nights(check_in: str, check_out: str) -> bool:
    """True when at least one night falls outside the open period: no price, the host decides."""
    closed = await get_closed_dates()
    ci, co = date.fromisoformat(check_in), date.fromisoformat(check_out)
    return any(d.isoformat() in closed for d in daterange(ci, co))


# The tourist tax of Trappeto is paid for at most this many nights of a stay.
TOURIST_TAX_MAX_NIGHTS = 6


async def on_request_quote(check_in: str, check_out: str, guests: int) -> dict:
    nights = (date.fromisoformat(check_out) - date.fromisoformat(check_in)).days
    fees_doc = await db.settings.find_one({"_id": "fees"}, {"_id": 0}) or FeesIn().model_dump()
    rate = float(fees_doc["tourist_tax_per_person_per_night"])
    return {
        "nights": nights,
        "on_request": True,
        "tourist_tax": round(rate * guests * min(nights, TOURIST_TAX_MAX_NIGHTS), 2),
        "tourist_tax_max_nights": TOURIST_TAX_MAX_NIGHTS,
        "tourist_tax_per_person_per_night": round(rate, 2),
        "tourist_tax_included": False,
        "total": 0,
        "booking_total": 0,
        "savings": 0,
    }


@api.get("/availability")
async def availability():
    # Days outside the open period can still be chosen: price on request, host decides.
    blocked = await get_blocked_dates()
    request_dates = await get_closed_dates() - blocked
    prices_cur = db.price_overrides.find({}, {"_id": 0})
    rows = await prices_cur.to_list(2000)
    prices = {p["date"]: p["price"] for p in rows if p.get("price") is not None}
    booking_prices = {p["date"]: p["booking_price"] for p in rows if p.get("booking_price") is not None}
    fees = await db.settings.find_one({"_id": "fees"}, {"_id": 0}) or FeesIn().model_dump()
    return {
        "blocked_dates": sorted(blocked),
        "request_dates": sorted(request_dates),
        "min_nights": MIN_NIGHTS,
        "prices": prices,
        "booking_prices": booking_prices,
        "base_price": fees["base_price_per_night"],
        "base_booking_price": fees.get("base_booking_price_per_night", 0),
        "booking_url": fees.get("booking_url", ""),
    }


async def calculate_quote(check_in: str, check_out: str, guests: int,
                          extras: dict, discount_code: Optional[str]) -> dict:
    ci = date.fromisoformat(check_in)
    co = date.fromisoformat(check_out)
    if co <= ci:
        raise HTTPException(status_code=400, detail="Date non valide")
    nights = (co - ci).days

    fees_doc = await db.settings.find_one({"_id": "fees"}, {"_id": 0}) or FeesIn().model_dump()
    rows_cur = db.price_overrides.find({}, {"_id": 0})
    rows = await rows_cur.to_list(2000)
    prices = {p["date"]: p["price"] for p in rows if p.get("price") is not None}
    booking_prices = {p["date"]: p["booking_price"] for p in rows if p.get("booking_price") is not None}

    base = fees_doc["base_price_per_night"]
    base_b = fees_doc.get("base_booking_price_per_night", 0) or 0

    nightly_total = 0.0
    booking_nightly_total = 0.0
    for d in daterange(ci, co):
        iso = d.isoformat()
        nightly_total += prices.get(iso, base)
        booking_nightly_total += booking_prices.get(iso, base_b)

    extra_guests = max(0, guests - fees_doc["base_guests"])
    extra_guest_fees = extra_guests * fees_doc["extra_person_per_night"] * nights
    ac_fee = fees_doc["ac_per_night"] * nights if (extras or {}).get("ac") else 0
    tourist_tax = fees_doc["tourist_tax_per_person_per_night"] * guests * min(nights, TOURIST_TAX_MAX_NIGHTS)
    cleaning = fees_doc["cleaning_fee"]

    # Custom fees
    custom_fees_cur = db.custom_fees.find({}, {"_id": 0})
    custom_fees = await custom_fees_cur.to_list(100)
    custom_fees_breakdown = []
    custom_fees_total = 0.0
    for cf in custom_fees:
        cost = cf["amount"] * nights if cf["mode"] == "per_night" else cf["amount"]
        custom_fees_total += cost
        custom_fees_breakdown.append({
            "name": cf["name"],
            "amount": cf["amount"],
            "mode": cf["mode"],
            "cost": round(cost, 2),
        })

    subtotal = nightly_total + extra_guest_fees + ac_fee + cleaning + custom_fees_total
    discount_amount = 0.0
    discount_info = None
    if discount_code:
        today = now_utc().date().isoformat()
        dc = await db.discount_codes.find_one(
            {"code": discount_code.upper(), "active": True, "type": {"$ne": "ai_access"}}, {"_id": 0}
        )
        if dc and dc.get("percent") and dc["valid_from"] <= today <= dc["valid_to"]:
            discount_amount = round(subtotal * dc["percent"] / 100.0, 2)
            discount_info = {"code": dc["code"], "percent": dc["percent"]}

    # Tourist tax is shown apart and is NOT part of the total (paid separately)
    total = subtotal - discount_amount

    # Booking total mirrors the site total but uses booking nightly prices and no discount code
    booking_subtotal = booking_nightly_total + extra_guest_fees + ac_fee + cleaning + custom_fees_total
    booking_total = booking_subtotal if booking_nightly_total > 0 else 0
    savings = round(booking_total - total, 2) if booking_total > 0 else 0

    return {
        "nights": nights,
        "nightly_total": round(nightly_total, 2),
        "booking_nightly_total": round(booking_nightly_total, 2),
        "extra_guest_fees": round(extra_guest_fees, 2),
        "ac_fee": round(ac_fee, 2),
        "cleaning_fee": round(cleaning, 2),
        "custom_fees": custom_fees_breakdown,
        "custom_fees_total": round(custom_fees_total, 2),
        "tourist_tax": round(tourist_tax, 2),
        "tourist_tax_per_person_per_night": round(float(fees_doc["tourist_tax_per_person_per_night"]), 2),
        "tourist_tax_max_nights": TOURIST_TAX_MAX_NIGHTS,
        "tourist_tax_included": False,
        "subtotal": round(subtotal, 2),
        "discount_amount": round(discount_amount, 2),
        "discount_info": discount_info,
        "total": round(total, 2),
        "booking_total": round(booking_total, 2),
        "savings": savings,
    }


BOOKING_MAX_NIGHTS = 60
BOOKING_MAX_DAYS_AHEAD = 730
BOOKING_TEXT_LIMITS = {"guest_name": 120, "guest_email": 200, "guest_phone": 40, "message": 2000, "discount_code": 40}


def _bad(code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": code, "message": message, **extra})


async def validate_guest_request(body: "BookingIn") -> None:
    """Checks on what a guest sends from the site (admin bookings are not limited)."""
    try:
        ci, co = date.fromisoformat(body.check_in), date.fromisoformat(body.check_out)
    except (TypeError, ValueError):
        raise _bad("dates_range", "Date non valide.")
    today = now_utc().date()
    if ci < today - timedelta(days=1) or ci > today + timedelta(days=BOOKING_MAX_DAYS_AHEAD):
        raise _bad("dates_range", "La data di arrivo deve essere tra oggi e i prossimi 2 anni.")
    nights = (co - ci).days
    if nights < 1 or nights > BOOKING_MAX_NIGHTS:
        raise _bad("nights_range", f"Il soggiorno può durare da 1 a {BOOKING_MAX_NIGHTS} notti.", max=BOOKING_MAX_NIGHTS)
    if nights < MIN_NIGHTS:
        raise _bad("min_nights", f"Soggiorno minimo {MIN_NIGHTS} notti.", min=MIN_NIGHTS)
    prop = await db.settings.find_one({"_id": "property"}, {"_id": 0, "max_guests": 1}) or {}
    max_guests = int(prop.get("max_guests") or 5)
    if body.guests < 1 or body.guests > max_guests:
        raise _bad("guests_range", f"Gli ospiti possono essere da 1 a {max_guests}.", max=max_guests)
    for field, limit in BOOKING_TEXT_LIMITS.items():
        if len(getattr(body, field) or "") > limit:
            raise _bad("too_long", f"Testo troppo lungo (massimo {limit} caratteri).", max=limit)


@api.post("/quote")
async def quote(body: BookingIn):
    await validate_guest_request(body)
    if await on_request_nights(body.check_in, body.check_out):
        return await on_request_quote(body.check_in, body.check_out, body.guests)
    return await calculate_quote(
        body.check_in, body.check_out, body.guests,
        body.extras or {}, body.discount_code,
    )


# ============================================================
# Bookings
# ============================================================
@api.post("/bookings")
async def create_booking(body: BookingIn, request: Request):
    await validate_guest_request(body)
    rate_check(request, "booking", BOOKING_MAX_PER_HOUR, 3600)
    # Phone number is required to submit a request
    if not body.guest_phone or not body.guest_phone.strip():
        raise HTTPException(status_code=400, detail="Il numero di telefono è obbligatorio")
    if not body.guest_email or "@" not in body.guest_email or "." not in body.guest_email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="L'email è obbligatoria")
    # Validate availability (approved bookings). Dates outside the open period are a request without price.
    blocked = await get_blocked_dates()
    ci = date.fromisoformat(body.check_in)
    co = date.fromisoformat(body.check_out)
    if co <= ci:
        raise HTTPException(status_code=400, detail="Date non valide")
    for d in daterange(ci, co):
        if d.isoformat() in blocked:
            raise HTTPException(status_code=400, detail=f"Data {d.isoformat()} non disponibile")

    on_request = await on_request_nights(body.check_in, body.check_out)
    if on_request:
        quote_data = await on_request_quote(body.check_in, body.check_out, body.guests)
    else:
        quote_data = await calculate_quote(
            body.check_in, body.check_out, body.guests,
            body.extras or {}, body.discount_code,
        )

    doc = {
        "id": str(uuid.uuid4()),
        "guest_name": body.guest_name,
        "guest_email": body.guest_email,
        "guest_phone": body.guest_phone,
        "check_in": body.check_in,
        "check_out": body.check_out,
        "guests": body.guests,
        "extras": body.extras or {},
        "discount_code": body.discount_code,
        "message": body.message,
        "found_via": body.found_via if body.found_via in FOUND_VIA else None,
        "channel": body.channel if body.channel in CHANNELS else None,
        "quote": quote_data,
        "on_request": on_request,
        "source": "site",
        "status": "pending",
        "confirmation_code": None,
        "created_at": now_utc().isoformat(),
    }
    await db.bookings.insert_one(doc)
    doc.pop("_id", None)

    # Fire-and-forget WhatsApp notification
    text = _format_booking_message("📩 NUOVA RICHIESTA DI PRENOTAZIONE", doc)
    asyncio.create_task(send_whatsapp_notification("new_request", text))

    return doc


@api.get("/bookings")
async def list_bookings(_: str = Depends(get_current_admin)):
    cur = db.bookings.find({}, {"_id": 0}).sort("created_at", -1)
    return await cur.to_list(1000)


@api.post("/bookings/{booking_id}/approve")
async def approve_booking(booking_id: str, _: str = Depends(get_current_admin)):
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Prenotazione non trovata")

    # Check no conflict with other approved bookings
    blocked = await get_blocked_dates(skip_booking_id=booking_id)
    ci = date.fromisoformat(b["check_in"])
    co = date.fromisoformat(b["check_out"])
    for d in daterange(ci, co):
        if d.isoformat() in blocked:
            raise HTTPException(
                status_code=400,
                detail=f"Conflitto: la data {d.isoformat()} è già occupata da un'altra prenotazione approvata",
            )

    code = b.get("confirmation_code") or gen_confirmation_code()
    await db.bookings.update_one(
        {"id": booking_id},
        {"$set": {"status": "approved", "confirmation_code": code,
                  "approved_at": now_utc().isoformat()}}
    )
    b["status"] = "approved"
    b["confirmation_code"] = code
    text = _format_booking_message("✅ PRENOTAZIONE APPROVATA", b)
    asyncio.create_task(send_whatsapp_notification("approved", text))
    return {"ok": True, "confirmation_code": code}


@api.post("/bookings/{booking_id}/reject")
async def reject_booking(booking_id: str, _: str = Depends(get_current_admin)):
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    if not b:
        raise HTTPException(status_code=404, detail="Prenotazione non trovata")
    await db.bookings.update_one(
        {"id": booking_id},
        {"$set": {"status": "rejected", "rejected_at": now_utc().isoformat()}}
    )
    b["status"] = "rejected"
    text = _format_booking_message("❌ PRENOTAZIONE RIFIUTATA", b)
    asyncio.create_task(send_whatsapp_notification("rejected", text))
    return {"ok": True}


@api.delete("/bookings/{booking_id}")
async def delete_booking(booking_id: str, _: str = Depends(get_current_admin)):
    b = await db.bookings.find_one({"id": booking_id}, {"_id": 0})
    res = await db.bookings.delete_one({"id": booking_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Prenotazione non trovata")
    if b:
        text = _format_booking_message("🗑️ PRENOTAZIONE ELIMINATA", b)
        asyncio.create_task(send_whatsapp_notification("deleted", text))
    return {"ok": True}


def _norm(s: str) -> str:
    return "".join(ch for ch in (s or "").lower().strip() if ch.isalnum() or ch == " ").strip()



# ============================================================
# Verify code (public) — shared validation for map + itinerary
# ============================================================
@api.post("/verify-code")
async def verify_code(body: VerifyCodeIn, request: Request):
    """Validate a confirmation code. Accepts either:
       - a confirmation_code of an approved booking, OR
       - an active 'ai_access' code from discount_codes (valid for today).
       Returns booking info on success, 403 otherwise.
    """
    code_clean = (body.code or "").strip().upper()[:40]
    if not code_clean:
        raise HTTPException(status_code=400, detail="Codice mancante")
    rl_key = rate_check(request, "code", CODE_MAX_FAILS, 3600, record=False)

    acc = await guest_code_access(code_clean)
    if acc and acc["kind"] == "booking":
        booking = acc["booking"]
        return {
            "valid": True,
            "kind": "booking",
            "guest_name": booking.get("guest_name"),
            "check_in": booking.get("check_in"),
            "check_out": booking.get("check_out"),
            "expires_at": acc["expires_at"],
        }
    if acc:
        return {"valid": True, "kind": "ai_access", "expires_at": acc["expires_at"]}

    rate_record(rl_key)
    raise HTTPException(status_code=403, detail="Codice non valido o scaduto.")



# ============================================================
# Carmelo Content — FAQ + Itinerari PDF + Domande ospiti
# Storage PDF locali in /app/backend/uploads/itineraries
# ============================================================
UPLOAD_DIR_ITINERARIES = ROOT_DIR / "uploads" / "itineraries"
UPLOAD_DIR_ITINERARIES.mkdir(parents=True, exist_ok=True)


def _faq_for_public(doc: dict, lang: str) -> dict:
    """Serializza FAQ per il pubblico nella lingua richiesta."""
    translations = doc.get("translations") or {}
    txt = get_text_for_lang(translations, lang, doc.get("question_it", ""), doc.get("answer_it", ""))
    return {
        "id": doc.get("id"),
        "category": doc.get("category"),
        "question": txt["question"],
        "answer": txt["answer"],
        "language": lang if (lang == "it" or translations.get(lang)) else "it",
        "translation_fallback": lang != "it" and not translations.get(lang),
        "keywords": doc.get("keywords", []),
        "priority": doc.get("priority", 0),
        "published": doc.get("published", False),
        "updated_at": doc.get("updated_at"),
    }


def _itin_for_public(doc: dict, full: bool = False) -> dict:
    """Serializza un itinerario per il pubblico."""
    return {
        "id": doc.get("id"),
        "slug": doc.get("slug"),
        "title": doc.get("title"),
        "subtitle": doc.get("subtitle"),
        "days": doc.get("days", 1),
        "theme": doc.get("theme"),
        "hero_image": doc.get("hero_image"),
        "preview_text": doc.get("preview_text"),
        "tags": doc.get("tags", []),
        "visibility": doc.get("visibility", "code_only"),
        "has_pdf": bool(doc.get("pdf_filename")),
        "published": doc.get("published", False),
        "highlights": doc.get("highlights", []) if full else None,
        "updated_at": doc.get("updated_at"),
    }


async def _is_valid_unlock_code(code: str) -> bool:
    """True se code è una booking confermata o un ai_access code attivo."""
    if not code:
        return False
    return bool(await guest_code_access(code))


# ============================================================
# Models
# ============================================================
class FaqIn(BaseModel):
    category: str
    question_it: str
    answer_it: Optional[str] = ""
    keywords: Optional[List[str]] = []
    priority: Optional[int] = 0
    published: Optional[bool] = False


class FaqTranslateIn(BaseModel):
    target_lang: str


class GuestQuestionIn(BaseModel):
    name: str
    contact: str
    contact_kind: Optional[str] = "email"
    message: str
    language: Optional[str] = "it"


class GuestQuestionAdminUpdate(BaseModel):
    status: Optional[str] = None
    answer: Optional[str] = None


class GuestQuestionPromoteIn(BaseModel):
    category: str
    question_it: str
    answer_it: str
    publish: Optional[bool] = True


class SuggestedItineraryIn(BaseModel):
    title: str
    subtitle: Optional[str] = ""
    days: int = 3
    theme: Optional[str] = ""
    hero_image: Optional[str] = ""
    preview_text: Optional[str] = ""
    highlights: Optional[List[str]] = []
    tags: Optional[List[str]] = []
    visibility: str = "code_only"
    published: Optional[bool] = False


# ============================================================
# PUBLIC: FAQ categories list
# ============================================================
@api.get("/faqs/categories")
async def list_faq_categories():
    return {"categories": FAQ_CATEGORIES}


# ============================================================
# PUBLIC: FAQ list with search and language filter
# ============================================================
@api.get("/faqs")
async def list_public_faqs(
    lang: str = "it",
    category: Optional[str] = None,
    q: Optional[str] = None,
):
    lang = lang if lang in SUPPORTED_LANGS else "it"
    flt: dict = {"published": True}
    if category:
        flt["category"] = category
    cur = db.carmelo_faqs.find(flt, {"_id": 0}).sort([("priority", -1), ("category", 1)])
    docs = await cur.to_list(500)
    if q:
        docs = content_search_faqs(docs, q, lang)
    return {"faqs": [_faq_for_public(d, lang) for d in docs], "count": len(docs)}


# ============================================================
# PUBLIC: guest question submit
# ============================================================
@api.post("/guest-questions")
async def submit_guest_question(body: GuestQuestionIn, request: Request):
    rate_check(request, "question", QUESTION_MAX_PER_HOUR, 3600)
    if not body.name.strip() or not body.message.strip() or not body.contact.strip():
        raise HTTPException(status_code=400, detail="Campi obbligatori mancanti")
    doc = {
        "id": str(uuid.uuid4()),
        "name": body.name.strip()[:120],
        "contact": body.contact.strip()[:200],
        "contact_kind": (body.contact_kind or "email").lower(),
        "message": body.message.strip()[:4000],
        "language": body.language or "it",
        "status": "open",
        "answer": None,
        "created_at": now_utc().isoformat(),
        "answered_at": None,
        "promoted_to_faq_id": None,
    }
    await db.carmelo_guest_questions.insert_one(doc)
    return {"ok": True, "id": doc["id"]}


# ============================================================
# PUBLIC: itineraries library
# ============================================================
# Matteo's brochures (UNESCO Palermo, archaeological sites, wine): fixed PDFs shown with his itineraries.
# From the admin he chooses for each one: public, only with the booking code, or hidden.
BROCHURE_DIR = ROOT_DIR / "assets" / "brochures"
BROCHURES = [
    {"slug": "palermo-arabo-normanna", "title": "Palermo arabo-normanna", "pages": 15,
     "filename": "Palermo arabo-normanna - Appartamento Matteo.pdf"},
    {"slug": "sicilia-antica", "title": "Sicilia antica", "pages": 13,
     "filename": "Sicilia antica - Appartamento Matteo.pdf"},
    {"slug": "vino-sicilia-occidentale", "title": "Il vino della Sicilia occidentale", "pages": 29,
     "filename": "Il vino della Sicilia occidentale - Appartamento Matteo.pdf"},
]
BROCHURE_VIS = ("public", "code_only", "hidden")


async def _brochure_visibility() -> dict:
    doc = await db.app_meta.find_one({"_id": "brochures"}) or {}
    saved = doc.get("visibility") or {}
    return {b["slug"]: saved.get(b["slug"], "public") for b in BROCHURES}


def _brochure(slug: str) -> dict:
    b = next((b for b in BROCHURES if b["slug"] == slug), None)
    if not b:
        raise HTTPException(404, "Brochure non trovata")
    return b


def _brochure_pdf(b: dict) -> FileResponse:
    return FileResponse(path=str(BROCHURE_DIR / f"{b['slug']}.pdf"), media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{b["filename"]}"',
                                 "Cache-Control": "private, max-age=600"})


@api.get("/brochures")
async def list_brochures():
    vis = await _brochure_visibility()
    return {"brochures": [{"slug": b["slug"], "title": b["title"], "pages": b["pages"], "visibility": vis[b["slug"]]}
                          for b in BROCHURES if vis[b["slug"]] != "hidden"]}


@api.get("/brochures/{slug}.pdf")
async def get_brochure(slug: str, code: Optional[str] = None):
    b = _brochure(slug)
    vis = (await _brochure_visibility())[slug]
    if vis == "hidden":
        raise HTTPException(404, "Brochure non trovata")
    if vis == "code_only" and not await _is_valid_unlock_code(code or ""):
        raise HTTPException(403, "Codice prenotazione richiesto")
    return _brochure_pdf(b)


@api.get("/admin/brochures")
async def admin_list_brochures(_: str = Depends(get_current_admin)):
    vis = await _brochure_visibility()
    return {"brochures": [{"slug": b["slug"], "title": b["title"], "pages": b["pages"], "visibility": vis[b["slug"]]}
                          for b in BROCHURES]}


class BrochureVisIn(BaseModel):
    visibility: str


@api.put("/admin/brochures/{slug}")
async def admin_set_brochure(slug: str, body: BrochureVisIn, _: str = Depends(get_current_admin)):
    _brochure(slug)
    if body.visibility not in BROCHURE_VIS:
        raise HTTPException(400, "Visibilità non valida")
    await db.app_meta.update_one({"_id": "brochures"}, {"$set": {f"visibility.{slug}": body.visibility}}, upsert=True)
    return {"ok": True, "slug": slug, "visibility": body.visibility}


@api.get("/admin/brochures/{slug}.pdf")
async def admin_get_brochure(slug: str, _: str = Depends(get_current_admin)):
    return _brochure_pdf(_brochure(slug))


@api.get("/itineraries")
async def list_public_itineraries(lang: str = "it"):
    cur = db.carmelo_itineraries.find(
        {"published": True}, {"_id": 0}
    ).sort([("days", 1), ("created_at", -1)])
    docs = await cur.to_list(200)
    return {"itineraries": [_itin_for_public(d) for d in docs]}


@api.get("/og-image.jpg", include_in_schema=False)
async def og_image():
    return await seo.og_image(db)


@api.get("/sitemap.xml")
async def sitemap_api(request: Request):
    """Same sitemap as /sitemap.xml (kept for links to the old address)."""
    return await seo.sitemap_xml(db, request)


@api.get("/itineraries/{slug}")
async def get_public_itinerary(slug: str, code: Optional[str] = None):
    doc = await db.carmelo_itineraries.find_one(
        {"slug": slug, "published": True}, {"_id": 0}
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Itinerario non trovato")
    out = _itin_for_public(doc, full=True)
    visibility = doc.get("visibility", "code_only")
    code_ok = await _is_valid_unlock_code(code or "")
    out["can_download"] = bool(doc.get("pdf_filename")) and (visibility == "public" or code_ok)
    out["requires_code"] = visibility == "code_only" and not code_ok
    out["is_preview_only"] = visibility == "preview" and not code_ok
    return out


@api.get("/itineraries/{slug}/pdf")
async def download_itinerary_pdf(slug: str, code: Optional[str] = None):
    doc = await db.carmelo_itineraries.find_one(
        {"slug": slug, "published": True}, {"_id": 0}
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Itinerario non trovato")
    if not doc.get("pdf_filename"):
        raise HTTPException(status_code=404, detail="PDF non disponibile")
    visibility = doc.get("visibility", "code_only")
    if visibility != "public":
        if not await _is_valid_unlock_code(code or ""):
            raise HTTPException(status_code=403, detail="Codice prenotazione richiesto")
    return await _itinerary_pdf_response(doc)


# ============================================================
# ADMIN: FAQ CRUD
# ============================================================
async def remove_salinelle_once() -> None:
    """December 2026, asked by the host: the Salinelle (Lascari) place is removed for good. It pointed to a
    beach the guide does not have, so its page said "beach not found"."""
    if await db.app_meta.find_one({"_id": "salinelle_removed"}):
        return
    flt = {"$or": [{"beach_id": "salinelle"}, {"name": {"$regex": "^salinelle", "$options": "i"}, "category": "beach"}]}
    ids = [d["id"] async for d in db.pois.find(flt, {"_id": 0, "id": 1})]
    if ids:
        await db.pois.delete_many({"id": {"$in": ids}})
        await db.guest_place_counts.delete_many({"poi": {"$in": ids}})
    await db.app_meta.update_one({"_id": "salinelle_removed"}, {"$set": {"ids": ids, "at": now_utc().isoformat()}}, upsert=True)
    logger.info("Salinelle removed: %s", ids)


# ---- FAQ translations: shown in the language the guest chose on the site ----
FAQ_LANGS = ("en", "es", "fr", "de")
# Ready translations of the FAQs as published in December 2026, keyed by the exact Italian text.
try:
    _FAQ_READY = {(o["it"][0], o["it"][1]): o for o in json.loads((ROOT_DIR / "assets" / "faq_i18n.json").read_text("utf-8"))}
except Exception:  # the site works without them: the FAQ is then shown in Italian
    _FAQ_READY = {}


async def _translate_faq_all(question: str, answer: str) -> dict:
    """One Claude call: the Italian FAQ in en/es/fr/de -> {lang: {question, answer}}."""
    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"faq-i18n-{uuid.uuid4()}",
        system_message=(
            "You translate a FAQ of a holiday apartment's website in Trappeto, Sicily, from Italian. "
            "Reply ONLY with a JSON object: {\"en\": {\"question\": \"...\", \"answer\": \"...\"}, \"es\": {...}, \"fr\": {...}, \"de\": {...}}. "
            "Keep meaning and friendly tone; keep names of places, prices, times and phone numbers; do not add or remove information."
        ),
    )
    raw = (await chat.send_message(UserMessage(text=json.dumps({"question": question, "answer": answer}, ensure_ascii=False))) or "").strip()
    out = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    return {lg: {"question": str(v.get("question", "")).strip(), "answer": str(v.get("answer", "")).strip()}
            for lg, v in out.items() if lg in FAQ_LANGS and isinstance(v, dict) and v.get("question") and v.get("answer")}


async def _ensure_faq_translations(doc: dict, use_ai: bool = True) -> Optional[str]:
    """Fill the missing languages of a published FAQ (ready texts first, then Claude). Returns an error text or None."""
    q, a = (doc.get("question_it") or "").strip(), (doc.get("answer_it") or "").strip()
    if not doc.get("published") or not q or not a:
        return None
    tr = dict(doc.get("translations") or {})
    missing = [lg for lg in FAQ_LANGS if not (tr.get(lg) or {}).get("answer")]
    if not missing:
        return None
    now = now_utc().isoformat()
    ready = _FAQ_READY.get((q, a))
    if ready:
        for lg in missing:
            tr[lg] = {"question": ready[lg][0], "answer": ready[lg][1], "translated_at": now}
    missing = [lg for lg in FAQ_LANGS if not (tr.get(lg) or {}).get("answer")]
    error = None
    if missing and use_ai:
        from llm_client import ai_configured
        if not ai_configured():
            error = "Traduzione automatica non disponibile (manca la chiave di Claude su Render): nelle altre lingue la FAQ si vede in italiano"
        else:
            try:
                new = await _translate_faq_all(q, a)
                for lg in missing:
                    if lg in new:
                        tr[lg] = {**new[lg], "translated_at": now}
            except Exception as e:  # the Italian FAQ is saved anyway
                logger.warning("FAQ translation failed: %s", e)
                error = "Traduzione automatica non riuscita: riprova a salvare più tardi"
    if tr != (doc.get("translations") or {}):
        await db.carmelo_faqs.update_one({"id": doc["id"]}, {"$set": {"translations": tr}})
        doc["translations"] = tr
    return error


async def translate_published_faqs() -> None:
    """At startup: give every published FAQ its translations (ready texts, then Claude if the key is set)."""
    try:
        docs = await db.carmelo_faqs.find({"published": True}, {"_id": 0}).to_list(500)
        for d in docs:
            await _ensure_faq_translations(d)
    except Exception as e:
        logger.warning("FAQ translations at startup: %s", e)


@api.get("/admin/faqs")
async def admin_list_faqs(_: str = Depends(get_current_admin)):
    cur = db.carmelo_faqs.find({}, {"_id": 0}).sort(
        [("category", 1), ("priority", -1)]
    )
    docs = await cur.to_list(1000)
    return {"faqs": docs, "categories": FAQ_CATEGORIES}


@api.post("/admin/faqs")
async def admin_create_faq(body: FaqIn, _: str = Depends(get_current_admin)):
    doc = {
        "id": str(uuid.uuid4()),
        "category": body.category,
        "question_it": body.question_it.strip(),
        "answer_it": (body.answer_it or "").strip(),
        "keywords": [k.strip().lower() for k in (body.keywords or []) if k.strip()],
        "priority": int(body.priority or 0),
        "published": bool(body.published),
        "translations": {},
        "asked_count": 0,
        "created_at": now_utc().isoformat(),
        "updated_at": now_utc().isoformat(),
    }
    await db.carmelo_faqs.insert_one(doc)
    doc.pop("_id", None)
    doc["translation_error"] = await _ensure_faq_translations(doc)
    return doc


@api.put("/admin/faqs/{faq_id}")
async def admin_update_faq(faq_id: str, body: FaqIn,
                            _: str = Depends(get_current_admin)):
    existing = await db.carmelo_faqs.find_one({"id": faq_id})
    if not existing:
        raise HTTPException(404, "FAQ non trovata")

    update = {
        "category": body.category,
        "question_it": body.question_it.strip(),
        "answer_it": (body.answer_it or "").strip(),
        "keywords": [k.strip().lower() for k in (body.keywords or []) if k.strip()],
        "priority": int(body.priority or 0),
        "published": bool(body.published),
        "updated_at": now_utc().isoformat(),
    }
    if (existing.get("question_it") != update["question_it"]
            or existing.get("answer_it") != update["answer_it"]):
        update["translations"] = {}
    await db.carmelo_faqs.update_one({"id": faq_id}, {"$set": update})
    doc = await db.carmelo_faqs.find_one({"id": faq_id}, {"_id": 0})
    doc["translation_error"] = await _ensure_faq_translations(doc)
    return doc


@api.delete("/admin/faqs/{faq_id}")
async def admin_delete_faq(faq_id: str, _: str = Depends(get_current_admin)):
    res = await db.carmelo_faqs.delete_one({"id": faq_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "FAQ non trovata")
    return {"ok": True}


@api.post("/admin/faqs/seed")
async def admin_seed_faqs(_: str = Depends(get_current_admin)):
    """Crea le FAQ stub iniziali (solo quelle non già presenti)."""
    created = 0
    skipped = 0
    for stub in FAQ_SEED_STUBS:
        existing = await db.carmelo_faqs.find_one({"question_it": stub["question_it"]})
        if existing:
            skipped += 1
            continue
        doc = {
            "id": str(uuid.uuid4()),
            "category": stub["category"],
            "question_it": stub["question_it"],
            "answer_it": "",
            "keywords": [],
            "priority": stub.get("priority", 0),
            "published": False,
            "translations": {},
            "asked_count": 0,
            "created_at": now_utc().isoformat(),
            "updated_at": now_utc().isoformat(),
        }
        await db.carmelo_faqs.insert_one(doc)
        created += 1
    return {"ok": True, "created": created, "skipped": skipped}


@api.post("/admin/faqs/{faq_id}/translate")
async def admin_translate_faq(faq_id: str, body: FaqTranslateIn,
                                _: str = Depends(get_current_admin)):
    """Traduce la FAQ in target_lang usando LLM e memorizza in translations."""
    if body.target_lang not in SUPPORTED_LANGS or body.target_lang == "it":
        raise HTTPException(400, f"Lingua non supportata: {body.target_lang}")
    doc = await db.carmelo_faqs.find_one({"id": faq_id})
    if not doc:
        raise HTTPException(404, "FAQ non trovata")
    if not doc.get("answer_it", "").strip():
        raise HTTPException(400, "Rispondi alla FAQ in italiano prima di tradurla")
    try:
        result = await content_translate_faq(
            LLM_API_KEY,
            doc["question_it"],
            doc["answer_it"],
            body.target_lang,
        )
    except Exception as e:
        logger.exception("Translate error: %s", e)
        raise HTTPException(500, f"Errore traduzione: {e}")
    translations = doc.get("translations") or {}
    translations[body.target_lang] = {
        "question": result["question"],
        "answer": result["answer"],
        "translated_at": now_utc().isoformat(),
    }
    await db.carmelo_faqs.update_one(
        {"id": faq_id},
        {"$set": {"translations": translations, "updated_at": now_utc().isoformat()}},
    )
    return {"ok": True, "translation": translations[body.target_lang]}


# ============================================================
# ADMIN: Guest Questions Inbox
# ============================================================
@api.get("/admin/guest-questions")
async def admin_list_guest_questions(_: str = Depends(get_current_admin)):
    cur = db.carmelo_guest_questions.find({}, {"_id": 0}).sort("created_at", -1)
    docs = await cur.to_list(500)
    counts = {
        "open": sum(1 for d in docs if d.get("status") == "open"),
        "answered": sum(1 for d in docs if d.get("status") == "answered"),
        "closed": sum(1 for d in docs if d.get("status") == "closed"),
    }
    return {"questions": docs, "counts": counts}


@api.patch("/admin/guest-questions/{qid}")
async def admin_update_guest_question(qid: str, body: GuestQuestionAdminUpdate,
                                       _: str = Depends(get_current_admin)):
    update: dict = {}
    if body.status:
        if body.status not in ("open", "answered", "closed"):
            raise HTTPException(400, "Status non valido")
        update["status"] = body.status
        if body.status == "answered":
            update["answered_at"] = now_utc().isoformat()
    if body.answer is not None:
        update["answer"] = body.answer
    if not update:
        raise HTTPException(400, "Niente da aggiornare")
    res = await db.carmelo_guest_questions.update_one({"id": qid}, {"$set": update})
    if res.matched_count == 0:
        raise HTTPException(404, "Domanda non trovata")
    return {"ok": True}


@api.delete("/admin/guest-questions/{qid}")
async def admin_delete_guest_question(qid: str, _: str = Depends(get_current_admin)):
    res = await db.carmelo_guest_questions.delete_one({"id": qid})
    if res.deleted_count == 0:
        raise HTTPException(404, "Domanda non trovata")
    return {"ok": True}


@api.post("/admin/guest-questions/{qid}/promote-to-faq")
async def admin_promote_to_faq(qid: str, body: GuestQuestionPromoteIn,
                                _: str = Depends(get_current_admin)):
    q = await db.carmelo_guest_questions.find_one({"id": qid})
    if not q:
        raise HTTPException(404, "Domanda non trovata")
    doc = {
        "id": str(uuid.uuid4()),
        "category": body.category,
        "question_it": body.question_it.strip(),
        "answer_it": body.answer_it.strip(),
        "keywords": [],
        "priority": 50,
        "published": bool(body.publish),
        "translations": {},
        "asked_count": 1,
        "created_at": now_utc().isoformat(),
        "updated_at": now_utc().isoformat(),
    }
    await db.carmelo_faqs.insert_one(doc)
    await db.carmelo_guest_questions.update_one(
        {"id": qid},
        {"$set": {"status": "closed", "promoted_to_faq_id": doc["id"],
                  "answered_at": now_utc().isoformat()}},
    )
    return {"ok": True, "faq_id": doc["id"]}


# ============================================================
# ADMIN: Itineraries CRUD + PDF upload
# ============================================================
@api.get("/admin/itineraries")
async def admin_list_itineraries(_: str = Depends(get_current_admin)):
    cur = db.carmelo_itineraries.find({}, {"_id": 0}).sort("created_at", -1)
    docs = await cur.to_list(200)
    return {"itineraries": docs}


async def _unique_slug(base: str, exclude_id: Optional[str] = None) -> str:
    slug = content_slugify(base)
    i = 1
    candidate = slug
    while True:
        flt = {"slug": candidate}
        if exclude_id:
            flt["id"] = {"$ne": exclude_id}
        if not await db.carmelo_itineraries.find_one(flt):
            return candidate
        i += 1
        candidate = f"{slug}-{i}"
        if i > 200:
            return f"{slug}-{uuid.uuid4().hex[:6]}"


@api.post("/admin/itineraries")
async def admin_create_itinerary(body: SuggestedItineraryIn,
                                  _: str = Depends(get_current_admin)):
    if body.visibility not in ("public", "preview", "code_only"):
        raise HTTPException(400, "Visibility non valida")
    days = max(1, min(30, int(body.days or 1)))
    slug = await _unique_slug(body.title)
    doc = {
        "id": str(uuid.uuid4()),
        "slug": slug,
        "title": body.title.strip(),
        "subtitle": (body.subtitle or "").strip(),
        "days": days,
        "theme": (body.theme or "").strip(),
        "hero_image": (body.hero_image or "").strip(),
        "preview_text": (body.preview_text or "").strip(),
        "highlights": [h.strip() for h in (body.highlights or []) if h.strip()],
        "tags": [t.strip().lower() for t in (body.tags or []) if t.strip()],
        "visibility": body.visibility,
        "published": bool(body.published),
        "pdf_filename": None,
        "pdf_size": 0,
        "pdf_uploaded_at": None,
        "created_at": now_utc().isoformat(),
        "updated_at": now_utc().isoformat(),
    }
    await db.carmelo_itineraries.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api.put("/admin/itineraries/{itin_id}")
async def admin_update_itinerary(itin_id: str, body: SuggestedItineraryIn,
                                  _: str = Depends(get_current_admin)):
    existing = await db.carmelo_itineraries.find_one({"id": itin_id})
    if not existing:
        raise HTTPException(404, "Itinerario non trovato")
    if body.visibility not in ("public", "preview", "code_only"):
        raise HTTPException(400, "Visibility non valida")
    days = max(1, min(30, int(body.days or 1)))
    new_slug = existing.get("slug")
    if (existing.get("title") or "") != body.title.strip():
        new_slug = await _unique_slug(body.title, exclude_id=itin_id)
    update = {
        "slug": new_slug,
        "title": body.title.strip(),
        "subtitle": (body.subtitle or "").strip(),
        "days": days,
        "theme": (body.theme or "").strip(),
        "hero_image": (body.hero_image or "").strip(),
        "preview_text": (body.preview_text or "").strip(),
        "highlights": [h.strip() for h in (body.highlights or []) if h.strip()],
        "tags": [t.strip().lower() for t in (body.tags or []) if t.strip()],
        "visibility": body.visibility,
        "published": bool(body.published),
        "updated_at": now_utc().isoformat(),
    }
    await db.carmelo_itineraries.update_one({"id": itin_id}, {"$set": update})
    return await db.carmelo_itineraries.find_one({"id": itin_id}, {"_id": 0})


@api.delete("/admin/itineraries/{itin_id}")
async def admin_delete_itinerary(itin_id: str, _: str = Depends(get_current_admin)):
    doc = await db.carmelo_itineraries.find_one({"id": itin_id})
    if not doc:
        raise HTTPException(404, "Itinerario non trovato")
    if doc.get("pdf_filename"):
        p = UPLOAD_DIR_ITINERARIES / doc["pdf_filename"]
        if p.exists():
            try:
                p.unlink()
            except Exception:
                pass
    await db.carmelo_itineraries.delete_one({"id": itin_id})
    return {"ok": True}


async def _itinerary_pdf_response(doc: dict) -> Response:
    name = f"{content_slugify(doc.get('title', 'itinerario'))}.pdf"
    if doc.get("pdf_storage_path"):
        data, _ct = await asyncio.to_thread(object_storage.get_object, doc["pdf_storage_path"])
        return Response(content=data, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    p = UPLOAD_DIR_ITINERARIES / (doc.get("pdf_filename") or "")
    if not doc.get("pdf_filename") or not p.exists():
        raise HTTPException(404, "File PDF mancante")
    return FileResponse(path=str(p), media_type="application/pdf", filename=name)


@api.post("/admin/itineraries/{itin_id}/upload-pdf")
async def admin_upload_itinerary_pdf(itin_id: str,
                                      file: UploadFile = File(...),
                                      _: str = Depends(get_current_admin)):
    doc = await db.carmelo_itineraries.find_one({"id": itin_id})
    if not doc:
        raise HTTPException(404, "Itinerario non trovato")
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Carica un file PDF")
    content = await file.read()
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(400, "File troppo grande (max 25 MB)")
    if not content.startswith(b"%PDF"):
        raise HTTPException(400, "File non riconosciuto come PDF valido")

    path = f"{object_storage.APP_NAME}/itineraries/{itin_id}-{uuid.uuid4().hex[:8]}.pdf"
    try:
        res = await asyncio.to_thread(object_storage.put_object, path, content, "application/pdf")
    except Exception as e:
        logger.exception("PDF upload failed: %s", e)
        raise HTTPException(502, "Caricamento non riuscito, riprova")
    new_filename = f"{itin_id}.pdf"
    await db.carmelo_itineraries.update_one(
        {"id": itin_id},
        {"$set": {
            "pdf_filename": new_filename,
            "pdf_storage_path": res["path"],
            "pdf_size": len(content),
            "pdf_uploaded_at": now_utc().isoformat(),
            "updated_at": now_utc().isoformat(),
        }},
    )
    return {"ok": True, "filename": new_filename, "size": len(content)}


@api.delete("/admin/itineraries/{itin_id}/pdf")
async def admin_delete_itinerary_pdf(itin_id: str,
                                      _: str = Depends(get_current_admin)):
    doc = await db.carmelo_itineraries.find_one({"id": itin_id})
    if not doc:
        raise HTTPException(404, "Itinerario non trovato")
    await db.carmelo_itineraries.update_one(
        {"id": itin_id},
        {"$set": {"pdf_filename": None, "pdf_storage_path": None, "pdf_size": 0, "pdf_uploaded_at": None,
                  "updated_at": now_utc().isoformat()}},
    )
    return {"ok": True}


@api.get("/admin/itineraries/{itin_id}/pdf")
async def admin_get_itinerary_pdf(itin_id: str, _: str = Depends(get_current_admin)):
    doc = await db.carmelo_itineraries.find_one({"id": itin_id})
    if not doc:
        raise HTTPException(404, "Itinerario non trovato")
    if not doc.get("pdf_filename"):
        raise HTTPException(404, "PDF non disponibile")
    return await _itinerary_pdf_response(doc)


# ============================================================
# Default POIs (Provincia Palermo & Trapani)
# ============================================================
DEFAULT_POIS = [
    # ===== ARTE & CULTURA (Provincia Palermo) =====
    {"name": "Cattedrale di Palermo", "category": "art", "lat": 38.1145, "lng": 13.3556, "description": "Capolavoro arabo-normanno, patrimonio UNESCO.", "town": "Palermo", "province": "PA"},
    {"name": "Palazzo dei Normanni e Cappella Palatina", "category": "art", "lat": 38.1110, "lng": 13.3520, "description": "Cappella con mosaici bizantini straordinari.", "town": "Palermo", "province": "PA"},
    {"name": "Teatro Massimo", "category": "art", "lat": 38.1206, "lng": 13.3567, "description": "Il più grande teatro lirico d'Italia.", "town": "Palermo", "province": "PA"},
    {"name": "Teatro Politeama Garibaldi", "category": "art", "lat": 38.1245, "lng": 13.3567, "description": "Teatro ottocentesco affacciato su Piazza Ruggero Settimo, sede dell'Orchestra Sinfonica Siciliana.", "town": "Palermo", "province": "PA"},
    {"name": "Quattro Canti", "category": "art", "lat": 38.1159, "lng": 13.3614, "description": "Cuore barocco di Palermo.", "town": "Palermo", "province": "PA"},
    {"name": "Piazza Pretoria e Fontana Pretoria", "category": "art", "lat": 38.1151, "lng": 13.3622, "description": "La fontana cinquecentesca detta della vergogna.", "town": "Palermo", "province": "PA"},
    # December 2026: monuments listed by the City of Palermo that were missing
    {"name": "Chiesa di San Cataldo", "category": "art", "lat": 38.1151, "lng": 13.3621, "description": "Piccola chiesa normanna del XII secolo con tre cupolette rosse, accanto alla Martorana", "town": "Palermo", "province": "PA"},
    {"name": "Ponte dell'Ammiraglio", "category": "art", "lat": 38.1049, "lng": 13.3745, "description": "Ponte in pietra costruito intorno al 1131 dall'ammiraglio Giorgio d'Antiochia sul fiume Or", "town": "Palermo", "province": "PA"},
    {"name": "Museo delle Marionette Antonio Pasqualino", "category": "art", "lat": 38.1188, "lng": 13.3715, "description": "Il museo dell'Opera dei Pupi, patrimonio immateriale UNESCO", "town": "Palermo", "province": "PA"},
    {"name": "Chiesa del Gesù (Casa Professa)", "category": "art", "lat": 38.1124, "lng": 13.36, "description": "La chiesa barocca più ricca di Palermo", "town": "Palermo", "province": "PA"},
    {"name": "Piazza San Domenico", "category": "art", "lat": 38.1203, "lng": 13.3628, "description": "Piazza barocca con la Colonna dell'Immacolata e la Chiesa di San Domenico, pantheon dei siciliani illustri", "town": "Palermo", "province": "PA"},
    {"name": "Monastero di Santa Caterina e terrazze", "category": "art", "lat": 38.1155, "lng": 13.3618, "description": "Chiesa barocca e monastero di clausura affacciati su Piazza Pretoria", "town": "Palermo", "province": "PA"},
    {"name": "Galleria d'Arte Moderna (GAM)", "category": "art", "lat": 38.1173, "lng": 13.3651, "description": "Museo dell'arte siciliana e italiana tra Ottocento e Novecento, in un ex convento con un b", "town": "Palermo", "province": "PA"},
    {"name": "Museo Pepoli (Trapani)", "category": "art", "lat": 38.0186, "lng": 12.5397, "description": "Il museo di Trapani, in un ex convento accanto al Santuario dell'Annunziata", "town": "Trapani", "province": "TP"},
    {"name": "Mercato di Ballarò", "category": "art", "lat": 38.1117, "lng": 13.3589, "description": "Storico mercato popolare di Palermo, profumi e voci.", "town": "Palermo", "province": "PA"},
    {"name": "Mercato della Vucciria", "category": "art", "lat": 38.1198, "lng": 13.3653, "description": "Mercato leggendario reso famoso da Guttuso.", "town": "Palermo", "province": "PA"},
    {"name": "Catacombe dei Cappuccini", "category": "art", "lat": 38.1108, "lng": 13.3406, "description": "Affascinante e inquietante cripta con migliaia di mummie.", "town": "Palermo", "province": "PA"},
    {"name": "Duomo di Monreale", "category": "art", "lat": 38.0820, "lng": 13.2925, "description": "Mosaici dorati arabo-normanni, patrimonio UNESCO.", "town": "Monreale", "province": "PA"},
    {"name": "Duomo di Cefalù", "category": "art", "lat": 38.0386, "lng": 14.0227, "description": "Cattedrale arabo-normanna affacciata sul mare.", "town": "Cefalù", "province": "PA"},
    {"name": "Centro storico di Cefalù", "category": "art", "lat": 38.0365, "lng": 14.0240, "description": "Vicoli medievali tra mare e Rocca.", "town": "Cefalù", "province": "PA"},
    {"name": "Villa Palagonia", "category": "art", "lat": 38.0789, "lng": 13.5092, "description": "Villa barocca dei mostri a Bagheria.", "town": "Bagheria", "province": "PA"},
    {"name": "Castello di Carini", "category": "art", "lat": 38.1352, "lng": 13.1797, "description": "Maniero medievale con la leggenda della Baronessa.", "town": "Carini", "province": "PA"},
    {"name": "Castello a Mare", "category": "art", "lat": 38.1361, "lng": 13.3702, "description": "Fortezza del porto di Palermo.", "town": "Palermo", "province": "PA"},

    # ===== ARTE & CULTURA (Provincia Trapani) =====
    {"name": "Tempio di Segesta", "category": "art", "lat": 37.9415, "lng": 12.8336, "description": "Tempio dorico del V sec. a.C. perfettamente conservato.", "town": "Calatafimi-Segesta", "province": "TP"},
    {"name": "Teatro greco di Segesta", "category": "art", "lat": 37.9445, "lng": 12.8395, "description": "Teatro antico con vista mozzafiato sulle colline.", "town": "Calatafimi-Segesta", "province": "TP"},
    {"name": "Parco archeologico di Selinunte", "category": "art", "lat": 37.5839, "lng": 12.8252, "description": "Il più grande parco archeologico d'Europa.", "town": "Castelvetrano", "province": "TP"},
    {"name": "Borgo medievale di Erice", "category": "art", "lat": 38.0382, "lng": 12.5887, "description": "Borgo storico in cima al monte, panorami infiniti.", "town": "Erice", "province": "TP"},
    {"name": "Castello di Venere (Erice)", "category": "art", "lat": 38.0364, "lng": 12.5919, "description": "Castello normanno sulla vetta del Monte San Giuliano.", "town": "Erice", "province": "TP"},
    {"name": "Saline e Mulini di Trapani", "category": "art", "lat": 37.9544, "lng": 12.5070, "description": "Saline storiche con mulini a vento, sito Ramsar.", "town": "Trapani / Paceco", "province": "TP"},
    {"name": "Centro storico di Trapani", "category": "art", "lat": 38.0176, "lng": 12.5365, "description": "Vicoli barocchi e Torre di Ligny sulla punta.", "town": "Trapani", "province": "TP"},
    {"name": "Cattedrale di Marsala", "category": "art", "lat": 37.7993, "lng": 12.4368, "description": "Cattedrale barocca dedicata a San Tommaso.", "town": "Marsala", "province": "TP"},
    {"name": "Cantine storiche di Marsala", "category": "art", "lat": 37.7959, "lng": 12.4378, "description": "Florio, Pellegrino, Donnafugata: tradizione vinicola.", "town": "Marsala", "province": "TP"},
    {"name": "Isola di Mozia (Mothia)", "category": "art", "lat": 37.8703, "lng": 12.4717, "description": "Antica città fenicia con il Giovinetto di Mozia.", "town": "Marsala", "province": "TP"},
    {"name": "Casbah di Mazara del Vallo", "category": "art", "lat": 37.6519, "lng": 12.5897, "description": "Quartiere arabo nel cuore del centro storico.", "town": "Mazara del Vallo", "province": "TP"},
    {"name": "Museo del Satiro Danzante", "category": "art", "lat": 37.6531, "lng": 12.5916, "description": "Il celebre bronzo greco recuperato dal mare.", "town": "Mazara del Vallo", "province": "TP"},
    {"name": "Castello arabo-normanno di Salemi", "category": "art", "lat": 37.8156, "lng": 12.8050, "description": "Borgo arroccato con castello del XII secolo.", "town": "Salemi", "province": "TP"},

    # ===== SPIAGGE (Provincia Palermo) =====
    {"name": "Mondello", "category": "art", "lat": 38.2049, "lng": 13.3252, "description": "Sabbia bianca a mezzaluna a 11 km da Palermo.", "town": "Mondello", "province": "PA"},
    {"name": "Spiaggia di Cefalù", "category": "beach", "lat": 38.0405, "lng": 14.0177, "description": "Sabbia dorata sotto la Rocca, ideale per famiglie.", "town": "Cefalù", "province": "PA"},
    {"name": "Spiaggia di Trappeto", "category": "beach", "lat": 38.0815, "lng": 13.0431, "description": "Sabbia fine e mare turchese, perfetta a due passi da casa.", "town": "Trappeto", "province": "PA"},
    {"name": "Spiaggia di Balestrate", "category": "beach", "lat": 38.0506, "lng": 13.0024, "description": "Lunga spiaggia di sabbia, ottimi stabilimenti.", "town": "Balestrate", "province": "PA"},
    {"name": "Spiaggia di Aspra", "category": "beach", "lat": 38.0935, "lng": 13.5283, "description": "Borgo marinaro autentico e calette caratteristiche.", "town": "Aspra", "province": "PA"},
    {"name": "Riserva di Capo Gallo e Cala Rossa", "category": "nature", "lat": 38.2200, "lng": 13.2870, "description": "Promontorio tra Mondello e Sferracavallo con sentieri sul mare e calette rocciose come Cala Rossa.", "town": "Palermo", "province": "PA"},
    {"name": "Pollina - Finale", "category": "beach", "lat": 38.0220, "lng": 14.1660, "description": "Lunghe spiagge di sabbia a est di Cefalù.", "town": "Pollina", "province": "PA"},

    # ===== SPIAGGE (Provincia Trapani) =====
    {"name": "San Vito Lo Capo", "category": "art", "lat": 38.1832, "lng": 12.7320, "description": "Iconica spiaggia bianca tra mare caraibico e Monte Monaco.", "town": "San Vito Lo Capo", "province": "TP"},
    {"name": "Macari - Baia Santa Margherita", "category": "beach", "lat": 38.1648, "lng": 12.7137, "description": "Caletta selvaggia con scogli e fondali cristallini.", "town": "San Vito Lo Capo", "province": "TP"},
    {"name": "Cala dell'Uzzo (Zingaro)", "category": "beach", "lat": 38.1085, "lng": 12.7902, "description": "Caletta della Riserva dello Zingaro, accesso a piedi.", "town": "San Vito Lo Capo", "province": "TP"},
    {"name": "Cala Bianca", "category": "beach", "lat": 38.0483, "lng": 12.8595, "description": "Piccola cala di ciottoli chiari sotto una scogliera di roccia rossastra, con acqua turchese.", "town": "Castellammare del Golfo", "province": "TP"},
    {"name": "Faraglioni di Scopello", "category": "nature", "lat": 38.0689, "lng": 12.8281, "description": "La cartolina della Sicilia: tonnara e faraglioni.", "town": "Scopello", "province": "TP"},
    {"name": "Spiaggia di Cornino", "category": "beach", "lat": 38.1187, "lng": 12.6649, "description": "Sabbia chiara ai piedi di Monte Cofano.", "town": "Custonaci", "province": "TP"},
    {"name": "Lido Marausa", "category": "beach", "lat": 37.8866, "lng": 12.4775, "description": "Sabbia bianca a sud di Trapani, fondale basso.", "town": "Misiliscemi", "province": "TP"},
    {"name": "Spiaggia di Tre Fontane", "category": "beach", "lat": 37.5660, "lng": 12.7224, "description": "Lunga spiaggia di sabbia dorata, ideale per surf.", "town": "Campobello di Mazara", "province": "TP"},
    {"name": "Spiaggia delle Saline (Marsala)", "category": "beach", "lat": 37.8780, "lng": 12.4540, "description": "Spiaggia con vista sulle saline e Mozia.", "town": "Marsala", "province": "TP"},

    # ===== NATURA & PANORAMI (Provincia Palermo) =====
    {"name": "Monte Pellegrino e Santuario di Santa Rosalia", "category": "nature", "lat": 38.1700, "lng": 13.3550, "description": "Panorama spettacolare sul golfo di Palermo.", "town": "Palermo", "province": "PA"},
    {"name": "Madonie - Piano Battaglia", "category": "nature", "lat": 37.8689, "lng": 14.0119, "description": "Parco delle Madonie, sentieri e d'inverno neve.", "town": "Petralia Sottana", "province": "PA"},
    {"name": "La Rocca di Cefalù", "category": "nature", "lat": 38.0444, "lng": 14.0294, "description": "Salita panoramica con rovine medievali in cima.", "town": "Cefalù", "province": "PA"},
    {"name": "Monte Catalfano", "category": "nature", "lat": 38.0686, "lng": 13.5519, "description": "Vista a 360° sul Golfo di Palermo, antica Solunto.", "town": "Bagheria", "province": "PA"},
    {"name": "Gole del Pollina", "category": "nature", "lat": 37.9967, "lng": 14.1581, "description": "Trekking tra canyon nei pressi dei Nebrodi.", "town": "Pollina", "province": "PA"},

    # ===== NATURA & PANORAMI (Provincia Trapani) =====
    {"name": "Riserva dello Zingaro", "category": "nature", "lat": 38.0856, "lng": 12.7916, "description": "Prima riserva naturale della Sicilia, sentiero costiero.", "town": "Scopello / San Vito Lo Capo", "province": "TP"},
    {"name": "Riserva di Monte Cofano", "category": "nature", "lat": 38.1322, "lng": 12.6739, "description": "Promontorio calcareo a picco sul mare turchese.", "town": "Custonaci", "province": "TP"},
    {"name": "Stagnone di Marsala", "category": "nature", "lat": 37.8800, "lng": 12.4650, "description": "Laguna salata con tramonti leggendari e kitesurf.", "town": "Marsala", "province": "TP"},
    {"name": "Belvedere di Erice", "category": "nature", "lat": 38.0395, "lng": 12.5905, "description": "Vista che spazia dalle Egadi fino a Cofano.", "town": "Erice", "province": "TP"},
    {"name": "Riserva Bosco di Scorace", "category": "nature", "lat": 37.9868, "lng": 12.7679, "description": "Sughereta secolare, ideale per passeggiate.", "town": "Buseto Palizzolo", "province": "TP"},
    {"name": "Isole Egadi - Favignana", "category": "nature", "lat": 37.9325, "lng": 12.3267, "description": "Calette turchesi raggiungibili in traghetto da Trapani.", "town": "Favignana", "province": "TP"},
    {"name": "Isole Egadi - Levanzo", "category": "nature", "lat": 38.0029, "lng": 12.3358, "description": "Piccola isola con la Grotta del Genovese.", "town": "Levanzo", "province": "TP"},

    # ===== NUOVI POI · ARTE (Palermo città + provincia) =====
    {"name": "Palazzo della Zisa", "category": "art", "lat": 38.1188, "lng": 13.3399, "description": "Palazzo d'estate arabo-normanno, gioiello UNESCO immerso nel Genoardo.", "town": "Palermo", "province": "PA"},
    {"name": "Chiesa della Martorana", "category": "art", "lat": 38.1155, "lng": 13.3625, "description": "Chiesa medievale con mosaici bizantini a fondo oro, UNESCO.", "town": "Palermo", "province": "PA"},
    {"name": "Museo Archeologico Salinas", "category": "art", "lat": 38.1215, "lng": 13.3603, "description": "Il più importante museo archeologico della Sicilia, tra fenici, greci e romani.", "town": "Palermo", "province": "PA"},
    {"name": "San Giovanni degli Eremiti", "category": "art", "lat": 38.1123, "lng": 13.3488, "description": "Cupole rosse arabo-normanne e chiostro con giardino profumato di agrumi.", "town": "Palermo", "province": "PA"},
    {"name": "Palazzo Abatellis (Galleria Regionale)", "category": "art", "lat": 38.1150, "lng": 13.3710, "description": "Pinacoteca con il Trionfo della Morte e l'Annunciata di Antonello.", "town": "Palermo", "province": "PA"},
    {"name": "Palazzo Chiaramonte-Steri", "category": "art", "lat": 38.1147, "lng": 13.3728, "description": "Sede dell'Inquisizione: soffitto ligneo trecentesco e graffiti dei prigionieri.", "town": "Palermo", "province": "PA"},
    {"name": "Mercato del Capo", "category": "art", "lat": 38.1179, "lng": 13.3536, "description": "Il più antico mercato di Palermo tra grida, panelle e sfincione.", "town": "Palermo", "province": "PA"},
    {"name": "Foro Italico Umberto I", "category": "art", "lat": 38.1141, "lng": 13.3762, "description": "Passeggiata sul mare con vista su Monte Pellegrino, cuore serale di Palermo.", "town": "Palermo", "province": "PA"},
    {"name": "Orto Botanico di Palermo", "category": "nature", "lat": 38.1116, "lng": 13.3729, "description": "Uno dei più antichi orti botanici d'Europa (1789), con piante tropicali secolari e un immenso ficus.", "town": "Palermo", "province": "PA"},
    {"name": "Molo Trapezoidale (Porto di Palermo)", "category": "art", "lat": 38.1288, "lng": 13.3714, "description": "Nuovo waterfront del porto di Palermo con passeggiata panoramica, ormeggio yacht e area eventi.", "town": "Palermo", "province": "PA"},
    {"name": "Murales Falcone e Borsellino (Palermo)", "category": "art", "lat": 38.1140, "lng": 13.3728, "description": "Grande murale dedicato ai giudici antimafia, uno dei simboli della Palermo che resiste (zona Kalsa/Magione).", "town": "Palermo", "province": "PA"},
    {"name": "Piazza Marina e Giardino Garibaldi", "category": "art", "lat": 38.1147, "lng": 13.3720, "description": "Piazza storica della Kalsa con l'enorme ficus magnolioides ottocentesco, accanto a Palazzo Steri.", "town": "Palermo", "province": "PA"},
    {"name": "Villa Malfitano Whitaker", "category": "art", "lat": 38.1252, "lng": 13.3405, "description": "Villa neoclassica della famiglia Whitaker con parco esotico, salone estivo e mobili originali di fine '800.", "town": "Palermo", "province": "PA"},
    {"name": "Palazzina Cinese e Museo Pitrè", "category": "art", "lat": 38.1721, "lng": 13.3435, "description": "Residenza reale in stile cinoiserie nel Parco della Favorita, adiacente al museo etnografico Pitrè.", "town": "Palermo", "province": "PA"},
    {"name": "Parco della Favorita", "category": "nature", "lat": 38.1730, "lng": 13.3450, "description": "Grande parco reale borbonico ai piedi di Monte Pellegrino: sentieri, agrumeti e ville storiche.", "town": "Palermo", "province": "PA"},
    {"name": "Museo del Mare (Arsenale)", "category": "art", "lat": 38.1278, "lng": 13.3695, "description": "Storia marinara di Palermo nell'Arsenale settecentesco, accanto al Molo Trapezoidale.", "town": "Palermo", "province": "PA"},
    {"name": "Scavi di Solunto", "category": "art", "lat": 38.0928, "lng": 13.5406, "description": "Antica città punica-romana con vista mozzafiato sul Golfo di Palermo.", "town": "Santa Flavia", "province": "PA"},
    {"name": "Centro storico di Castelbuono", "category": "art", "lat": 37.9358, "lng": 14.0879, "description": "Borgo delle Madonie con castello dei Ventimiglia e tradizione della manna.", "town": "Castelbuono", "province": "PA"},
    {"name": "Petralia Soprana (borgo)", "category": "art", "lat": 37.7960, "lng": 14.1050, "description": "Tra i borghi più belli d'Italia, arroccato a 1147 m nelle Madonie.", "town": "Petralia Soprana", "province": "PA"},
    {"name": "Gangi (borgo)", "category": "art", "lat": 37.7960, "lng": 14.2062, "description": "Borgo medievale abbarbicato sul Monte Marone, 'borgo dei borghi'.", "town": "Gangi", "province": "PA"},
    {"name": "Polizzi Generosa", "category": "art", "lat": 37.8127, "lng": 14.0195, "description": "Cittadina delle Madonie con chiese barocche e la nocciola gentile.", "town": "Polizzi Generosa", "province": "PA"},
    {"name": "Piana degli Albanesi", "category": "art", "lat": 37.9947, "lng": 13.2820, "description": "Comunità arbëreshë con rito bizantino, celebre la Pasqua in costume.", "town": "Piana degli Albanesi", "province": "PA"},
    {"name": "Real Casina di Caccia e Bosco della Ficuzza", "category": "nature", "lat": 37.8720, "lng": 13.4093, "description": "Palazzina di caccia borbonica circondata dal grande Bosco della Ficuzza, con sentieri e cascate.", "town": "Ficuzza", "province": "PA"},
    {"name": "Museo del Carretto Siciliano (Terrasini)", "category": "art", "lat": 38.1531, "lng": 13.0788, "description": "Palazzo D'Aumale con la più ricca collezione di carretti siciliani.", "town": "Terrasini", "province": "PA"},
    {"name": "Centro storico di Cinisi", "category": "art", "lat": 38.1585, "lng": 13.1051, "description": "Borgo di Peppino Impastato, chiesa madre e strade in pietra.", "town": "Cinisi", "province": "PA"},
    {"name": "Duomo di Termini Imerese", "category": "art", "lat": 37.9860, "lng": 13.6970, "description": "Cattedrale barocca affacciata sul mare, centro termale sin dall'antichità.", "town": "Termini Imerese", "province": "PA"},
    {"name": "Scavi di Himera", "category": "art", "lat": 37.9660, "lng": 13.8422, "description": "Colonia greca del 648 a.C. con Tempio della Vittoria.", "town": "Termini Imerese", "province": "PA"},
    {"name": "Santuario di Gibilmanna", "category": "art", "lat": 37.9830, "lng": 14.0293, "description": "Santuario francescano sul Pizzo Sant'Angelo, vista su Cefalù e Madonie.", "town": "Cefalù", "province": "PA"},

    # ===== NUOVI POI · ARTE (Trapani città + provincia) =====
    {"name": "Torre di Ligny", "category": "art", "lat": 38.0193, "lng": 12.4986, "description": "Fortezza spagnola sulla punta estrema di Trapani, tramonti sul mare.", "town": "Trapani", "province": "TP"},
    {"name": "Cattedrale di San Lorenzo (Trapani)", "category": "art", "lat": 38.0170, "lng": 12.5138, "description": "Cattedrale barocca nel cuore del centro storico trapanese.", "town": "Trapani", "province": "TP"},
    {"name": "Santuario dell'Annunziata (Trapani)", "category": "art", "lat": 38.0225, "lng": 12.5296, "description": "Custodisce la Madonna di Trapani e il Museo Pepoli.", "town": "Trapani", "province": "TP"},
    {"name": "Castello arabo-normanno di Castellammare", "category": "art", "lat": 38.0263, "lng": 12.8863, "description": "Fortezza sul porto turistico, tra torri arabe e bastioni.", "town": "Castellammare del Golfo", "province": "TP"},
    {"name": "Castello dei Conti di Modica (Alcamo)", "category": "art", "lat": 37.9773, "lng": 12.9660, "description": "Castello quattrocentesco nel centro storico di Alcamo.", "town": "Alcamo", "province": "TP"},
    {"name": "Cretto di Burri (Gibellina)", "category": "art", "lat": 37.7844, "lng": 12.9068, "description": "Immensa opera di land art di Alberto Burri sui ruderi della vecchia Gibellina.", "town": "Gibellina", "province": "TP"},
    {"name": "Ruderi di Poggioreale antica", "category": "art", "lat": 37.7325, "lng": 13.0393, "description": "Città fantasma abbandonata dopo il terremoto del Belice del 1968.", "town": "Poggioreale", "province": "TP"},
    {"name": "Cave di Cusa", "category": "art", "lat": 37.5807, "lng": 12.7180, "description": "Antiche cave di tufo dei Selinunti, colonne interrotte dal 409 a.C.", "town": "Campobello di Mazara", "province": "TP"},
    {"name": "Grotta Mangiapane (Custonaci)", "category": "art", "lat": 38.1140, "lng": 12.6772, "description": "Villaggio-presepe dentro una grotta preistorica, set di film celebri.", "town": "Custonaci", "province": "TP"},

    # ===== NUOVI POI · SPIAGGE (Palermo) =====
    {"name": "Spiaggia di Isola delle Femmine", "category": "beach", "lat": 38.2101, "lng": 13.2427, "description": "Sabbia dorata di fronte all'isolotto riserva naturale.", "town": "Isola delle Femmine", "province": "PA"},
    {"name": "Baia dell'Olivella", "category": "beach", "lat": 38.1010, "lng": 13.5237, "description": "Caletta selvaggia ai piedi di Solunto, mare cristallino.", "town": "Santa Flavia", "province": "PA"},
    {"name": "Spiaggia dell'Arenella", "category": "beach", "lat": 38.1739, "lng": 13.3808, "description": "Borgo di pescatori con arenile sabbioso, vista su Monte Pellegrino.", "town": "Palermo", "province": "PA"},
    {"name": "Spiaggia di Sferracavallo", "category": "beach", "lat": 38.2098, "lng": 13.2653, "description": "Borgata marinara a nord di Palermo, ricci di mare e pasta con le sarde.", "town": "Palermo", "province": "PA"},
    {"name": "Spiaggia di Terrasini (Praia)", "category": "beach", "lat": 38.1520, "lng": 13.0800, "description": "Cala Rossa e Praiola, scogli e piccole calette a pochi km da Trappeto.", "town": "Terrasini", "province": "PA"},

    # ===== NUOVI POI · SPIAGGE (Trapani) =====
    {"name": "Marettimo (Isole Egadi)", "category": "nature", "lat": 37.9636, "lng": 12.0728, "description": "L'isola più selvaggia delle Egadi, grotte marine e sentieri montani.", "town": "Marettimo", "province": "TP"},
    {"name": "Alcamo Marina", "category": "beach", "lat": 38.0430, "lng": 12.9412, "description": "Lunga spiaggia di sabbia sul Golfo di Castellammare.", "town": "Alcamo", "province": "TP"},
    {"name": "Spiaggia di Bonagia (Valderice)", "category": "beach", "lat": 38.0640, "lng": 12.5665, "description": "Borgo di pescatori con tonnara storica e mare turchese.", "town": "Valderice", "province": "TP"},
    {"name": "Spiaggia di Selinunte (Marinella)", "category": "beach", "lat": 37.5822, "lng": 12.8228, "description": "Ampia spiaggia accanto al parco archeologico, sabbia dorata.", "town": "Castelvetrano", "province": "TP"},

    # ===== NUOVI POI · NATURA & PANORAMI =====
    {"name": "Riserva marina di Ustica", "category": "nature", "lat": 38.7060, "lng": 13.1830, "description": "Prima riserva marina d'Italia, paradiso per snorkeling e diving.", "town": "Ustica", "province": "PA"},
    {"name": "Piano Zucchi (Madonie)", "category": "nature", "lat": 37.9014, "lng": 14.0088, "description": "Altopiano di boschi e pascoli, escursioni estive e sci d'inverno.", "town": "Isnello", "province": "PA"},
    {"name": "Riserva Foce del Belice", "category": "nature", "lat": 37.5820, "lng": 12.8698, "description": "Dune e stagni salmastri, area di sosta per uccelli migratori.", "town": "Castelvetrano / Menfi", "province": "TP"},
    {"name": "Grotta del Genovese (Levanzo)", "category": "nature", "lat": 38.0026, "lng": 12.3320, "description": "Grotta con graffiti preistorici raggiungibile in barca o a piedi.", "town": "Levanzo", "province": "TP"},
    {"name": "Museo del Sale (Nubia)", "category": "nature", "lat": 37.9691, "lng": 12.4970, "description": "Mulino a vento nelle saline di Trapani, laboratori e vendita di sale.", "town": "Paceco", "province": "TP"},
]


# ============================================================
# POIs (Map)
# ============================================================
TOURISM_LEVELS = ("high", "medium", "low")


async def is_admin_request(request: Request) -> bool:
    """True when the request carries a valid admin token. Never raises: guests and expired tokens get False."""
    try:
        await get_current_admin(request)
        return True
    except HTTPException:
        return False


async def poi_projection(request: Request) -> dict:
    """Guests never receive the admin-only fields (how touristy a place is)."""
    return {"_id": 0} if await is_admin_request(request) else {"_id": 0, "tourism": 0}


@api.get("/pois")
async def list_pois(request: Request):
    cur = db.pois.find({}, await poi_projection(request)).sort("category", 1)
    return await cur.to_list(500)


@api.get("/pois/lookup")
async def lookup_poi(request: Request, q: str = ""):
    """Fuzzy lookup di un POI dal nome (per auto-fill nell'editor itinerario).
    Ritorna il match migliore o null. Non richiede auth (letture pubbliche)."""
    query = (q or "").strip()
    if not query or len(query) < 2:
        return {"match": None}
    key = _norm(query)
    pois = await db.pois.find({}, await poi_projection(request)).to_list(1000)
    # 1) match esatto normalizzato
    for p in pois:
        if _norm(p.get("name") or "") == key:
            return {"match": p}
    # 2) sottostringa (bidirezionale) — pesa per lunghezza sovrapposta
    best = None
    best_score = 0
    for p in pois:
        pk = _norm(p.get("name") or "")
        if not pk:
            continue
        if key in pk or pk in key:
            score = min(len(pk), len(key)) / max(len(pk), len(key))
            if score > best_score:
                best_score = score
                best = p
    return {"match": best, "score": best_score}


@api.post("/pois")
async def create_poi(body: PoiIn, _: str = Depends(get_current_admin)):
    if body.category not in ("art", "beach", "nature"):
        raise HTTPException(status_code=400, detail="Categoria non valida")
    _check_beach_role(body.beach_role)
    _check_tourism(body.tourism)
    _check_best_time(body.best_time)
    doc = {
        "id": str(uuid.uuid4()),
        **body.model_dump(),
        "info_updated": now_utc().date().isoformat(),
        "created_at": now_utc().isoformat(),
    }
    doc["beach_id"] = await _ensure_beach_link(doc)
    await db.pois.insert_one(doc)
    doc.pop("_id", None)
    _routes.places_changed()
    return doc


@api.put("/pois/{poi_id}")
async def update_poi(poi_id: str, body: PoiIn, _: str = Depends(get_current_admin)):
    if body.category not in ("art", "beach", "nature"):
        raise HTTPException(status_code=400, detail="Categoria non valida")
    _check_beach_role(body.beach_role)
    _check_tourism(body.tourism)
    _check_best_time(body.best_time)
    data = body.model_dump()
    for k in ("i18n", "i18n_src", "image_credit", "beach_role", "beach_id", "tourism"):  # never cleared by a save without them
        if data.get(k) is None:
            data.pop(k, None)
    data["info_updated"] = now_utc().date().isoformat()  # shown to guests as "information updated on"
    current = await db.pois.find_one({"id": poi_id}, {"_id": 0})
    if not current:
        raise HTTPException(status_code=404, detail="POI non trovato")
    if "beach_role" in data or "beach_id" in data:
        data["beach_id"] = await _ensure_beach_link({**current, **data})
    await db.pois.update_one({"id": poi_id}, {"$set": data})
    if (current.get("lat"), current.get("lng")) != (data.get("lat"), data.get("lng")):
        _routes.places_changed()
    return {"ok": True, "beach_id": data.get("beach_id", current.get("beach_id"))}


BEACH_ROLES = ("attraction", "both", "beach")


def _check_beach_role(role: Optional[str]) -> None:
    if role is not None and role not in BEACH_ROLES:
        raise HTTPException(status_code=400, detail="Tipo non valido")


def _check_best_time(v: Optional[str]) -> None:
    if v not in (None, "", "morning", "afternoon", "evening"):
        raise HTTPException(status_code=400, detail="Momento migliore non valido")


def _check_tourism(level: Optional[str]) -> None:
    if level not in (None, "", *TOURISM_LEVELS):
        raise HTTPException(status_code=400, detail="Livello turistico non valido")


async def _ensure_beach_link(poi: dict) -> Optional[str]:
    """For an attraction that is also (or only) a beach, return the linked beach id. When none is chosen
    (empty or "new"), a beach card is created in the Beaches section from the attraction's data; the admin
    then completes winds, parking and services there."""
    role = poi.get("beach_role") or "attraction"
    beach_id = (poi.get("beach_id") or "").strip() or None
    if role == "attraction":
        return None if beach_id == "new" else beach_id
    if beach_id and beach_id != "new":
        return beach_id
    base = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", poi.get("name") or "spiaggia")
                  .encode("ascii", "ignore").decode().lower()).strip("-") or "spiaggia"
    taken = set(seo.BEACH_IDS) | {d["id"] async for d in db.beach_overrides.find({}, {"id": 1, "_id": 0})}
    new_id, n = base, 2
    while new_id in taken:
        new_id, n = f"{base}-{n}", n + 1
    now = now_utc().isoformat()
    await db.beach_overrides.insert_one({
        "id": new_id, "custom": True, "name": poi.get("name") or new_id, "location": poi.get("town") or "",
        "prov": poi.get("province") or "PA", "lat": float(poi.get("lat") or 0), "lng": float(poi.get("lng") or 0),
        "time": "", "dist": "", "kids": False, "lidi": False, "snorkel": False, "park": False, "parking_type": "free",
        "wind_good": [], "wind_bad": [], "image": poi.get("image_url") or None,
        "type": "", "access": "", "desc": poi.get("description") or "", "crowd": "", "food": "", "seabed": "",
        "parking_info": "", "tips": "", "created_at": now, "updated_at": now,
    })
    return new_id


@api.delete("/pois/{poi_id}")
async def delete_poi(poi_id: str, _: str = Depends(get_current_admin)):
    res = await db.pois.delete_one({"id": poi_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="POI non trovato")
    _routes.places_changed()
    return {"ok": True}


# ============================================================
# Itinerary builder — branded PDF export
# ============================================================
class ItineraryStopIn(BaseModel):
    poi_id: str
    day: Optional[int] = None    # 1.. ; None = not placed in a day yet
    slot: Optional[str] = None   # "m" | "p" | "s" (morning, afternoon, evening)
    move: Optional[str] = None   # how to get there from the previous stop, e.g. "In auto · circa 35 min · 30 km"
    url: Optional[str] = None    # Google Maps directions built by the app (A → B by car, or the whole walk)


class ItineraryPdfIn(BaseModel):
    poi_ids: List[str]
    traveler_name: Optional[str] = None
    code: Optional[str] = None
    plan: Optional[List[ItineraryStopIn]] = None  # same order as poi_ids, with day / time of day / transfer
    days: Optional[int] = None


CATEGORY_LABELS_IT = {
    "art": "Arte & Cultura",
    "beach": "Spiagge",
    "nature": "Natura & Panorami",
}


def _pdf_photo(data: bytes) -> bytes:
    """A photo made small enough for the PDF (900 px wide JPEG), so ten places stay a light file."""
    from PIL import Image as PILImage
    try:
        im = PILImage.open(BytesIO(data))
        im.thumbnail((900, 900))
        out = BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=80)
        return out.getvalue()
    except Exception:
        return data


async def _fetch_image_bytes(src: Optional[str]) -> Optional[bytes]:
    if not src:
        return None
    try:
        if src.startswith("data:"):
            _, b64 = src.split(",", 1)
            return base64.b64decode(b64)
        if src.startswith("/api/files/"):  # photos kept in the site's own storage
            data, _ = await asyncio.to_thread(object_storage.get_object, src[len("/api/files/"):].split("?")[0])
            return await asyncio.to_thread(_pdf_photo, data)
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            r = await client.get(src)
            if r.status_code == 200:
                return r.content
    except Exception as e:
        logging.warning("PDF image fetch failed: %s", e)
    return None


SLOT_LABELS_IT = {"m": "Mattina", "p": "Pomeriggio", "s": "Sera"}


# Contacts printed at the foot of every page of the guest's itinerary PDF
PDF_CONTACTS = {
    "phones": ["+39 388 161 1514", "+39 351 302 8126"],
    "email": "appartamentomatteotrappeto@gmail.com",
    "cin": "IT082074C2NA6HPQMB",
    "cir": "19082074C252260",
    "booking": "https://www.booking.com/hotel/it/appartamento-matteo-trappeto.html",
}


_PDF_FONTS = None


def _pdf_fonts():
    """Lora (serif, close to the logo) for titles and Lato for text, embedded in the PDF so it looks the
    same on every phone. Falls back to Helvetica if the files are missing."""
    global _PDF_FONTS
    if _PDF_FONTS:
        return _PDF_FONTS
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.lib.fonts import addMapping
        d = os.path.join(ROOT_DIR, "assets", "fonts")
        pdfmetrics.registerFont(TTFont("Lora-SemiBold", os.path.join(d, "Lora-SemiBold.ttf")))
        pdfmetrics.registerFont(TTFont("Lato", os.path.join(d, "Lato-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("Lato-Bold", os.path.join(d, "Lato-Bold.ttf")))
        addMapping("Lato", 0, 0, "Lato")
        addMapping("Lato", 1, 0, "Lato-Bold")
        addMapping("Lato", 0, 1, "Lato")
        addMapping("Lato", 1, 1, "Lato-Bold")
        _PDF_FONTS = ("Lora-SemiBold", "Lato", "Lato-Bold")
    except Exception as e:
        logger.warning("PDF fonts not loaded, using Helvetica: %s", e)
        _PDF_FONTS = ("Helvetica-Bold", "Helvetica", "Helvetica-Bold")
    return _PDF_FONTS


def _build_itinerary_pdf_sync(pois, images, traveler_name, plan=None, days=None, site_url=""):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Image as RLImage,
        Table, TableStyle, HRFlowable, KeepTogether,
    )
    from reportlab.lib.utils import ImageReader

    SERIF, SANS, SANS_B = _pdf_fonts()
    TERRA = colors.HexColor("#A6634A")
    INK = colors.HexColor("#2C2A28")
    GREY = colors.HexColor("#6B6661")
    SAND = colors.HexColor("#E6E2DB")
    CREAM = colors.HexColor("#EBDECB")   # the logo's background
    CARD = colors.HexColor("#FBF8F3")
    LINK = "#A6634A"

    from reportlab.platypus.flowables import Flowable

    class _Fit(Flowable):
        # one stop (heading + card), kept whole; uses the compact card only when the full one does not fit
        def __init__(self, head, full, compact, gap):
            super().__init__()
            self.spaceBefore = gap
            self.variants = [self._box(head, full), self._box(head, compact)]
            self.cur = self.variants[0]

        @staticmethod
        def _box(head, c):
            t = Table([[head + [c]]], colWidths=[None])
            t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                   ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
            return t

        def wrap(self, aw, ah):
            for v in self.variants:
                w, h = v.wrap(aw, ah)
                if h <= ah + 0.5:
                    self.cur = v
                    return w, h
            self.cur = self.variants[0]
            return self.cur.wrap(aw, ah)

        def split(self, aw, ah):
            return []

        def draw(self):
            self.cur.drawOn(self.canv, 0, 0)

    buf = BytesIO()
    class _Doc(SimpleDocTemplate):
        # the contacts band is drawn right under the last card of each page (see foot below)
        def afterPage(self):
            foot(self.canv, self, self.frame._y)

    doc = _Doc(
        buf, pagesize=A4,
        leftMargin=16 * mm, rightMargin=16 * mm,
        topMargin=16 * mm, bottomMargin=42 * mm,   # room for the contacts at the foot of every page
        title="Itinerario - Appartamento Matteo",
    )
    page_w = A4[0] - 32 * mm
    styles = getSampleStyleSheet()
    styles["Normal"].fontName = SANS
    h_title = ParagraphStyle("t", parent=styles["Title"], fontName=SERIF, textColor=INK, fontSize=28, leading=32, alignment=0, spaceBefore=2, spaceAfter=6)
    h_poi = ParagraphStyle("p", parent=styles["Heading2"], fontName=SERIF, textColor=INK, fontSize=15, leading=19, spaceBefore=0, spaceAfter=1)
    body = ParagraphStyle("b", parent=styles["Normal"], textColor=INK, fontSize=9.5, leading=13.5)
    small = ParagraphStyle("sm", parent=styles["Normal"], textColor=GREY, fontSize=9, leading=12)
    label = ParagraphStyle("lb", parent=styles["Normal"], textColor=colors.HexColor("#57524C"), fontName=SANS_B, fontSize=8, leading=12.5)
    val = ParagraphStyle("vl", parent=styles["Normal"], textColor=INK, fontSize=9.5, leading=12.5)
    h_day = ParagraphStyle("d", parent=styles["Normal"], textColor=colors.white, fontName=SERIF, fontSize=14, leading=17)
    h_slot = ParagraphStyle("sl", parent=styles["Normal"], textColor=TERRA, fontName=SANS_B, fontSize=13, leading=17, spaceBefore=4, spaceAfter=4)
    move_st = ParagraphStyle("mv", parent=styles["Normal"], textColor=INK, fontSize=10.5, leading=13)
    ov_item = ParagraphStyle("oi", parent=styles["Normal"], textColor=INK, fontSize=9.5, leading=13)

    # Header: the illustration from the logo next to the title, on the logo's cream background
    plan = plan or {}
    by_day = bool(plan) and any(x.get("day") for x in plan.values())
    story = [
        Paragraph("Appartamento Matteo", h_title),
        Spacer(1, 12),
    ]

    def card(content, bg=CARD, pad=10, border=SAND, part="all"):
        # part: "all", or "top"/"bottom" for the two halves of a place card that may fall on two pages
        corners = {"all": [7, 7, 7, 7], "top": [7, 7, 0, 0], "bottom": [0, 0, 7, 7]}[part]
        t = Table([[content]], colWidths=[page_w])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), bg),
            ("ROUNDEDCORNERS", corners),
            ("LEFTPADDING", (0, 0), (-1, -1), pad),
            ("RIGHTPADDING", (0, 0), (-1, -1), pad),
            ("TOPPADDING", (0, 0), (-1, -1), 0 if part == "bottom" else pad - 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2 if part == "top" else pad - 2),
        ]))
        return t

    def day_band(text):
        t = Table([[Paragraph(text, h_day)]], colWidths=[page_w])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), TERRA),
            ("ROUNDEDCORNERS", [6, 6, 6, 6]),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        return t

    # Each day opens with its own summary: what is in the morning, afternoon and evening
    day_stops: dict = {}
    for n, p in enumerate(pois, 1):
        x = plan.get(p["id"]) or {}
        if x.get("day") and x.get("slot"):
            day_stops.setdefault(x["day"], []).append((x["slot"], n, p.get("name", "")))
    slot_hd = ParagraphStyle("sh", parent=styles["Normal"], textColor=TERRA, fontName=SANS_B, fontSize=11, leading=14)

    def day_summary(d):
        cols = ["m", "p", "s"]
        names = []
        for k in cols:
            items = [f'<font color="#A6634A"><b>{n}.</b></font> {html.escape(nm)}' for sl, n, nm in day_stops.get(d, []) if sl == k]
            names.append(Paragraph("<br/>".join(items) if items else '<font color="#9A948C">–</font>', ov_item))
        t = Table([[Paragraph(SLOT_LABELS_IT.get(k, ""), slot_hd) for k in cols], names], colWidths=[page_w / 3] * 3)
        t.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BACKGROUND", (0, 0), (-1, -1), CARD),
            ("LINEBELOW", (0, 0), (-1, 0), 0.6, SAND),
            ("LINEAFTER", (0, 0), (1, -1), 0.6, SAND),
            ("ROUNDEDCORNERS", [7, 7, 7, 7]),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        return t

    last = None
    for i, p in enumerate(pois):
        head = []
        x = plan.get(p["id"]) or {}
        key = (x.get("day"), x.get("slot"))
        if by_day and key[0] != (last or (None,))[0]:
            band = day_band(f"Giorno {key[0]}" if key[0] else "Altre tappe")
            band.spaceBefore = 4
            head += [band, Spacer(1, 6)]
            if key[0] and day_stops.get(key[0]):
                head += [day_summary(key[0]), Spacer(1, 8)]
        if by_day and key != last and key[0] and key[1]:
            head.append(Paragraph(SLOT_LABELS_IT.get(key[1], "").upper(), h_slot))
        last = key
        if x.get("move"):
            # how to get there, in a soft terracotta pill sized to its text
            mv = x["move"]
            pre, _, rest = mv.partition(": ") if mv.startswith("Da casa: ") else ("", "", mv)
            how, _, tail = rest.partition(" · ")
            txt = (f"{html.escape(pre)}: " if pre else "") + f"<b>{html.escape(how)}</b>" + (f" · {html.escape(tail)}" if tail else "")
            from reportlab.pdfbase.pdfmetrics import stringWidth
            tw = stringWidth("→  " + mv, SANS_B, 10.5) + 8 * mm
            pill = Table([[Paragraph(f'<font name="Helvetica-Bold" color="#A6634A">→</font>&nbsp;&nbsp;{txt}', move_st)]], colWidths=[min(tw, page_w)], hAlign="LEFT")
            pill.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F3E3DA")),
                ("ROUNDEDCORNERS", [9, 9, 9, 9]),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]))
            head += [pill, Spacer(1, 5)]

        def build_card(compact):
            inside = []
            b_st = ParagraphStyle("bc", parent=body, leading=12.3) if compact else body
            v_st = ParagraphStyle("vc", parent=val, leading=11.3) if compact else val
            l_st = ParagraphStyle("lc", parent=label, leading=11.3) if compact else label
            sp = 0.5 if compact else 1
            cat = CATEGORY_LABELS_IT.get(p.get("category"), "")
            loc = p.get("town") or ""
            prov = p.get("province") or ""
            loc_str = f"{loc} ({prov})" if loc and prov else loc
            inside.append(Paragraph(f'<font color="#A6634A">{i + 1}.</font> {html.escape(p.get("name", ""))}', h_poi))
            meta = " · ".join([m for m in [cat, loc_str] if m])
            if meta:
                inside.append(Paragraph(meta, small))
            inside.append(Spacer(1, 4 * sp))
            if p.get("description"):
                inside.append(Paragraph(p["description"], b_st))
                inside.append(Spacer(1, 5 * sp))

            info_rows = []

            def add_row(lbl, value):
                if value:
                    info_rows.append([Paragraph(lbl.upper(), l_st), Paragraph(str(value), v_st)])

            add_row("Prezzo", p.get("price"))
            add_row("Orari", p.get("hours"))
            add_row("Durata", p.get("duration"))
            add_row("Sconti", p.get("discount"))
            gmaps = x.get("url") or \
                f'https://www.google.com/maps/dir/?api=1&destination={p.get("lat")},{p.get("lng")}'
            gmaps = html.escape(gmaps, quote=True)
            add_row("Indicazioni", f'<a href="{gmaps}"><font color="{LINK}"><b><u>Apri in Google Maps</u></b></font></a>')
            if p.get("ticket_url"):
                add_row("Biglietti", f'<a href="{html.escape(p["ticket_url"], quote=True)}"><font color="{LINK}"><b><u>Acquista biglietti</u></b></font></a>')

            info_table = None
            if info_rows:
                info_table = Table(info_rows, colWidths=[23 * mm, None])
                info_table.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 1.5 * sp),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5 * sp),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("LINEBELOW", (0, 0), (-1, -2), 0.4, SAND),
                ]))

            img_flowable = None
            img_w = 0
            img_bytes = images.get(p["id"])
            if img_bytes:
                try:
                    ir = ImageReader(BytesIO(img_bytes))
                    iw, ih = ir.getSize()
                    w = (36 if compact else 46) * mm
                    h = w * ih / iw
                    if h > (24 if compact else 33) * mm:
                        h = (24 if compact else 33) * mm
                        w = h * iw / ih
                    img_w = w
                    img_flowable = RLImage(BytesIO(img_bytes), width=w, height=h)
                except Exception:
                    img_flowable = None

            if img_flowable:
                inner = Table(
                    [[img_flowable, info_table or Paragraph("", body)]],
                    colWidths=[img_w + 5 * mm, None],
                )
                inner.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ]))
                inside.append(inner)
            elif info_table:
                inside.append(info_table)
            return card(inside, pad=7 if compact else 10)

        # the gap between cards goes in "space before", which is dropped at the top of a page
        # name and description stay with the heading; the photo and details may go on to the next page
        # when they do not fit, so pages are not left half empty
        # a card that misses the end of the page by a little gets a smaller photo instead of
        # moving whole to the next page; it is never split
        gap = 0
        if i:
            first = head[0] if head else None
            gap = 12 + (first.style.spaceBefore if isinstance(first, Paragraph) else getattr(first, "spaceBefore", 0) or 0)
            if isinstance(first, Paragraph):
                first.style = ParagraphStyle(f"gap{i}", parent=first.style, spaceBefore=0)
            elif first is not None:
                first.spaceBefore = 0
        story.append(_Fit(head, build_card(False), build_card(True), gap))

    story.append(Spacer(1, 12))
    story.append(card([
        Paragraph("<b>Prenota il tuo prossimo soggiorno direttamente da noi</b>", body),
    ], bg=CREAM, border=CREAM))

    # At the foot of every page, three boxes side by side: address (with CIN and CIR), contacts, and the
    # official site and Booking.com as clickable logos.
    c = PDF_CONTACTS
    logo_reader = None
    try:
        logo_reader = ImageReader(os.path.join(ROOT_DIR, "assets", "logo-orizzontale.png"))
    except Exception:
        logo_reader = None
    site = (site_url or "").rstrip("/") + "/"

    def icon_pin(canv, x, y):
        canv.setFillColor(TERRA)
        p_ = canv.beginPath()
        p_.moveTo(x + 1.4 * mm, y)
        p_.lineTo(x + 0.2 * mm, y + 1.8 * mm)
        p_.lineTo(x + 2.6 * mm, y + 1.8 * mm)
        p_.close()
        canv.drawPath(p_, stroke=0, fill=1)
        canv.circle(x + 1.4 * mm, y + 2.2 * mm, 1.25 * mm, stroke=0, fill=1)
        canv.setFillColor(CREAM)
        canv.circle(x + 1.4 * mm, y + 2.25 * mm, 0.5 * mm, stroke=0, fill=1)

    def icon_phone(canv, x, y):
        canv.setStrokeColor(TERRA)
        canv.setLineWidth(0.7)
        canv.roundRect(x + 0.5 * mm, y - 0.2 * mm, 1.9 * mm, 3.2 * mm, 0.4 * mm, stroke=1, fill=0)
        canv.line(x + 1.1 * mm, y + 0.3 * mm, x + 1.8 * mm, y + 0.3 * mm)

    def icon_mail(canv, x, y):
        canv.setStrokeColor(TERRA)
        canv.setLineWidth(0.7)
        canv.rect(x, y, 3 * mm, 2.2 * mm, stroke=1, fill=0)
        canv.line(x, y + 2.2 * mm, x + 1.5 * mm, y + 0.9 * mm)
        canv.line(x + 1.5 * mm, y + 0.9 * mm, x + 3 * mm, y + 2.2 * mm)

    def foot(canv, d, content_bottom):
        canv.saveState()
        x0, x1 = d.leftMargin, A4[0] - d.rightMargin
        h = 25 * mm
        y0 = max(14 * mm, content_bottom - 2 * mm - h)   # right under the last card, no white gap
        # The whole page is one card: a frame around the itinerary, with the contacts as its last band
        fx0, fx1, ftop = x0 - 6 * mm, x1 + 6 * mm, A4[1] - 8 * mm
        canv.setStrokeColor(TERRA)
        canv.setLineWidth(0.9)
        canv.roundRect(fx0, y0, fx1 - fx0, ftop - y0, 4 * mm, stroke=1, fill=0)
        canv.setFillColor(CARD)
        p_ = canv.beginPath()
        r = 4 * mm
        p_.moveTo(fx0, y0 + h)
        p_.lineTo(fx0, y0 + r)
        p_.arcTo(fx0, y0, fx0 + 2 * r, y0 + 2 * r, startAng=180, extent=90)
        p_.lineTo(fx1 - r, y0)
        p_.arcTo(fx1 - 2 * r, y0, fx1, y0 + 2 * r, startAng=270, extent=90)
        p_.lineTo(fx1, y0 + h)
        p_.close()
        canv.drawPath(p_, stroke=1, fill=1)
        canv.setStrokeColor(TERRA)
        canv.setLineWidth(0.9)
        canv.line(fx0, y0 + h, fx1, y0 + h)
        w = (x1 - x0) / 3
        boxes = [x0 + i * w for i in range(3)]
        canv.setStrokeColor(colors.HexColor("#D9C6AC"))
        canv.setLineWidth(0.6)
        for bx in boxes[1:]:
            canv.line(bx, y0 + 3 * mm, bx, y0 + h - 3 * mm)
        top = y0 + h - 5.5 * mm
        for bx, title in zip(boxes, ("Indirizzo", "Contatti", "Sito e prenotazioni")):
            canv.setFillColor(TERRA)
            canv.setFont(SANS_B, 10)
            canv.drawString(bx + 4 * mm, top, title)
        # address
        bx = boxes[0]
        icon_pin(canv, bx + 4 * mm, top - 6.2 * mm)
        canv.setFillColor(INK)
        canv.setFont(SANS, 8)
        canv.drawString(bx + 8.5 * mm, top - 4.6 * mm, "Via Gioacchino Rossini, 40")
        canv.drawString(bx + 8.5 * mm, top - 8.4 * mm, "90040 Trappeto (PA)")
        canv.setFillColor(GREY)
        canv.setFont(SANS, 7.5)
        canv.drawString(bx + 4 * mm, top - 13.6 * mm, f"CIR:  {c['cir']}")
        canv.drawString(bx + 4 * mm, top - 17.4 * mm, f"CIN:  {c['cin']}")
        # contacts
        bx = boxes[1]
        y = top - 5.2 * mm
        for ph in c["phones"]:
            icon_phone(canv, bx + 4 * mm, y - 0.4 * mm)
            canv.setFillColor(INK)
            canv.setFont(SANS, 8.5)
            canv.drawString(bx + 8.5 * mm, y, ph)
            y -= 4.8 * mm
        icon_mail(canv, bx + 4 * mm, y - 0.2 * mm)
        canv.setFillColor(INK)
        fs = 8
        while fs > 6 and canv.stringWidth(c["email"], SANS, fs) > w - 11 * mm:
            fs -= 0.25
        canv.setFont(SANS, fs)
        canv.drawString(bx + 8.5 * mm, y, c["email"])
        # logos: the apartment's (to the official site) and Booking.com's "B." (to the listing)
        bx = boxes[2]
        # the full logo (medallion + "Appartamento Matteo"), 900 x 346 px
        lw = 34 * mm
        lh = lw * 346 / 900
        ly = y0 + 4 * mm
        lx = bx + 6 * mm
        if logo_reader and site_url:
            canv.drawImage(logo_reader, lx, ly, lw, lh, mask="auto")
            canv.linkURL(site, (lx, ly, lx + lw, ly + lh), relative=0)
        sq = 10 * mm
        sx, sy = lx + lw + 4 * mm, ly + (lh - sq) / 2
        canv.setFillColor(colors.HexColor("#003580"))
        canv.roundRect(sx, sy, sq, sq, 2.2 * mm, stroke=0, fill=1)
        canv.setFillColor(colors.white)
        canv.setFont(SANS_B, 17)
        canv.drawString(sx + 2.1 * mm, sy + 2.5 * mm, "B")
        canv.setFillColor(colors.HexColor("#5BBAFF"))
        canv.circle(sx + 7.6 * mm, sy + 3.1 * mm, 0.85 * mm, stroke=0, fill=1)
        canv.linkURL(c["booking"], (sx, sy, sx + sq, sy + sq), relative=0)
        canv.setFillColor(GREY)
        canv.setFont(SANS, 7.5)
        canv.drawCentredString((x0 + x1) / 2, y0 - 4.5 * mm, f"Prezzi e orari indicativi: verifica sempre sui siti ufficiali  ·  Pagina {canv.getPageNumber()}")
        canv.restoreState()

    doc.build(story)
    return buf.getvalue()


@api.post("/itinerary/pdf")
async def itinerary_pdf(body: ItineraryPdfIn, request: Request):
    if not await _is_valid_unlock_code(body.code or ""):
        raise HTTPException(status_code=403, detail="Codice richiesto per scaricare l'itinerario")
    if not body.poi_ids:
        raise HTTPException(status_code=400, detail="Nessuna attrazione selezionata")
    docs = await db.pois.find({"id": {"$in": body.poi_ids}}, {"_id": 0}).to_list(200)
    order = {pid: i for i, pid in enumerate(body.poi_ids)}
    docs.sort(key=lambda p: order.get(p.get("id"), 999))
    images = {}
    for p in docs:
        b = await _fetch_image_bytes(p.get("image_url"))
        if b:
            images[p["id"]] = b
    plan = {x.poi_id: {"day": x.day, "slot": x.slot if x.slot in SLOT_LABELS_IT else None, "move": (x.move or "")[:120],
             "url": x.url if (x.url or "").startswith("https://www.google.com/maps/dir/?api=1&") and len(x.url) <= 2000 else None}
            for x in (body.plan or [])}
    days = max(1, min(int(body.days or 1), 14))
    pdf_bytes = await asyncio.to_thread(
        _build_itinerary_pdf_sync, docs, images, (body.traveler_name or "").strip(), plan, days, seo.base_url(request)
    )
    try:
        await _guest_itins.pdf_downloaded(body.code or "")
    except Exception as e:
        logger.warning("PDF download not counted: %s", e)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="itinerario-appartamento-matteo.pdf"'},
    )


# ============================================================
# Visits tracking (public)
# ============================================================
STAFF_GUEST_CODES = {"MATTEO26"}  # the host's test code
# Where visitors come from, to see whether the social posts bring people to the site.
CHANNELS = ["instagram", "tiktok", "facebook", "google", "booking", "whatsapp", "altro_sito", "diretto"]
FOUND_VIA = ["instagram", "tiktok", "facebook", "google", "booking", "passaparola", "altro"]
_CHANNEL_HINTS = [
    ("instagram", ("instagram", "ig")), ("tiktok", ("tiktok",)), ("facebook", ("facebook", "fb")),
    ("google", ("google", "gbp")), ("booking", ("booking",)), ("whatsapp", ("whatsapp", "wa.me")),
]


def visit_channel(utm: Optional[str], referrer: Optional[str]) -> str:
    """The channel of a visit: the link's utm_source first (posts and bio links carry it), then the referring site."""
    u = (utm or "").strip().lower()
    for ch, keys in _CHANNEL_HINTS:
        if u and any(u == k or u.startswith(k) for k in keys):
            return ch
    ref = (referrer or "").lower()
    if not ref.startswith("http"):
        return "diretto"
    if "onrender.com" in ref:
        return "diretto"
    for ch, keys in _CHANNEL_HINTS:
        if any(k in ref for k in keys if len(k) > 2):
            return ch
    return "altro_sito"


_BOT_UA = re.compile(r"bot|crawl|spider|slurp|headless|lighthouse|preview|facebookexternalhit|whatsapp|python|curl|wget", re.I)
# The same as a MongoDB filter: visits counted in the statistics.
REAL_VISITS = {"staff": {"$ne": True}, "ua": {"$not": _BOT_UA}}


async def _mark_staff_session(sid: str) -> int:
    """Remember a device of the host: its visits (also the earlier ones) are left out of the statistics."""
    await db.staff_sessions.update_one({"session_id": sid}, {"$set": {"session_id": sid, "at": now_utc().isoformat()}}, upsert=True)
    r = await db.visits.update_many({"session_id": sid}, {"$set": {"staff": True}})
    return r.modified_count


VISITS_RESET = "visits_reset_2026_12_22"  # asked by the host: statistics start again from zero


async def reset_visits_once() -> int:
    """Once: move every visit recorded so far to visits_archive (kept, not counted) and start from zero."""
    if await db.app_meta.find_one({"_id": VISITS_RESET}):
        return 0
    old = await db.visits.find({}).to_list(None)
    if old:
        at = now_utc().isoformat()
        await db.visits_archive.insert_many([{**{k: v for k, v in d.items() if k != "_id"}, "archived_at": at} for d in old])
        await db.visits.delete_many({"_id": {"$in": [d["_id"] for d in old]}})
    await db.app_meta.update_one({"_id": VISITS_RESET}, {"$set": {"done": True, "moved": len(old), "at": now_utc().isoformat()}}, upsert=True)
    return len(old)


@api.post("/admin/visits/staff-device")
async def mark_staff_device(body: StaffDeviceIn, _: str = Depends(get_current_admin)):
    """Called by the admin's device (at login and when opening the site logged in)."""
    sid = body.session_id.strip()[:128]
    if not sid:
        raise HTTPException(status_code=400, detail="Sessione mancante")
    return {"ok": True, "removed_visits": await _mark_staff_session(sid)}


@api.post("/track/visit")
async def track_visit(body: VisitIn, request: Request):
    """Record a unique visit per session_id (deduplicated per day)."""
    sid = body.session_id.strip()[:128]
    if not sid:
        return {"ok": False, "reason": "missing session id"}

    # Never count the host: devices that logged into the admin, the staff test code, robots.
    if (body.code or "").strip().upper() in STAFF_GUEST_CODES:
        await _mark_staff_session(sid)
        return {"ok": True, "staff": True}
    if await db.staff_sessions.find_one({"session_id": sid}):
        return {"ok": True, "staff": True}
    if _BOT_UA.search(request.headers.get("user-agent", "")):
        return {"ok": True, "bot": True}

    today = now_utc().date().isoformat()
    # Deduplicate: same session id within the same UTC day counts as 1 visit
    existing = await db.visits.find_one({"session_id": sid, "day": today})
    if existing:
        return {"ok": True, "deduped": True, "channel": visit_channel(body.utm, body.referrer)}

    ip = client_ip(request)
    ua = request.headers.get("user-agent", "")[:300]
    await db.visits.insert_one({
        "id": str(uuid.uuid4()),
        "session_id": sid,
        "day": today,
        "path": body.path,
        "referrer": body.referrer,
        "utm": (body.utm or "")[:40] or None,
        "channel": visit_channel(body.utm, body.referrer),
        "ip": ip,
        "ua": ua,
        "created_at": now_utc().isoformat(),
    })
    return {"ok": True, "deduped": False, "channel": visit_channel(body.utm, body.referrer)}


# ============================================================
# Manual bookings (admin-created, e.g. synced from Booking.com)
# ============================================================
@api.post("/admin/bookings/manual")
async def create_manual_booking(body: ManualBookingIn, _: str = Depends(get_current_admin)):
    if body.source not in ("site", "booking"):
        raise HTTPException(status_code=400, detail="Sorgente non valida (usa 'site' o 'booking')")
    if body.status not in ("pending", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="Stato non valido")

    ci = date.fromisoformat(body.check_in)
    co = date.fromisoformat(body.check_out)
    if co <= ci:
        raise HTTPException(status_code=400, detail="Date non valide")
    nights = (co - ci).days

    # If approved, check date conflicts with other approved bookings
    if body.status == "approved":
        blocked = await get_blocked_dates()
        for d in daterange(ci, co):
            if d.isoformat() in blocked:
                raise HTTPException(
                    status_code=400,
                    detail=f"Conflitto: la data {d.isoformat()} è già occupata da un'altra prenotazione approvata",
                )

    confirmation_code = gen_confirmation_code() if body.status == "approved" else None
    doc = {
        "id": str(uuid.uuid4()),
        "guest_name": body.guest_name,
        "guest_email": body.guest_email or "",
        "guest_phone": body.guest_phone,
        "check_in": body.check_in,
        "check_out": body.check_out,
        "guests": body.guests,
        "extras": {},
        "discount_code": None,
        "message": body.notes,
        "quote": {"total": float(body.total_amount), "nights": nights, "manual": True},
        "source": body.source,
        "status": body.status,
        "confirmation_code": confirmation_code,
        "manual": True,
        "created_at": now_utc().isoformat(),
        "approved_at": now_utc().isoformat() if body.status == "approved" else None,
    }
    await db.bookings.insert_one(doc)
    doc.pop("_id", None)

    # Fire-and-forget WhatsApp notification (manual booking)
    if body.status == "approved":
        text = _format_booking_message("📒 PRENOTAZIONE MANUALE INSERITA", doc)
        asyncio.create_task(send_whatsapp_notification("manual", text))

    return doc


# ============================================================
# Commission rates (admin)
# ============================================================
@api.get("/admin/commission-rates")
async def get_commission_rates(_: str = Depends(get_current_admin)):
    doc = await db.settings.find_one({"_id": "commission_rates"}, {"_id": 0})
    if not doc:
        doc = CommissionRatesIn().model_dump()
    return doc


@api.put("/admin/commission-rates")
async def update_commission_rates(body: CommissionRatesIn, _: str = Depends(get_current_admin)):
    payload = body.model_dump()
    await db.settings.update_one(
        {"_id": "commission_rates"},
        {"$set": payload},
        upsert=True,
    )
    return {"ok": True, **payload}


# ============================================================
# Booking.com reviews showcase
# ============================================================
class BookingReview(BaseModel):
    id: Optional[str] = None
    name: str
    country: Optional[str] = ""
    flag: Optional[str] = ""
    source: str = Field("booking", pattern="^(booking|google)$")
    rating: int = Field(5, ge=1, le=5)                 # stars (Google, or Booking reviews without a score)
    score: Optional[float] = Field(None, ge=1, le=10)  # the guest's score as shown on Booking (out of 10)
    title: Optional[str] = Field("", max_length=200)
    date: Optional[str] = Field("", max_length=10)    # YYYY-MM-DD, or YYYY-MM when only the month is known
    text: str
    visible: bool = True


class BookingReviewsIn(BaseModel):
    booking_url: Optional[str] = ""
    score: Optional[float] = Field(None, ge=0, le=10)
    review_count: Optional[int] = Field(None, ge=0)
    google_url: Optional[str] = ""
    google_score: Optional[float] = Field(None, ge=0, le=5)
    google_count: Optional[int] = Field(None, ge=0)
    reviews: List[BookingReview] = []


BOOKING_REVIEWS_DEFAULT = {
    "booking_url": "https://www.booking.com/Share-OlPuJb",
    "score": None,
    "review_count": None,
    "google_url": "",
    "google_score": None,
    "google_count": None,
    "reviews": [],
}


async def _get_booking_reviews() -> dict:
    doc = await db.settings.find_one({"_id": "booking_reviews"}, {"_id": 0})
    return {**BOOKING_REVIEWS_DEFAULT, **(doc or {})}


@api.get("/booking-reviews")
async def public_booking_reviews():
    d = await _get_booking_reviews()
    d["reviews"] = [{k: v for k, v in r.items() if k not in ("translations", "i18n_src")} for r in d.get("reviews", []) if r.get("visible", True)]
    return d


@api.get("/admin/booking-reviews")
async def admin_get_booking_reviews(_: str = Depends(get_current_admin)):
    return await _get_booking_reviews()


@api.put("/admin/booking-reviews")
async def admin_put_booking_reviews(body: BookingReviewsIn, _: str = Depends(get_current_admin)):
    data = body.model_dump()
    old = {r.get("id"): r for r in (await _get_booking_reviews()).get("reviews", [])}
    for r in data["reviews"]:
        r["id"] = r.get("id") or str(uuid.uuid4())
        if r["source"] == "google":
            r["score"] = None
        elif r.get("score"):
            r["rating"] = max(1, min(5, round(r["score"] / 2)))
        prev = old.get(r["id"], {})
        if prev.get("i18n_src") == _review_src(r):  # text unchanged: keep its translations
            for k in ("lang", "i18n", "i18n_src"):
                if k in prev:
                    r[k] = prev[k]
    # Fixed order within each source: highest score (or stars) first, then the most recent review
    data["reviews"].sort(key=lambda r: (r.get("source") == "booking", r.get("score") or r.get("rating", 5) * 2, r.get("date") or ""), reverse=True)
    await db.settings.update_one({"_id": "booking_reviews"}, {"$set": data}, upsert=True)
    _spawn_review_translation()
    return await _get_booking_reviews()


# ---- Reviews shown in the visitor's language: each review is translated once, when it is saved ----
REVIEW_LANGS = ("it", "en", "es", "fr", "de")
_review_tr_task: Optional[asyncio.Task] = None


def _review_src(r: dict) -> str:
    return (r.get("title") or "") + "\n\n" + (r.get("text") or "")


async def _translate_review(r: dict) -> Optional[dict]:
    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"review-i18n-{r['id']}",
        system_message=(
            "You translate a guest review of a holiday apartment for the host's website. "
            "Reply ONLY with a JSON object: {\"lang\": \"<ISO 639-1 code of the original language>\", "
            "\"it\": {\"title\": \"...\", \"text\": \"...\"}, \"en\": {...}, \"es\": {...}, \"fr\": {...}, \"de\": {...}}. "
            "Keep meaning, tone, line breaks and emoticons; keep people's and places' names; do not correct, shorten or add anything. "
            "In the original language copy title and text exactly. An empty title stays empty."
        ),
    )
    msg = json.dumps({"title": r.get("title") or "", "text": r.get("text") or ""}, ensure_ascii=False)
    raw = (await chat.send_message(UserMessage(text=msg)) or "").strip()
    raw = raw[raw.find("{"): raw.rfind("}") + 1]
    out = json.loads(raw)
    lang = str(out.get("lang") or "").lower()[:5]
    i18n = {k: {"title": str(v.get("title") or ""), "text": str(v.get("text") or "")}
            for k, v in out.items() if k in REVIEW_LANGS and k != lang and isinstance(v, dict) and v.get("text")}
    if len(i18n) < len([k for k in REVIEW_LANGS if k != lang]):
        return None
    return {"lang": lang, "i18n": i18n}


async def translate_pending_reviews() -> int:
    """Translate every review whose text has no up-to-date translations yet."""
    d = await _get_booking_reviews()
    todo = [r for r in d.get("reviews", []) if r.get("i18n_src") != _review_src(r)]
    sem = asyncio.Semaphore(3)
    done = 0

    async def one(r: dict):
        nonlocal done
        async with sem:
            try:
                res = await _translate_review(r)
            except Exception as e:
                logger.warning("Review translation failed for %s: %s", r.get("name"), e)
                return
            if not res:
                return
            await db.settings.update_one(
                {"_id": "booking_reviews", "reviews.id": r["id"]},
                {"$set": {"reviews.$.lang": res["lang"], "reviews.$.i18n": res["i18n"], "reviews.$.i18n_src": _review_src(r)}},
            )
            done += 1

    await asyncio.gather(*(one(r) for r in todo))
    return done


async def apply_bundled_review_translations() -> int:
    """Reviews of December 2026 come with ready translations (assets/reviews_i18n.json), keyed by review id:
    original text and language plus the other site languages. Applied only to reviews not translated yet."""
    path = ROOT_DIR / "assets" / "reviews_i18n.json"
    if not path.exists():
        return 0
    bundled = json.loads(path.read_text(encoding="utf-8"))
    d = await _get_booking_reviews()
    n = 0
    for r in d.get("reviews", []):
        b = bundled.get(r.get("id"))
        if not b or r.get("i18n"):
            continue
        orig = {"title": b["title"], "text": b["text"]}
        await db.settings.update_one(
            {"_id": "booking_reviews", "reviews.id": r["id"]},
            {"$set": {"reviews.$.title": orig["title"], "reviews.$.text": orig["text"], "reviews.$.lang": b["lang"],
                      "reviews.$.i18n": b["i18n"], "reviews.$.i18n_src": _review_src(orig)}},
        )
        n += 1
    return n


def _spawn_review_translation() -> None:
    global _review_tr_task
    if _review_tr_task and not _review_tr_task.done():
        _review_tr_task.add_done_callback(lambda _t: _spawn_review_translation())
        return
    _review_tr_task = asyncio.create_task(translate_pending_reviews())


class ReviewTranslateIn(BaseModel):
    lang: str


@api.post("/booking-reviews/{review_id}/translate")
async def translate_booking_review(review_id: str, body: ReviewTranslateIn):
    if body.lang not in SUPPORTED_LANGS:
        raise HTTPException(400, "Lingua non supportata")
    d = await _get_booking_reviews()
    review = next((r for r in d.get("reviews", []) if r.get("id") == review_id and r.get("visible", True)), None)
    if not review:
        raise HTTPException(404, "Recensione non trovata")
    title = review.get("title") or ""
    cached = (review.get("translations") or {}).get(body.lang)
    if cached and cached.get("src") == review["text"] and cached.get("title_src", "") == title:
        return {"text": cached["text"], "title": cached.get("title", "")}
    lang_name = {"it": "Italian", "en": "English", "es": "Spanish", "fr": "French", "de": "German"}[body.lang]
    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"review-tr-{review_id}-{body.lang}",
        system_message=(
            f"Translate the guest review into {lang_name}. Keep tone and meaning, do not translate proper nouns. "
            "If it is already in that language, return it unchanged. Reply ONLY with the translation, no quotes."
        ),
    ).with_model("anthropic", "claude-sonnet-4-5-20250929")
    try:
        text = (await chat.send_message(UserMessage(text=review["text"])) or "").strip().strip('"“”')
        title_tr = ""
        if title:
            chat_t = LlmChat(api_key=LLM_API_KEY, session_id=f"review-tr-title-{review_id}-{body.lang}",
                             system_message=chat.system_message).with_model("anthropic", "claude-sonnet-4-5-20250929")
            title_tr = (await chat_t.send_message(UserMessage(text=title)) or "").strip().strip('"“”')
    except Exception as e:
        logger.exception("Review translate error: %s", e)
        raise HTTPException(502, "Traduzione non disponibile, riprova più tardi")
    await db.settings.update_one(
        {"_id": "booking_reviews", "reviews.id": review_id},
        {"$set": {f"reviews.$.translations.{body.lang}": {"text": text, "src": review["text"], "title": title_tr, "title_src": title}}},
    )
    return {"text": text, "title": title_tr}


# ============================================================
# WhatsApp notifications settings (admin)
# ============================================================
@api.get("/admin/whatsapp")
async def get_whatsapp_settings(_: str = Depends(get_current_admin)):
    doc = await db.settings.find_one({"_id": "whatsapp"}, {"_id": 0})
    if not doc:
        doc = WhatsAppSettingsIn().model_dump()
    # Never echo the api_key back; expose only whether it's set
    api_key = doc.get("api_key", "")
    doc["api_key_set"] = bool(api_key)
    doc["api_key"] = ""
    return doc


@api.put("/admin/whatsapp")
async def update_whatsapp_settings(body: WhatsAppSettingsIn, _: str = Depends(get_current_admin)):
    payload = body.model_dump()
    # If api_key is empty, preserve the existing one (so the UI can avoid resending it)
    if not payload.get("api_key"):
        existing = await db.settings.find_one({"_id": "whatsapp"}, {"api_key": 1})
        if existing and existing.get("api_key"):
            payload["api_key"] = existing["api_key"]
    # Normalize phone
    payload["phone"] = _normalize_phone(payload.get("phone", ""))
    await db.settings.update_one(
        {"_id": "whatsapp"},
        {"$set": payload},
        upsert=True,
    )
    return {"ok": True, "api_key_set": bool(payload.get("api_key")), **{k: v for k, v in payload.items() if k != "api_key"}}


@api.post("/admin/whatsapp/test")
async def whatsapp_test(body: WhatsAppTestIn, _: str = Depends(get_current_admin)):
    cfg = await db.settings.find_one({"_id": "whatsapp"}, {"_id": 0})
    if not cfg:
        raise HTTPException(status_code=400, detail="Configura prima il numero e l'API key di CallMeBot")
    if not cfg.get("phone") or not cfg.get("api_key"):
        raise HTTPException(status_code=400, detail="Numero o API key mancanti")
    text = body.text or (
        "✅ *Test notifica WhatsApp*\n"
        "🏠 Appartamento Matteo\n\n"
        "Le notifiche di prenotazione funzionano correttamente!"
    )
    result = await _send_whatsapp_raw(cfg["phone"], cfg["api_key"], text)
    if not result["ok"]:
        raise HTTPException(
            status_code=502,
            detail=f"CallMeBot ha risposto: {result.get('body') or 'errore sconosciuto'}",
        )
    return {"ok": True, "provider_response": result["body"]}


# ============================================================
# Verifiche prezzi e orari (cantine, attrazioni, spiagge)
# ============================================================
class WatchApplyIn(BaseModel):
    price: Optional[str] = None
    hours: Optional[str] = None


class WatchExtraIn(BaseModel):
    label: str
    url: str
    kind: str = "beach"  # beach | other
    note: Optional[str] = ""


# Wineries' texts in the guest's language: ready translations (assets/wineries_i18n.json), then the ones
# Claude made for texts changed later (saved in winery_i18n). A text without translation stays Italian.
try:
    _WINERY_READY: dict = json.loads((ROOT_DIR / "assets" / "wineries_i18n.json").read_text("utf-8"))
except Exception:
    _WINERY_READY = {}
_winery_tr_running = False


async def _translate_winery_texts(texts: list) -> None:
    """Background: translate the winery texts that have no translation yet (needs the Claude key)."""
    global _winery_tr_running
    from llm_client import ai_configured
    if _winery_tr_running or not texts or not ai_configured():
        return
    _winery_tr_running = True
    try:
        chat = LlmChat(
            api_key=LLM_API_KEY, session_id=f"winery-i18n-{uuid.uuid4()}",
            system_message=(
                "You translate short Italian texts about winery visits in Sicily (tours, prices, opening hours, booking). "
                "Reply ONLY with a JSON object: {\"en\": {\"<italian text>\": \"<translation>\", ...}, \"es\": {...}, \"fr\": {...}, \"de\": {...}}. "
                "Keep tour names in «», prices, times, emails, phone numbers and the ** marks exactly; do not add or remove information."),
        )
        raw = (await chat.send_message(UserMessage(text=json.dumps(texts[:40], ensure_ascii=False))) or "").strip()
        out = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        for it_text in texts[:40]:
            tr = {lg: str((out.get(lg) or {}).get(it_text) or "").strip() for lg in FAQ_LANGS}
            tr = {lg: v for lg, v in tr.items() if v}
            if tr:
                await db.winery_i18n.update_one({"_id": it_text}, {"$set": {"tr": tr, "at": now_utc().isoformat()}}, upsert=True)
    except Exception as e:
        logger.warning("Winery translation failed: %s", e)
    finally:
        _winery_tr_running = False


@api.get("/wineries")
async def public_wineries(lang: str = "it"):
    """Le cantine della brochure del vino, con prezzi e orari aggiornati dall'admin, nella lingua dell'ospite."""
    lang = (lang or "it")[:2].lower()
    states = {d["_id"]: d async for d in db.watch_state.find({"_id": {"$regex": "^winery:"}}, {"verified_at": 1, "checked_at": 1})}
    out = []
    async for w in db.wineries.find({}, {"_id": 0}).sort("n", 1):
        st = states.get(f"winery:{w['key']}") or {}
        out.append({**w, "verified_at": st.get("verified_at")})
    if lang not in FAQ_LANGS:
        return {"wineries": out}
    texts = {x for w in out for x in [w.get("place"), w.get("when"), w.get("book"), *(w.get("experiences") or [])] if x}
    saved = {d["_id"]: d.get("tr") or {} async for d in db.winery_i18n.find({"_id": {"$in": list(texts)}})}
    missing = []

    def tr(x):
        if not x:
            return x
        v = (_WINERY_READY.get(x) or {}).get(lang) or (saved.get(x) or {}).get(lang)
        if not v:
            missing.append(x)
        return v or x
    for w in out:
        for k in ("place", "when", "book"):
            w[k] = tr(w.get(k))
        w["experiences"] = [tr(x) for x in w.get("experiences") or []]
    if missing:
        asyncio.create_task(_translate_winery_texts(sorted(set(missing))))
    return {"wineries": out}


@api.get("/admin/watch")
async def admin_watch(_: str = Depends(get_current_admin)):
    from llm_client import ai_configured
    sources = await price_watch.list_sources(db)
    states = {d["_id"]: d async for d in db.watch_state.find({})}
    items = []
    for s_ in sources:
        st = states.get(s_["id"]) or {}
        status = "error" if st.get("error") else (st.get("status") or "pending")
        items.append({**s_, "status": status, "checked_at": st.get("checked_at"), "changed_at": st.get("changed_at"),
                      "verified_at": st.get("verified_at"), "error": st.get("error"),
                      "added": st.get("added") or [], "removed": st.get("removed") or [], "proposal": st.get("proposal")})
    meta = await db.app_meta.find_one({"_id": "price_watch"}, {"_id": 0}) or {}
    return {"items": items, "last_run": meta.get("last_run"), "last_counts": meta.get("last_counts"),
            "next_check": price_watch.next_check(datetime.now(timezone.utc)), "ai_available": ai_configured(),
            "claude_cents_per_page": price_watch.CLAUDE_CENTS_PER_PAGE, "running": bool(getattr(app.state, "price_watch_running", False))}


async def _run_watch_now():
    app.state.price_watch_running = True
    try:
        await price_watch.run_check(db, lambda text: send_whatsapp_notification("price_watch", text))
    except Exception as e:
        logger.warning("Controllo prezzi manuale non riuscito: %s", e)
    finally:
        app.state.price_watch_running = False


@api.post("/admin/watch/run")
async def admin_watch_run(_: str = Depends(get_current_admin)):
    if getattr(app.state, "price_watch_running", False):
        return {"ok": True, "already_running": True}
    app.state.price_watch_running = True
    asyncio.create_task(_run_watch_now())
    return {"ok": True}


@api.post("/admin/watch/{sid}/analyze")
async def admin_watch_analyze(sid: str, _: str = Depends(get_current_admin)):
    from llm_client import ai_configured
    if not ai_configured():
        raise HTTPException(status_code=400, detail="Claude non è collegato: manca ANTHROPIC_API_KEY su Render.")
    src = await price_watch.source_by_id(db, sid)
    if not src:
        raise HTTPException(status_code=404, detail="Pagina non trovata")
    st = await db.watch_state.find_one({"_id": sid}) or {}
    lines = st.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="Nessun testo letto da questa pagina: controllala a mano.")
    chat = LlmChat(session_id=f"watch-{sid}", system_message=price_watch.CLAUDE_SYSTEM).with_params(max_tokens=2000)
    try:
        text = await chat.send_message(UserMessage(text=price_watch.claude_prompt(src, lines)))
        proposal = price_watch.parse_claude_json(text)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Analisi non riuscita: {str(e)[:200]}")
    proposal["at"] = datetime.now(timezone.utc).isoformat()
    await db.watch_state.update_one({"_id": sid}, {"$set": {"proposal": proposal}})
    return proposal


@api.post("/admin/watch/{sid}/apply")
async def admin_watch_apply(sid: str, body: WatchApplyIn, _: str = Depends(get_current_admin)):
    """Salva i valori (scritti a mano o proposti da Claude) e segna la pagina come verificata."""
    src = await price_watch.source_by_id(db, sid)
    if not src:
        raise HTTPException(status_code=404, detail="Pagina non trovata")
    await price_watch.apply_values(db, src, body.price, body.hours)
    await price_watch.mark_verified(db, sid)
    return {"ok": True}


@api.post("/admin/watch/{sid}/verified")
async def admin_watch_verified(sid: str, _: str = Depends(get_current_admin)):
    """Controllata a mano: nessuna modifica da fare."""
    await price_watch.mark_verified(db, sid)
    return {"ok": True}


@api.post("/admin/watch/extra")
async def admin_watch_add_extra(body: WatchExtraIn, _: str = Depends(get_current_admin)):
    if not re.match(r"^https?://", body.url.strip()) or not body.label.strip():
        raise HTTPException(status_code=400, detail="Servono un nome e un indirizzo che inizia con https://")
    kind = body.kind if body.kind in ("beach", "other") else "other"
    doc = price_watch.new_extra(body.label, body.url, kind, body.note or "")
    await db.watch_extra.insert_one(dict(doc))
    return doc


@api.delete("/admin/watch/extra/{eid}")
async def admin_watch_del_extra(eid: str, _: str = Depends(get_current_admin)):
    await db.watch_extra.delete_one({"id": eid})
    await db.watch_state.delete_one({"_id": f"extra:{eid}"})
    return {"ok": True}


# ============================================================
# Stats (admin)
# ============================================================
@api.get("/admin/stats")
async def get_stats(_: str = Depends(get_current_admin)):
    # Total unique visits (deduplicated by session/day already at insert time)
    total_visits = await db.visits.count_documents(REAL_VISITS)

    # Total bookings
    total_bookings = await db.bookings.count_documents({})
    approved_bookings = await db.bookings.count_documents({"status": "approved"})
    pending_bookings = await db.bookings.count_documents({"status": "pending"})
    rejected_bookings = await db.bookings.count_documents({"status": "rejected"})

    # By source
    site_bookings = await db.bookings.count_documents({"source": "site"})
    booking_com_bookings = await db.bookings.count_documents({"source": "booking"})

    # Conversion rate (only counts approved over unique visits)
    conversion_rate = (approved_bookings / total_visits * 100.0) if total_visits > 0 else 0.0

    # Visits in last 30 days (daily breakdown)
    from collections import defaultdict
    cur = db.visits.find(REAL_VISITS, {"_id": 0, "day": 1})
    by_day = defaultdict(int)
    async for v in cur:
        by_day[v["day"]] = by_day[v["day"]] + 1
    daily = sorted([{"day": d, "count": c} for d, c in by_day.items()], key=lambda x: x["day"])[-30:]

    return {
        "total_visits": total_visits,
        "total_bookings": total_bookings,
        "approved_bookings": approved_bookings,
        "pending_bookings": pending_bookings,
        "rejected_bookings": rejected_bookings,
        "site_bookings": site_bookings,
        "booking_com_bookings": booking_com_bookings,
        "conversion_rate": round(conversion_rate, 2),
        "daily_visits": daily,
        "social": await social_summary(30),
    }


async def social_summary(days: int) -> dict:
    """Visits and booking requests per channel in the last `days` days (counts only, no personal data).
    Visits recorded before the channel was tracked are not counted here."""
    since_day = (now_utc() - timedelta(days=days)).date().isoformat()
    since_ts = (now_utc() - timedelta(days=days)).isoformat()
    visits = {c: 0 for c in CHANNELS}
    q = {**REAL_VISITS, "day": {"$gte": since_day}, "channel": {"$in": CHANNELS}}
    async for r in db.visits.aggregate([{"$match": q}, {"$group": {"_id": "$channel", "n": {"$sum": 1}}}]):
        visits[r["_id"]] = r["n"]
    req_channel = {c: 0 for c in CHANNELS}
    found_via = {f: 0 for f in FOUND_VIA}
    async for b in db.bookings.find({"source": "site", "created_at": {"$gte": since_ts}},
                                    {"_id": 0, "channel": 1, "found_via": 1}):
        if b.get("channel") in req_channel:
            req_channel[b["channel"]] += 1
        if b.get("found_via") in found_via:
            found_via[b["found_via"]] += 1
    return {"days": days, "visits": visits, "requests_by_channel": req_channel, "requests_found_via": found_via}


@api.get("/stats/social")
async def public_social_summary(days: int = 7):
    """Weekly figures for the Monday marketing routine (it has no admin login): only counts per channel."""
    return await social_summary(max(1, min(int(days), 31)))


# ============================================================
# Accounting (admin)
# ============================================================
def compute_net(total: float, source: str, rates: dict) -> dict:
    """Apply cascade commissions for Booking.com sales. Site sales keep full revenue."""
    gross = float(total or 0.0)
    breakdown = {
        "gross": round(gross, 2),
        "state": 0.0,
        "booking": 0.0,
        "vat": 0.0,
        "bank": 0.0,
        "total_commissions": 0.0,
        "net": round(gross, 2),
    }
    if source != "booking":
        return breakdown

    state_pct = float(rates.get("state_pct", 21.0))
    booking_pct = float(rates.get("booking_pct", 15.0))
    vat_pct = float(rates.get("vat_pct", 3.7))
    bank_pct = float(rates.get("bank_pct", 1.5))

    # All percentages are applied to gross
    state = gross * state_pct / 100.0
    booking_fee = gross * booking_pct / 100.0
    vat = gross * vat_pct / 100.0
    bank = gross * bank_pct / 100.0
    total_comm = state + booking_fee + vat + bank
    net = gross - total_comm
    breakdown.update({
        "state": round(state, 2),
        "booking": round(booking_fee, 2),
        "vat": round(vat, 2),
        "bank": round(bank, 2),
        "total_commissions": round(total_comm, 2),
        "net": round(net, 2),
        "rates": {
            "state_pct": state_pct,
            "booking_pct": booking_pct,
            "vat_pct": vat_pct,
            "bank_pct": bank_pct,
        },
    })
    return breakdown


@api.get("/admin/accounting")
async def get_accounting(_: str = Depends(get_current_admin)):
    rates_doc = await db.settings.find_one({"_id": "commission_rates"}, {"_id": 0})
    rates = rates_doc or CommissionRatesIn().model_dump()

    # Only approved bookings contribute to accounting
    cur = db.bookings.find({"status": "approved"}, {"_id": 0}).sort("check_in", 1)
    bookings = await cur.to_list(2000)

    items = []
    totals = {
        "gross_total": 0.0,
        "net_total": 0.0,
        "commissions_total": 0.0,
        "site_gross": 0.0,
        "site_net": 0.0,
        "booking_gross": 0.0,
        "booking_net": 0.0,
        "by_commission": {"state": 0.0, "booking": 0.0, "vat": 0.0, "bank": 0.0},
    }

    for b in bookings:
        total = float(((b.get("quote") or {}).get("total")) or 0.0)
        source = b.get("source") or "site"
        bd = compute_net(total, source, rates)
        item = {
            "id": b.get("id"),
            "guest_name": b.get("guest_name"),
            "check_in": b.get("check_in"),
            "check_out": b.get("check_out"),
            "source": source,
            "status": b.get("status"),
            "confirmation_code": b.get("confirmation_code"),
            "breakdown": bd,
        }
        items.append(item)

        totals["gross_total"] += bd["gross"]
        totals["net_total"] += bd["net"]
        totals["commissions_total"] += bd["total_commissions"]
        if source == "booking":
            totals["booking_gross"] += bd["gross"]
            totals["booking_net"] += bd["net"]
            totals["by_commission"]["state"] += bd["state"]
            totals["by_commission"]["booking"] += bd["booking"]
            totals["by_commission"]["vat"] += bd["vat"]
            totals["by_commission"]["bank"] += bd["bank"]
        else:
            totals["site_gross"] += bd["gross"]
            totals["site_net"] += bd["net"]

    # Round totals
    for k, v in totals.items():
        if isinstance(v, dict):
            for kk in v:
                v[kk] = round(v[kk], 2)
        else:
            totals[k] = round(v, 2)

    return {"rates": rates, "items": items, "totals": totals}


# ============================================================
# Cucina Siciliana — override piatti (admin)
# I default statici vivono nel frontend; qui salviamo solo le modifiche
# dell'admin (per id) e gli eventuali piatti custom aggiunti.
# ============================================================
class DishIn(BaseModel):
    name: Optional[str] = None
    region: Optional[str] = None
    category: Optional[str] = None
    icon: Optional[str] = None
    description: Optional[str] = None
    ingredients: Optional[List[str]] = None
    funFact: Optional[str] = None
    image: Optional[str] = None
    hidden: Optional[bool] = None
    custom: Optional[bool] = None


@api.get("/dishes/overrides")
async def list_dish_overrides():
    docs = await db.dish_overrides.find({}, {"_id": 0}).to_list(1000)
    return docs


@api.put("/dishes/{dish_id}")
async def upsert_dish(dish_id: str, body: DishIn, _: str = Depends(get_current_admin)):
    payload = {k: v for k, v in body.model_dump().items() if v is not None}
    payload["id"] = dish_id
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.dish_overrides.update_one({"id": dish_id}, {"$set": payload}, upsert=True)
    doc = await db.dish_overrides.find_one({"id": dish_id}, {"_id": 0})
    return doc


@api.post("/dishes")
async def create_dish(body: DishIn, _: str = Depends(get_current_admin)):
    dish_id = "custom-" + uuid.uuid4().hex[:10]
    payload = {k: v for k, v in body.model_dump().items() if v is not None}
    payload["id"] = dish_id
    payload["custom"] = True
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.dish_overrides.insert_one(dict(payload))
    return {"id": dish_id}


@api.delete("/dishes/{dish_id}")
async def reset_dish(dish_id: str, _: str = Depends(get_current_admin)):
    await db.dish_overrides.delete_one({"id": dish_id})
    return {"ok": True}



# ============================================================
# Beaches: the guide list is built into the app; the admin saves changes as overrides
# ============================================================
class BeachIn(BaseModel):
    name: Optional[str] = None
    lat: Optional[float] = None  # only used by beaches created from the admin
    lng: Optional[float] = None
    location: Optional[str] = None
    prov: Optional[str] = None
    time: Optional[str] = None
    dist: Optional[str] = None
    kids: Optional[bool] = None
    lidi: Optional[bool] = None
    snorkel: Optional[bool] = None
    park: Optional[bool] = None
    parking_type: Optional[str] = None  # free | paid | mixed
    wind_good: Optional[List[str]] = None
    wind_bad: Optional[List[str]] = None
    image: Optional[str] = None
    # Italian texts
    type: Optional[str] = None
    access: Optional[str] = None
    desc: Optional[str] = None
    crowd: Optional[str] = None
    food: Optional[str] = None
    seabed: Optional[str] = None
    parking_info: Optional[str] = None
    tips: Optional[str] = None
    hidden: Optional[bool] = None
    zone: Optional[str] = None  # id of the attraction (reserve, island) the beach is part of; "" = none


_WEATHER_URL = ("https://api.open-meteo.com/v1/forecast?latitude=38.0667&longitude=13.0333"
                "&current_weather=true&daily=sunset,uv_index_max&timezone=Europe%2FRome")
# Weather zones of the provinces of Palermo and Trapani: wind is read on land near the beaches,
# waves at a point in the sea in front of them (the wave model has no values on land).
# (id, name, lat, lng, sea_lat, sea_lng)
WEATHER_ZONES = [
    ("golfo", "Trappeto e Golfo di Castellammare", 38.0667, 13.0333, 38.10, 12.98),
    ("palermo", "Terrasini, Mondello e Palermo", 38.19, 13.28, 38.24, 13.30),
    ("palermo_est", "Bagheria, Altavilla e Trabia", 38.08, 13.55, 38.12, 13.62),
    ("cefalu", "Cefalù e Pollina", 38.035, 14.015, 38.07, 14.02),
    ("trapani", "San Vito, Erice e Trapani", 38.10, 12.65, 38.14, 12.62),
    ("egadi", "Isole Egadi", 37.92, 12.33, 37.89, 12.26),
    ("sud", "Marsala, Mazara e Selinunte", 37.65, 12.59, 37.59, 12.60),
]
_ZONES_WIND_URL = (
    "https://api.open-meteo.com/v1/forecast?latitude=" + ",".join(str(z[2]) for z in WEATHER_ZONES)
    + "&longitude=" + ",".join(str(z[3]) for z in WEATHER_ZONES)
    + "&current=temperature_2m,wind_speed_10m,wind_direction_10m&timezone=Europe%2FRome&forecast_days=1"
)
_ZONES_WAVE_URL = (
    "https://marine-api.open-meteo.com/v1/marine?latitude=" + ",".join(str(z[4]) for z in WEATHER_ZONES)
    + "&longitude=" + ",".join(str(z[5]) for z in WEATHER_ZONES) + "&current=wave_height"
)
_weather_cache: dict = {"at": 0.0, "data": None}
_weather_lock = asyncio.Lock()
# Last answer from Open-Meteo, for the diagnosis page /api/beaches/weather/status.
_weather_status: dict = {"ok_at": None, "error_at": None, "error": None}
# After a refusal Open-Meteo is not asked again for a while (the page answers at once and the guest's
# browser asks Open-Meteo itself): 1 hour after "daily limit exceeded", 10 minutes after other errors.
_weather_pause = {"until": 0.0}
WEATHER_FRESH = 3600          # seconds: weather and waves are asked again after one hour
WEATHER_STALE_MAX = 3 * 3600  # seconds: an older reading is never shown (the guest's browser asks Open-Meteo itself)


def _weather_failed(e: Exception) -> None:
    resp = getattr(e, "response", None)
    detail = f"HTTP {resp.status_code}: {resp.text[:160]}" if resp is not None else f"{type(e).__name__}: {str(e)[:160]}"
    _weather_status.update(error_at=datetime.now(timezone.utc).isoformat(), error=detail)
    _weather_pause["until"] = time.time() + (3600 if resp is not None and resp.status_code == 429 else 600)


def _weather_ok() -> None:
    _weather_status["ok_at"] = datetime.now(timezone.utc).isoformat()


async def _zones_weather(client: "httpx.AsyncClient") -> list:
    """Wind and temperature for every zone, plus wave height when the marine model answers (else null)."""
    r = await client.get(_ZONES_WIND_URL)
    r.raise_for_status()
    winds = r.json()
    if isinstance(winds, dict):
        winds = [winds]
    waves: list = []
    try:
        rw = await client.get(_ZONES_WAVE_URL)
        rw.raise_for_status()
        waves = rw.json()
        if isinstance(waves, dict):
            waves = [waves]
    except Exception as e:  # waves are a plus: the zones keep their wind without them
        logger.warning("Wave heights not available: %s", e)
    out = []
    for i, (zid, name, lat, lng, _slat, _slng) in enumerate(WEATHER_ZONES):
        cur = (winds[i] if i < len(winds) else {}).get("current") or {}
        wave = ((waves[i] if i < len(waves) else {}).get("current") or {}).get("wave_height")
        if not isinstance(cur.get("wind_direction_10m"), (int, float)):
            continue
        out.append({
            "id": zid, "name": name, "lat": lat, "lng": lng,
            "temp": round(cur["temperature_2m"]) if isinstance(cur.get("temperature_2m"), (int, float)) else None,
            "wind_speed": round(cur.get("wind_speed_10m") or 0),
            "wind_dir": cur["wind_direction_10m"],
            "wave_height": round(wave, 1) if isinstance(wave, (int, float)) else None,
        })
    return out


@api.get("/beaches/weather")
async def beaches_weather():
    """Weather at Trappeto for the beach compass, plus wind and waves for each zone of the provinces of
    Palermo and Trapani. Asked to Open-Meteo at most once an hour for all guests; the last reading is kept
    in the database too, so a restart of the server does not ask again.
    If Open-Meteo does not answer, the last reading (up to 3 hours old) is returned; never invented values."""
    now = time.time()
    async with _weather_lock:
        if not _weather_cache["data"]:
            saved = await db.weather_cache.find_one({"_id": "zones"})
            if saved and saved.get("data"):
                _weather_cache.update(at=saved.get("at", 0.0), data=saved["data"])
        if _weather_cache["data"] and now - _weather_cache["at"] < WEATHER_FRESH:
            return _weather_cache["data"]
        if now < _weather_pause["until"]:
            if _weather_cache["data"] and now - _weather_cache["at"] < WEATHER_STALE_MAX:
                return _weather_cache["data"]
            raise HTTPException(status_code=503, detail="Meteo non disponibile")
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r = await client.get(_WEATHER_URL)
                r.raise_for_status()
                d = r.json()
                try:
                    zones = await _zones_weather(client)
                except Exception as e:
                    logger.warning("Zone weather not available: %s", e)
                    zones = []
            cw = d["current_weather"]
            daily = d.get("daily") or {}
            uv = (daily.get("uv_index_max") or [None])[0]
            sunset = (daily.get("sunset") or [None])[0]
            data = {
                "temp": round(cw["temperature"]),
                "wind_speed": round(cw["windspeed"]),
                "wind_dir": cw["winddirection"],
                "uv": round(uv) if isinstance(uv, (int, float)) else None,
                "sunset": sunset.split("T")[1] if isinstance(sunset, str) and "T" in sunset else None,
                "zones": zones,
                "read_at": datetime.now(timezone.utc).isoformat(),
            }
            _weather_cache.update(at=now, data=data)
            _weather_ok()
            await db.weather_cache.update_one({"_id": "zones"}, {"$set": {"at": now, "data": data}}, upsert=True)
            return data
        except Exception as e:  # network, rate limit or unexpected answer
            logger.warning("Beach weather not available: %s", e)
            _weather_failed(e)
            if _weather_cache["data"] and now - _weather_cache["at"] < WEATHER_STALE_MAX:
                return _weather_cache["data"]
            raise HTTPException(status_code=503, detail="Meteo non disponibile")


@api.get("/beaches/weather/status")
async def beaches_weather_status():
    """When Open-Meteo last answered and the last error (no personal data): to check the beach weather."""
    return {**_weather_status, "paused_until": datetime.fromtimestamp(_weather_pause["until"], timezone.utc).isoformat()
            if _weather_pause["until"] > time.time() else None,
            "zones_read_at": (_weather_cache.get("data") or {}).get("read_at"),
            "points_known": len(_point_store)}


# Wind and waves of each beach point: (lat, lng) -> {"at": time, "rec": {...}}; also saved in the database.
_point_store: dict = {}
_points_lock = asyncio.Lock()
_points_loaded = False
POINTS_MAX = 120
# Provinces of Palermo and Trapani, with the Egadi islands (a little margin around).
_PT_LAT = (37.4, 38.4)
_PT_LNG = (11.8, 14.4)


async def _fetch_points(points: list) -> dict:
    """One request for wind and one for waves at all the given points -> {(lat, lng): rec}."""
    lats = ",".join(str(p[0]) for p in points)
    lngs = ",".join(str(p[1]) for p in points)
    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.get(
            f"https://api.open-meteo.com/v1/forecast?latitude={lats}&longitude={lngs}"
            "&current=temperature_2m,wind_speed_10m,wind_direction_10m&timezone=Europe%2FRome&forecast_days=1"
        )
        r.raise_for_status()
        winds = r.json()
        winds = [winds] if isinstance(winds, dict) else winds
        waves: list = []
        try:
            rw = await client.get(
                f"https://marine-api.open-meteo.com/v1/marine?latitude={lats}&longitude={lngs}&current=wave_height"
            )
            rw.raise_for_status()
            waves = rw.json()
            waves = [waves] if isinstance(waves, dict) else waves
        except Exception as e:  # waves are a plus
            logger.warning("Beach wave heights not available: %s", e)
    out = {}
    read_at = datetime.now(timezone.utc).isoformat()
    for i, (la, lo) in enumerate(points):
        cur = (winds[i] if i < len(winds) else {}).get("current") or {}
        wave = ((waves[i] if i < len(waves) else {}).get("current") or {}).get("wave_height")
        wd = cur.get("wind_direction_10m")
        out[(la, lo)] = {
            "lat": la, "lng": lo,
            "temp": round(cur["temperature_2m"]) if isinstance(cur.get("temperature_2m"), (int, float)) else None,
            "wind_speed": round(cur["wind_speed_10m"]) if isinstance(cur.get("wind_speed_10m"), (int, float)) else None,
            "wind_dir": wd if isinstance(wd, (int, float)) else None,
            "wave_height": round(wave, 1) if isinstance(wave, (int, float)) else None,
            "read_at": read_at,
        }
    return out


@api.get("/beaches/weather/points")
async def beaches_weather_points(pts: str = ""):
    """Wind and waves at each beach: pts = "lat,lng;lat,lng;..." (provinces of Palermo and Trapani only).
    Each point is kept for one hour (in memory and in the database), so the list page and every beach page
    share the same readings; only the points missing or older than one hour are asked to Open-Meteo, in one
    request (each point counts as one call in Open-Meteo's free daily limit).
    Waves come from a coarser sea model (cells of a few km): nearby beaches can share the same value.
    If Open-Meteo does not answer, readings up to 3 hours old are used; otherwise 503 and the guest's browser
    asks Open-Meteo directly. Missing values stay null (never invented)."""
    global _points_loaded
    points: list = []
    for part in pts.split(";"):
        try:
            la, lo = (round(float(x), 3) for x in part.split(","))
        except ValueError:
            continue
        if _PT_LAT[0] <= la <= _PT_LAT[1] and _PT_LNG[0] <= lo <= _PT_LNG[1] and (la, lo) not in points:
            points.append((la, lo))
        if len(points) >= POINTS_MAX:
            break
    if not points:
        raise HTTPException(status_code=400, detail="Nessun punto valido")
    now = time.time()
    async with _points_lock:
        if not _points_loaded:
            async for d in db.weather_cache.find({"_id": {"$regex": "^pt:"}}):
                k = (d["rec"]["lat"], d["rec"]["lng"])
                _point_store[k] = {"at": d.get("at", 0.0), "rec": d["rec"]}
            _points_loaded = True
        todo = [p for p in points if not (_point_store.get(p) and now - _point_store[p]["at"] < WEATHER_FRESH)]
        if todo and now >= _weather_pause["until"]:
            try:
                fresh = await _fetch_points(todo)
                _weather_ok()
                for k, rec in fresh.items():
                    _point_store[k] = {"at": now, "rec": rec}
                    await db.weather_cache.update_one({"_id": f"pt:{k[0]},{k[1]}"}, {"$set": {"at": now, "rec": rec}}, upsert=True)
            except Exception as e:
                logger.warning("Beach point weather not available: %s", e)
                _weather_failed(e)
        data = [(_point_store.get(p) or {}).get("rec") for p in points
                if _point_store.get(p) and now - _point_store[p]["at"] < WEATHER_STALE_MAX]
        if not data:
            raise HTTPException(status_code=503, detail="Meteo non disponibile")
        return data


@api.get("/beaches/overrides")
async def list_beach_overrides():
    return await db.beach_overrides.find({}, {"_id": 0}).to_list(1000)


@api.get("/beaches/bathing-summary")
async def get_bathing_summary(response: Response):
    """Bathing status of every beach in one answer, for the beach list."""
    response.headers["Cache-Control"] = "public, max-age=1800"
    return await bathing.summary(db)


@api.get("/beaches/{beach_id}/bathing")
async def get_beach_bathing(beach_id: str, response: Response):
    """Official bathing-water status (Portale Acque) of the monitoring points linked to this beach."""
    data = await bathing.beach_bathing(db, beach_id)
    if data is None:
        raise HTTPException(status_code=404, detail="No bathing data for this beach")
    response.headers["Cache-Control"] = "public, max-age=1800"
    return data


@api.put("/beaches/{beach_id}")
async def upsert_beach(beach_id: str, body: BeachIn, _: str = Depends(get_current_admin)):
    payload = {k: v for k, v in body.model_dump().items() if v is not None}
    payload["id"] = beach_id
    payload["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.beach_overrides.update_one({"id": beach_id}, {"$set": payload}, upsert=True)
    return await db.beach_overrides.find_one({"id": beach_id}, {"_id": 0})


class BeachAttractionIn(BaseModel):
    mode: str  # "beach" = only in the Beaches section, "both" = also in the attractions list
    # Beach data used to create the attraction when none is linked yet
    name: Optional[str] = None
    location: Optional[str] = None
    prov: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    desc: Optional[str] = None
    image: Optional[str] = None


@api.put("/beaches/{beach_id}/attraction")
async def set_beach_attraction(beach_id: str, body: BeachAttractionIn, _: str = Depends(get_current_admin)):
    """From the beach editor: show this beach also among the attractions, or only in the Beaches section."""
    if body.mode not in ("beach", "both"):
        raise HTTPException(status_code=400, detail="Tipo non valido")
    linked = await db.pois.find({"beach_id": beach_id, "beach_role": {"$in": ["both", "beach"]}}, {"_id": 0}).to_list(50)
    if linked:
        main = next((p for p in linked if p.get("beach_role") == "both"), linked[0])
        if body.mode == "both":
            await db.pois.update_one({"id": main["id"]}, {"$set": {"beach_role": "both"}})
        else:
            await db.pois.update_many({"beach_id": beach_id, "beach_role": "both"}, {"$set": {"beach_role": "beach"}})
        return {"ok": True, "poi_id": main["id"]}
    if body.mode == "beach":
        return {"ok": True, "poi_id": None}
    if not body.name or body.lat is None or body.lng is None:
        raise HTTPException(status_code=400, detail="Dati spiaggia mancanti")
    doc = {
        "id": str(uuid.uuid4()), "name": body.name, "category": "beach", "lat": body.lat, "lng": body.lng,
        "town": body.location, "province": body.prov, "description": body.desc, "image_url": body.image,
        "beach_role": "both", "beach_id": beach_id,
        "info_updated": now_utc().date().isoformat(), "created_at": now_utc().isoformat(),
    }
    await db.pois.insert_one(doc)
    _routes.places_changed()
    return {"ok": True, "poi_id": doc["id"]}


@api.delete("/beaches/{beach_id}")
async def reset_beach(beach_id: str, _: str = Depends(get_current_admin)):
    await db.beach_overrides.delete_one({"id": beach_id})
    return {"ok": True}


# ============================================================
# Object storage: image uploads (admin) + public file serving
# ============================================================
UPLOAD_MAX_BYTES = 10 * 1024 * 1024


@api.post("/admin/uploads")
async def admin_upload_image(body: PhotoIn, _: str = Depends(get_current_admin)):
    if not body.data_url.startswith("data:") or "," not in body.data_url:
        raise HTTPException(status_code=400, detail="Formato immagine non valido")
    header, b64 = body.data_url.split(",", 1)
    mime = header[5:].split(";")[0] or "image/jpeg"
    if not mime.startswith("image/"):
        raise HTTPException(status_code=400, detail="Carica un'immagine")
    try:
        data = base64.b64decode(b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Immagine non valida")
    if len(data) > UPLOAD_MAX_BYTES:
        raise HTTPException(status_code=400, detail="Immagine troppo grande (max 10 MB)")
    ext = mime.split("/")[-1].replace("jpeg", "jpg")
    path = f"{object_storage.APP_NAME}/uploads/{uuid.uuid4()}.{ext}"
    try:
        res = await asyncio.to_thread(object_storage.put_object, path, data, mime)
    except Exception as e:
        logger.exception("Upload failed: %s", e)
        raise HTTPException(status_code=502, detail="Caricamento non riuscito, riprova")
    await db.files.insert_one({
        "id": str(uuid.uuid4()),
        "storage_path": res["path"],
        "original_filename": body.filename,
        "content_type": mime,
        "size": len(data),
        "is_deleted": False,
        "created_at": now_utc().isoformat(),
    })
    asyncio.create_task(prepare_image_variants([res["path"]]))
    return {"url": f"/api/files/{res['path']}", "path": res["path"]}


# Widths a photo can be asked for with ?w=..., so the phone downloads a small copy and not the original.
# The pages ask for the width that fills the image on the screen at its pixel density (frontend imgUri).
IMAGE_WIDTHS = (320, 480, 640, 800, 1080, 1600)
# Widths made in advance for every photo (the ones the pages use), so no visitor waits for a resize.
PREPARED_WIDTHS = (480, 640, 800, 1080, 1600)
_resized_cache: "collections.OrderedDict[tuple, tuple]" = collections.OrderedDict()  # (bytes, type)


def _resize_webp(data: bytes, width: int) -> Optional[bytes]:
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im)
        if im.width > width:
            im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        out = io.BytesIO()
        # High quality (no visible difference from the original); made once and kept.
        im.save(out, "WEBP", quality=85, method=6)
        return out.getvalue()
    except Exception as e:  # not an image Pillow can read: serve the original
        logger.warning("Resize failed: %s", e)
        return None


def _resizable(ctype: str) -> bool:
    return ctype.startswith("image/") and "svg" not in ctype and "gif" not in ctype


def _remember_variant(key: tuple, data: tuple) -> None:
    _resized_cache[key] = data
    _resized_cache.move_to_end(key)
    while sum(len(v[0]) for v in _resized_cache.values()) > 40 * 1024 * 1024:
        _resized_cache.popitem(last=False)


async def _make_variant(path: str, width: int, original: Optional[bytes] = None,
                        original_type: str = "") -> Optional[tuple]:
    """Resize once and keep the copy in the database (it survives restarts and new versions).
    Returns (bytes, content type). When the photo is already that small, the WebP copy can come out
    bigger than the original: then the original itself is kept."""
    if original is None:
        original, original_type = await asyncio.to_thread(object_storage.get_object, path)
    small = await asyncio.to_thread(_resize_webp, original, width)
    if small is None:
        return None
    ctype = "image/webp"
    if len(small) >= len(original):
        small, ctype = original, original_type or "image/jpeg"
    await db.image_variants.update_one(
        {"path": path, "width": width},
        {"$set": {"path": path, "width": width, "data": small, "type": ctype, "created_at": now_utc().isoformat()}},
        upsert=True)
    return small, ctype


async def prepare_image_variants(paths: Optional[list] = None) -> int:
    """Make the PREPARED_WIDTHS copies of photos that do not have them yet (one photo at a time,
    so visitors are not slowed down). Without paths: every photo in file storage."""
    if paths is None:
        paths = [f["storage_path"] async for f in db.files.find(
            {"is_deleted": False, "content_type": {"$regex": "^image/"}}, {"_id": 0, "storage_path": 1, "content_type": 1})
            if _resizable(f.get("content_type") or "")]
    made = 0
    for path in paths:
        have = {v["width"] async for v in db.image_variants.find({"path": path}, {"_id": 0, "width": 1})}
        missing = [w for w in PREPARED_WIDTHS if w not in have]
        if not missing:
            continue
        try:
            original, original_type = await asyncio.to_thread(object_storage.get_object, path)
            for w in missing:
                await _make_variant(path, w, original, original_type)
                made += 1
        except Exception as e:
            logger.warning("Preparing photo copies failed for %s: %s", path, e)
    return made


@app.on_event("startup")
async def _prepare_images_on_start():
    async def run():
        await asyncio.sleep(20)  # let the site start first
        try:
            n = await prepare_image_variants()
            if n:
                logger.info("Prepared %d photo copies", n)
        except Exception as e:
            logger.warning("Preparing photo copies failed: %s", e)
    asyncio.create_task(run())


@api.get("/files/{path:path}")
async def serve_file(path: str, w: Optional[int] = None):
    ctype = _file_types.get(path)
    if ctype is None:
        rec = await db.files.find_one({"storage_path": path, "is_deleted": False}, {"_id": 0, "content_type": 1})
        if not rec:
            raise HTTPException(status_code=404, detail="File non trovato")
        ctype = _file_types[path] = rec.get("content_type") or ""
    headers = {"Cache-Control": "public, max-age=31536000, immutable"}
    if w and _resizable(ctype):
        width = next((x for x in IMAGE_WIDTHS if x >= w), IMAGE_WIDTHS[-1])
        key = (path, width)
        small = _resized_cache.get(key)
        if small is None:
            v = await db.image_variants.find_one({"path": path, "width": width}, {"_id": 0, "data": 1, "type": 1})
            small = (bytes(v["data"]), v.get("type") or "image/webp") if v and v.get("data") else None
        if small is None:
            try:
                small = await _make_variant(path, width)
            except Exception as e:
                logger.exception("File fetch failed: %s", e)
                raise HTTPException(status_code=502, detail="File temporaneamente non disponibile")
        if small is not None:
            _remember_variant(key, small)
            return Response(content=small[0], media_type=small[1], headers=headers)
    try:
        data, ct = await asyncio.to_thread(object_storage.get_object, path)
    except Exception as e:
        logger.exception("File fetch failed: %s", e)
        raise HTTPException(status_code=502, detail="File temporaneamente non disponibile")
    return Response(content=data, media_type=ctype or ct, headers=headers)


# ============================================================
# Guest question threads (guest <-> host conversation)
# ============================================================
class ThreadReplyIn(BaseModel):
    text: str


def _thread_view(d: dict) -> dict:
    thread = list(d.get("thread") or [])
    if not thread:
        thread = [{"from": "guest", "text": d.get("message", ""), "at": d.get("created_at")}]
        if d.get("answer"):
            thread.append({"from": "host", "text": d["answer"], "at": d.get("answered_at")})
    return {"id": d["id"], "name": d.get("name"), "status": d.get("status"),
            "created_at": d.get("created_at"), "thread": thread}


@api.get("/guest-questions/{qid}")
async def get_guest_thread(qid: str):
    d = await db.carmelo_guest_questions.find_one({"id": qid}, {"_id": 0})
    if not d:
        raise HTTPException(status_code=404, detail="Domanda non trovata")
    return _thread_view(d)


async def _append_reply(qid: str, who: str, text: str) -> dict:
    text = (text or "").strip()[:4000]
    if not text:
        raise HTTPException(status_code=400, detail="Messaggio vuoto")
    d = await db.carmelo_guest_questions.find_one({"id": qid}, {"_id": 0})
    if not d:
        raise HTTPException(status_code=404, detail="Domanda non trovata")
    thread = _thread_view(d)["thread"] + [{"from": who, "text": text, "at": now_utc().isoformat()}]
    update = {"thread": thread, "status": "answered" if who == "host" else "open"}
    if who == "host":
        update.update({"answer": text, "answered_at": now_utc().isoformat()})
    await db.carmelo_guest_questions.update_one({"id": qid}, {"$set": update})
    d.update(update)
    return _thread_view(d)


@api.post("/guest-questions/{qid}/reply")
async def guest_reply(qid: str, body: ThreadReplyIn, request: Request):
    rate_check(request, "question", QUESTION_MAX_PER_HOUR, 3600)
    view = await _append_reply(qid, "guest", body.text)
    asyncio.create_task(send_whatsapp_notification("new_request", f"Nuovo messaggio da {view.get('name')}: {body.text[:200]}"))
    return view


@api.post("/admin/guest-questions/{qid}/reply")
async def admin_reply(qid: str, body: ThreadReplyIn, _: str = Depends(get_current_admin)):
    return await _append_reply(qid, "host", body.text)


# ============================================================
# Mount router + CORS
# ============================================================
# House manual for guests (Info → "Manuale della casa"; admin → "Manuale ospiti")
from house_manual import build_router as _manual_router, owner_text  # noqa: E402
_manual = _manual_router(db, get_current_admin, guest_code_access, LlmChat, UserMessage, lambda: now_utc().isoformat())
api.include_router(_manual)

from route_matrix import build_router as _routes_router  # noqa: E402
_routes = _routes_router(db, get_current_admin, lambda: now_utc().isoformat())
api.include_router(_routes)
from guest_itineraries import build_router as _guest_itins_router  # noqa: E402
_guest_itins = _guest_itins_router(db, get_current_admin, guest_code_access, now_utc)
api.include_router(_guest_itins)


@app.on_event("startup")
async def _manual_on_start():
    _startup_tasks.append(asyncio.create_task(_manual.on_start()))
    _startup_tasks.append(asyncio.create_task(_routes.on_start()))
    _startup_tasks.append(asyncio.create_task(_guest_itins.on_start()))


_startup_tasks: list = []  # kept referenced so they are not dropped while waiting


app.include_router(api)

_cors_origins = [o.strip() for o in os.environ.get('CORS_ORIGINS', '*').split(',') if o.strip()]
app.add_middleware(
    CORSMiddleware,
    # The site calls the API from its own address, so no browser credentials are ever needed cross-site.
    # With "*" and credentials, Starlette echoed back any site's address: never combine the two.
    allow_credentials="*" not in _cors_origins,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), payment=()",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()


# Password gate + exported web app on the same origin (used when hosting on Render).
import site_hosting  # noqa: E402

site_hosting.setup(app, db)
