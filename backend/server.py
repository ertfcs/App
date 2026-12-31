from dotenv import load_dotenv
from pathlib import Path

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

import os
import uuid
import secrets
import logging
import string
import random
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
from urllib.parse import quote as urlquote
from fastapi import FastAPI, APIRouter, HTTPException, Depends, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse, FileResponse, Response
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field

from llm_client import LlmChat, UserMessage, TextDelta, StreamDone, ImageContent

# Carmelo IA helpers
from poi_tickets import apply_poi_tickets
from price_plan_2027 import apply_price_plan, apply_price_plan_v2, apply_price_plan_v3
from faq_drafts import apply_faq_drafts, apply_faq_fixes, apply_host_fixes
from poi_content import apply_beach_roles, apply_poi_changes, apply_poi_content, apply_poi_corrections, split_quattro_canti
import seo
import bathing
import price_watch
from carmelo_ai import (
    MODELS as CARMELO_MODELS,
    MODEL_LABELS as CARMELO_MODEL_LABELS,
    resolve_models as carmelo_resolve_models,
    build_system_prompt as carmelo_build_system_prompt,
    get_or_create_chat as carmelo_get_chat,
    clear_chat_cache as carmelo_clear_cache,
    extract_text_from_upload as carmelo_extract_text,
    sse_event as carmelo_sse,
    stream_chat_response as carmelo_stream_response,
)

from carmelo_content import (
    SUPPORTED_LANGS,
    DEFAULT_LANG,
    FAQ_CATEGORIES,
    FAQ_SEED_STUBS,
    slugify as content_slugify,
    get_text_for_lang,
    translate_faq as content_translate_faq,
    search_faqs as content_search_faqs,
)

from marketing_ai import (
    MODELS as MKT_MODELS,
    MODEL_LABELS as MKT_MODEL_LABELS,
    MODEL_BEST_FOR as MKT_MODEL_BEST_FOR,
    resolve_models as mkt_resolve_models,
    build_chat_system_prompt as mkt_build_chat_prompt,
    build_post_generator_prompt as mkt_build_post_prompt,
    build_audit_prompt as mkt_build_audit_prompt,
    build_calendar_prompt as mkt_build_calendar_prompt,
    get_or_create_chat as mkt_get_chat,
    clear_chat_cache as mkt_clear_cache,
    send_message as mkt_send_message,
    extract_json as mkt_extract_json,
)

from itinerary_pdf import build_itinerary_pdf
import poi_images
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
# Optional second account that sees only the marketing area (Marketing, Carmelo Crescita, Google Business,
# Reel). Set both on Render to enable it; the password lives only there, hashed here at startup.
MARKETING_USERNAME = os.environ.get('MARKETING_USERNAME', '').strip()
_MARKETING_PASSWORD = os.environ.get('MARKETING_PASSWORD', '')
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


def create_token(username: str, role: str = "admin") -> str:
    payload = {
        "sub": username,
        "role": role,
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


def _marketing_enabled() -> bool:
    return bool(MARKETING_USERNAME and _MARKETING_PASSWORD
                and MARKETING_USERNAME.lower() != ADMIN_USERNAME.lower())


_MARKETING_HASH = hash_password(_MARKETING_PASSWORD) if _marketing_enabled() else ""


def _token_payload(request: Request) -> dict:
    auth = request.headers.get("Authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else request.query_params.get("token")
    if not token:
        raise HTTPException(status_code=401, detail="Non autenticato")
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token scaduto")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Token non valido")


async def get_marketing_user(request: Request) -> str:
    """The admin, or the marketing account (only while it is enabled on Render). Used only by the marketing
    area: everything else keeps get_current_admin, which refuses the marketing account."""
    payload = _token_payload(request)
    sub = payload.get("sub")
    if sub == ADMIN_USERNAME:
        return sub
    if _marketing_enabled() and sub == MARKETING_USERNAME and payload.get("role") == "marketing":
        return sub
    raise HTTPException(status_code=401, detail="Non autorizzato")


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
    role: str = "admin"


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


class ItineraryIn(BaseModel):
    confirmation_code: str
    interests: Optional[str] = None
    travel_style: Optional[str] = None


class VerifyCodeIn(BaseModel):
    code: str


# Marketing assistant
class MarketingGenerateIn(BaseModel):
    platform: str               # instagram_post | instagram_story | instagram_reel | facebook_post | tiktok | x_twitter | pinterest | google_business | linkedin | youtube_short
    topic: str                  # free-form topic / brief
    tone: Optional[str] = None  # emozionale | autorevole | ironico | professionale | familiare | aspirational | promozionale
    languages: List[str] = ["it", "en", "es", "fr", "de"]
    custom_notes: Optional[str] = None


class MarketingImageIn(BaseModel):
    content_id: Optional[str] = None      # if set, the generated image is attached to this library item
    prompt: Optional[str] = None          # explicit custom prompt (overrides the rest)
    visual_concept: Optional[str] = None  # Carmelo's suggested visual
    topic: Optional[str] = None           # fallback brief
    platform: Optional[str] = None
    photo_id: Optional[str] = None        # gallery photo id used as REAL reference (location-accurate)
    reference_image: Optional[str] = None  # base64 data URL used as reference (alternative to photo_id)


class AttachPhotosIn(BaseModel):
    photo_ids: List[str] = []             # ids of gallery photos to attach to a marketing post


class MarketingStrategyIn(BaseModel):
    goal: Optional[str] = None            # es. "riempire settembre", "più prenotazioni dirette"


class VideoScriptIn(BaseModel):
    platform: Optional[str] = "tiktok"    # tiktok | instagram_reel | youtube_short | facebook_reel
    topic: str
    duration: Optional[int] = 20          # seconds
    languages: List[str] = ["it", "en"]
    tone: Optional[str] = None
    custom_notes: Optional[str] = None


class CalendarItemIn(BaseModel):
    title: str
    platform: Optional[str] = "tiktok"
    date: str                              # ISO date (YYYY-MM-DD)
    notes: Optional[str] = ""
    content_id: Optional[str] = None       # optional link to a library item
    status: Optional[str] = "planned"      # planned | done


class CalendarItemUpdate(BaseModel):
    title: Optional[str] = None
    platform: Optional[str] = None
    date: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = None


class GBPostIn(BaseModel):
    post_type: Optional[str] = "update"    # update | offer | event
    topic: str
    languages: List[str] = ["it", "en", "es", "fr", "de"]
    offer_details: Optional[str] = None
    custom_notes: Optional[str] = None


class GBDescriptionIn(BaseModel):
    languages: List[str] = ["it", "en", "es", "fr", "de"]
    focus: Optional[str] = None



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
    await db.reels.create_index("id", unique=True)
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
    if (_marketing_enabled() and body.username.strip().lower() == MARKETING_USERNAME.lower()):
        if not verify_password(body.password[:200], _MARKETING_HASH):
            rate_record(key)
            logger.warning("Failed marketing login from %s", client_ip(request))
            raise HTTPException(status_code=401, detail="Credenziali non valide")
        _hits.pop(key, None)
        return TokenOut(token=create_token(MARKETING_USERNAME, "marketing"), username=MARKETING_USERNAME,
                        role="marketing")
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
async def me(user: str = Depends(get_marketing_user)):
    return {"username": user, "role": "admin" if user == ADMIN_USERNAME else "marketing"}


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


# ============================================================
# AI Itinerary (locked by confirmation_code)
# ============================================================
@api.post("/ai/itinerary")
async def ai_itinerary(body: ItineraryIn, request: Request):
    rl_key = rate_check(request, "code", CODE_MAX_FAILS, 3600, record=False)
    code_clean = body.confirmation_code.strip().upper()[:40]
    acc = await guest_code_access(code_clean)
    booking = acc["booking"] if acc and acc["kind"] == "booking" else None
    guest_name = booking["guest_name"] if booking else "Ospite"
    nights = 0
    check_in = check_out = guests = None

    if booking:
        nights = (date.fromisoformat(booking["check_out"]) - date.fromisoformat(booking["check_in"])).days
        check_in = booking["check_in"]
        check_out = booking["check_out"]
        guests = booking["guests"]
    else:
        # Guest access code created by the host
        if not acc:
            rate_record(rl_key)
            raise HTTPException(
                status_code=403,
                detail="Codice di conferma non valido o scaduto. L'itinerario IA è disponibile solo dopo l'approvazione della prenotazione da parte dell'host oppure con un codice di accesso valido.",
            )
        nights = 3  # default suggestion
        check_in = "in arrivo"
        check_out = "in arrivo"
        guests = 2

    system_message = (
        "Sei un esperto concierge turistico siciliano. Crei itinerari di viaggio dettagliati, "
        "caldi e personalizzati per gli ospiti di una casa vacanze a Trappeto (PA), in Sicilia. "
        "Conosci a fondo la zona della costa nord-occidentale: Trappeto, Balestrate, Castellammare del Golfo, "
        "Scopello, Riserva dello Zingaro, San Vito Lo Capo, Erice, Segesta, Palermo, Monreale, Cefalù. "
        "Suggerisci spiagge, ristoranti tipici, percorsi naturalistici, esperienze culturali, mercati e tradizioni. "
        "Scrivi sempre in italiano, in tono ospitale e con una struttura chiara giorno per giorno usando markdown."
    )
    prompt = (
        f"Ospite: {guest_name}\n"
        f"Numero ospiti: {guests}\n"
        f"Soggiorno: dal {check_in} al {check_out} ({nights} notti)\n"
        f"Interessi: {body.interests or 'non specificati'}\n"
        f"Stile di viaggio: {body.travel_style or 'non specificato'}\n\n"
        f"Crea un itinerario completo giorno per giorno, con sezioni: 🌅 Mattina, ☀️ Pomeriggio, 🌙 Sera. "
        f"Includi consigli pratici (parcheggi, distanze in auto da Trappeto), ristoranti consigliati, "
        f"e un'esperienza speciale da non perdere. Concludi con una sezione 'Consigli del locale'."
    )

    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"itinerary-{code_clean}",
        system_message=system_message,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929")

    async def event_generator():
        try:
            async for ev in chat.stream_message(UserMessage(text=prompt)):
                if isinstance(ev, TextDelta):
                    # SSE format
                    chunk = ev.content.replace("\n", "\\n")
                    yield f"data: {chunk}\n\n"
                elif isinstance(ev, StreamDone):
                    yield "data: [DONE]\n\n"
                    break
        except Exception as e:
            logger.exception("AI itinerary error: %s", e)
            yield f"data: [ERROR] {str(e)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ============================================================
# Carmelo IA v2 — Chat multi-turno + Itinerari pro + Adattamento itinerari esterni
# ============================================================
class CarmeloChatIn(BaseModel):
    session_id: str
    message: str
    model: Optional[str] = "claude"  # claude | openai | gemini


class CarmeloItineraryIn(BaseModel):
    session_id: str
    days: int = 3            # 1-15
    format: str = "free"     # hourly | free
    travelers: Optional[str] = None    # es. "2 adulti + 1 bambino"
    interests: Optional[str] = None
    travel_style: Optional[str] = None
    arrival_date: Optional[str] = None  # YYYY-MM-DD
    notes: Optional[str] = None
    model: Optional[str] = "claude"
    confirmation_code: Optional[str] = None  # facoltativo


class CarmeloAdaptIn(BaseModel):
    session_id: str
    original_text: str       # itinerario incollato
    model: Optional[str] = "claude"
    notes: Optional[str] = None


async def _save_message(session_id: str, role: str, content: str, model: Optional[str] = None):
    await db.carmelo_messages.insert_one({
        "id": str(uuid.uuid4()),
        "session_id": session_id,
        "role": role,
        "content": content,
        "model": model,
        "created_at": now_utc().isoformat(),
    })


@api.get("/carmelo/models", dependencies=[Depends(get_current_admin)])
async def carmelo_list_models():
    """Elenco modelli disponibili per Carmelo."""
    return {
        "models": [
            {"key": k, "label": CARMELO_MODEL_LABELS[k]} for k in CARMELO_MODELS.keys()
        ]
    }


@api.get("/carmelo/messages/{session_id}", dependencies=[Depends(get_current_admin)])
async def carmelo_get_messages(session_id: str):
    """Ritorna lo storico messaggi (per la UI)."""
    cur = db.carmelo_messages.find(
        {"session_id": session_id}, {"_id": 0}
    ).sort("created_at", 1)
    return await cur.to_list(500)


@api.delete("/carmelo/messages/{session_id}", dependencies=[Depends(get_current_admin)])
async def carmelo_clear_messages(session_id: str):
    """Cancella lo storico e la cache in memoria."""
    await db.carmelo_messages.delete_many({"session_id": session_id})
    removed = carmelo_clear_cache(session_id)
    return {"ok": True, "cache_removed": removed}


@api.post("/carmelo/chat", dependencies=[Depends(get_current_admin)])
async def carmelo_chat(body: CarmeloChatIn):
    """Chat conversazionale multi-turno con Carmelo. Streaming SSE."""
    models = carmelo_resolve_models(body.model)
    model_key = models[0]
    if not body.message or not body.message.strip():
        raise HTTPException(status_code=400, detail="Messaggio vuoto")

    system_prompt = carmelo_build_system_prompt(mode="chat")
    chat = carmelo_get_chat(body.session_id, model_key, LLM_API_KEY, system_prompt)
    user_text = body.message.strip()

    # Save user message immediately
    await _save_message(body.session_id, "user", user_text, model_key)

    async def gen():
        full = ""
        try:
            async for ev in chat.stream_message(UserMessage(text=user_text)):
                if isinstance(ev, TextDelta):
                    full += ev.content
                    yield carmelo_sse(ev.content, "delta")
                elif isinstance(ev, StreamDone):
                    yield carmelo_sse("", "done")
                    break
        except Exception as e:
            logger.exception("Carmelo chat error: %s", e)
            yield carmelo_sse(str(e)[:300], "error")
        finally:
            if full.strip():
                await _save_message(body.session_id, "assistant", full, model_key)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@api.post("/carmelo/itinerary", dependencies=[Depends(get_current_admin)])
async def carmelo_itinerary(body: CarmeloItineraryIn):
    """Genera un itinerario completo. Streaming SSE."""
    days = max(1, min(15, int(body.days or 3)))
    fmt = body.format if body.format in ("hourly", "free") else "free"
    models = carmelo_resolve_models(body.model)
    model_key = models[0]

    # Personalizzazione dal profilo prenotazione (se code fornito)
    guest_info = ""
    if body.confirmation_code:
        b = await db.bookings.find_one(
            {"confirmation_code": body.confirmation_code.strip().upper(),
             "status": "approved"}, {"_id": 0}
        )
        if b:
            guest_info = (
                f"Nome ospite: {b.get('guest_name')}, soggiorno "
                f"{b.get('check_in')} → {b.get('check_out')}, {b.get('guests')} ospiti."
            )

    system_prompt = carmelo_build_system_prompt(
        mode="itinerary", days=days, format_style=fmt,
        extra=guest_info or None,
    )
    # Per gli itinerari usa una sessione "itin-<session>-<model>" così non interferisce con la chat
    itin_session = f"itin-{body.session_id}"
    chat = carmelo_get_chat(itin_session, model_key, LLM_API_KEY, system_prompt)

    # Limite token più generoso per evitare troncamenti a metà frase
    try:
        chat.with_params(max_tokens=4000)
    except Exception:
        pass

    fmt_label = "ORA-PER-ORA (con orari precisi)" if fmt == "hourly" else "LIBERO (senza orari rigidi)"
    profile = (
        f"- Viaggiatori: {body.travelers or 'non specificato'}\n"
        f"- Interessi: {body.interests or 'mix completo (cultura, mare, cibo, natura)'}\n"
        f"- Stile: {body.travel_style or 'equilibrato'}\n"
        f"- Data arrivo: {body.arrival_date or 'flessibile'}\n"
        f"- Note extra: {body.notes or 'nessuna'}\n"
    )

    # Messaggio utente riepilogativo (per la history/UI)
    summary_user = f"Genera un itinerario di {days} giorni (formato {fmt_label}).\n{profile}"
    await _save_message(itin_session, "user", summary_user, model_key)

    async def _stream_step(text: str):
        """Stream di un singolo step; ritorna il testo accumulato dello step."""
        acc = ""
        async for ev in chat.stream_message(UserMessage(text=text)):
            if isinstance(ev, TextDelta):
                acc += ev.content
                yield ("delta", ev.content)
            elif isinstance(ev, StreamDone):
                break
        yield ("acc", acc)

    async def gen():
        full = ""
        try:
            # 1) Introduzione breve
            intro_prompt = (
                f"Stai creando un itinerario di ESATTAMENTE {days} giorni in formato {fmt_label} "
                f"con questo profilo:\n{profile}\n"
                "Scrivi SOLO una breve introduzione di 2-3 righe (niente titolo '#'), calorosa e siciliana. "
                "NON scrivere ancora nessun giorno."
            )
            async for kind, chunk in _stream_step(intro_prompt):
                if kind == "delta":
                    full += chunk
                    yield carmelo_sse(chunk, "delta")

            # 2) Un giorno alla volta -> garantisce ESATTAMENTE N sezioni "## Giorno"
            for d in range(1, days + 1):
                full += "\n\n"
                yield carmelo_sse("\n\n", "delta")
                day_prompt = (
                    f"Ora scrivi ESCLUSIVAMENTE il Giorno {d} di {days}. "
                    f"Inizia con l'intestazione esatta '## Giorno {d} - <tema del giorno>' (usa proprio '## '). "
                    "Poi le tappe con sezioni ### 🌅 Mattina, ### ☀️ Pomeriggio, ### 🌙 Sera: nomi esatti dei luoghi, "
                    "prezzi indicativi, riduzioni, orari, e un ristorante consigliato col piatto tipico. "
                    "Completo ma conciso (max ~250 parole). "
                    f"NON scrivere altri giorni oltre al Giorno {d}, NON scrivere introduzioni o sezioni finali."
                )
                async for kind, chunk in _stream_step(day_prompt):
                    if kind == "delta":
                        full += chunk
                        yield carmelo_sse(chunk, "delta")

            # 3) Sezioni finali
            full += "\n\n"
            yield carmelo_sse("\n\n", "delta")
            final_prompt = (
                "Ora scrivi SOLO le sezioni finali dell'itinerario, senza ripetere i giorni:\n"
                "1) '## 🍝 Ristoranti consigliati' con 4-6 ristoranti del territorio (nome, zona, piatto tipico, prezzo indicativo).\n"
                "2) '## 💡 Consigli pratici' (parcheggi, ZTL, biglietti online, scarpe comode, orari migliori, stagionalità).\n"
                "3) '## 📞 Bisogno di aiuto?' con i contatti della casa vacanze Appartamento Matteo."
            )
            async for kind, chunk in _stream_step(final_prompt):
                if kind == "delta":
                    full += chunk
                    yield carmelo_sse(chunk, "delta")

            yield carmelo_sse("", "done")
        except Exception as e:
            logger.exception("Carmelo itinerary error: %s", e)
            yield carmelo_sse(str(e)[:300], "error")
        finally:
            if full.strip():
                await _save_message(itin_session, "assistant", full, model_key)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class ItineraryPdfIn(BaseModel):
    content: str
    title: Optional[str] = None
    days: Optional[int] = None


@api.post("/carmelo/itinerary/pdf", dependencies=[Depends(get_current_admin)])
async def carmelo_itinerary_pdf(body: ItineraryPdfIn):
    """Genera un PDF elegante dell'itinerario (logo + info Appartamento Matteo)."""
    text = (body.content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Contenuto itinerario vuoto")
    try:
        pdf_bytes = build_itinerary_pdf(text, title=body.title, days=body.days)
    except Exception as e:
        logger.exception("Itinerary PDF error: %s", e)
        raise HTTPException(status_code=500, detail=f"Errore generazione PDF: {e}")
    filename = "itinerario-appartamento-matteo.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ============================================================
# Itinerario SCHEMATICO (strutturato con immagini)
# ============================================================
class StructuredItineraryIn(BaseModel):
    session_id: str
    model: str = "claude"
    days: int = 3
    format: str = "free"
    travelers: Optional[str] = ""
    interests: Optional[str] = ""
    travel_style: Optional[str] = ""
    arrival_date: Optional[str] = None
    notes: Optional[str] = ""
    confirmation_code: Optional[str] = None


class StructuredPdfIn(BaseModel):
    itinerary: dict
    title: Optional[str] = None


def _norm(s: str) -> str:
    return "".join(ch for ch in (s or "").lower().strip() if ch.isalnum() or ch == " ").strip()


async def _enrich_structured(data: dict, days: int) -> dict:
    """Arricchisce l'itinerario strutturato con i dati dei POI e le immagini."""
    pois = await db.pois.find({}, {"_id": 0}).to_list(1000)
    by_name = {}
    for p in pois:
        by_name[_norm(p.get("name"))] = p

    def match_poi(name: str):
        key = _norm(name)
        if key in by_name:
            return by_name[key]
        # match parziale
        for k, p in by_name.items():
            if key and (key in k or k in key):
                return p
        return None

    def gmaps_from_latlng(lat, lng, name=None):
        if lat is None or lng is None:
            return ""
        if name:
            q = urlquote(name)
            return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}&query_place_id=&query_name={q}"
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"

    def gmaps_from_query(name: str, address: str = "", town: str = ""):
        """Fallback: costruisce un search Google Maps dal nome + eventuale via/città."""
        parts = [p for p in [name, address, town, "Sicilia"] if p]
        query = ", ".join(parts)
        return f"https://www.google.com/maps/search/?api=1&query={urlquote(query)}"

    days_list = data.get("days") or []
    # Garantisce ESATTAMENTE N giorni
    days_list = days_list[:days]

    # 1) Enrichment SINCRONO dei campi (dati POI) + raccolta job immagini
    all_stops = []
    for day in days_list:
        for stop in (day.get("stops") or []):
            name = stop.get("name") or ""
            poi = match_poi(name)
            if poi:
                town = poi.get("town") or ""
                prov = poi.get("province") or ""
                loc = town + (f" ({prov})" if prov else "")
                stop["location"] = stop.get("location") or loc or "Sicilia nord-occidentale"
                stop["hours"] = poi.get("hours") or stop.get("hours") or "Verifica orari sul sito ufficiale"
                stop["cost"] = poi.get("price") or stop.get("cost") or "Ingresso indicativo — verifica"
                stop["duration"] = poi.get("duration") or stop.get("duration") or "1–2 ore"
                stop["category"] = poi.get("category") or "art"
                if not stop.get("description"):
                    stop["description"] = poi.get("description") or ""
                # Address (via) — se il POI non ce l'ha, lascia quello che ha proposto l'AI
                stop["address"] = stop.get("address") or ""
                # lat/lng dal POI (per mini-mappa e riordino nearest-neighbor)
                if poi.get("lat") is not None and poi.get("lng") is not None:
                    stop["lat"] = poi.get("lat")
                    stop["lng"] = poi.get("lng")
                # Google Maps URL: POI se disponibile, altrimenti genera da lat/lng
                stop["maps_url"] = poi.get("maps_url") or gmaps_from_latlng(poi.get("lat"), poi.get("lng"), poi.get("name")) or stop.get("maps_url") or ""
                # Ticket URL: POI se disponibile, altrimenti l'AI può averlo aggiunto
                stop["ticket_url"] = poi.get("ticket_url") or stop.get("ticket_url") or ""
                stop["_poi"] = poi
            else:
                stop.setdefault("location", "Sicilia nord-occidentale")
                stop.setdefault("hours", "Verifica orari sul sito ufficiale")
                stop.setdefault("cost", "Ingresso indicativo — verifica")
                stop.setdefault("duration", "1–2 ore")
                stop.setdefault("address", "")
                # Fallback maps_url anche per tappe non-catalogo (search query)
                if not stop.get("maps_url"):
                    stop["maps_url"] = gmaps_from_query(stop.get("name") or "", stop.get("address") or "", stop.get("location") or "")
                stop.setdefault("ticket_url", "")
                stop["category"] = stop.get("category") or "art"
                stop["_poi"] = None
            all_stops.append(stop)

    # 1.b) Riordino intelligente delle tappe per giorno (nearest-neighbor)
    # Mantiene la prima tappa come "punto di partenza" e riordina le successive per prossimità
    # (percorso pedonale/logico: A più vicino a B, B più vicino a C, ecc.)
    import math

    def _haversine_km(a_lat, a_lng, b_lat, b_lng):
        R = 6371.0
        p1 = math.radians(a_lat); p2 = math.radians(b_lat)
        dp = math.radians(b_lat - a_lat); dl = math.radians(b_lng - a_lng)
        h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * R * math.asin(math.sqrt(h))

    for day in days_list:
        stops = day.get("stops") or []
        if len(stops) < 3:
            continue  # nessun riordino necessario per 0/1/2 tappe
        geo = [s for s in stops if isinstance(s.get("lat"), (int, float)) and isinstance(s.get("lng"), (int, float))]
        no_geo = [s for s in stops if s not in geo]
        if len(geo) < 3:
            continue
        # Nearest-neighbor: parti dalla prima tappa scelta dall'AI (di solito è la "mattina")
        ordered = [geo[0]]
        remaining = geo[1:]
        while remaining:
            last = ordered[-1]
            nxt = min(remaining, key=lambda s: _haversine_km(last["lat"], last["lng"], s["lat"], s["lng"]))
            ordered.append(nxt)
            remaining.remove(nxt)
        # Ri-etichetta i time slot (Mattina/Pomeriggio/Sera) in base al nuovo ordine
        slots = ["Mattina", "Pomeriggio", "Sera"]
        for i, s in enumerate(ordered):
            if i < len(slots):
                # aggiorna solo se il campo esiste già (rispetta l'AI se ha usato altro)
                if s.get("time"):
                    s["time"] = slots[i]
        # ricompone: tappe geolocalizzate riordinate + eventuali senza coordinate in fondo
        day["stops"] = ordered + no_geo

    # 2) Risoluzione immagini in PARALLELO (dedup per chiave POI/nome)
    sem = asyncio.Semaphore(8)
    cache_updates = {}

    async with httpx.AsyncClient() as client:
        async def resolve_for(idx, stop):
            poi = stop.get("_poi")
            name = (poi.get("name") if poi else stop.get("name")) or ""
            category = (poi.get("category") if poi else stop.get("category")) or "art"
            existing = poi.get("image_url") if poi else None
            async with sem:
                img = await poi_images.resolve_image(client, name, category, existing=existing, seed=idx)
            stop["image"] = img
            if poi and img and not existing and img != poi_images.DEFAULT_IMAGE and "unsplash" not in img:
                cache_updates[poi.get("id")] = img

        await asyncio.gather(*[resolve_for(i, s) for i, s in enumerate(all_stops)])

    # 3) Cache immagini sui POI (best effort)
    for pid, img in cache_updates.items():
        try:
            await db.pois.update_one({"id": pid}, {"$set": {"image_url": img}})
        except Exception:
            pass

    # pulizia campo interno
    for stop in all_stops:
        stop.pop("_poi", None)

    data["days"] = days_list
    return data


def _fresh_chat(session_id: str, model_key: str, system_prompt: str, max_tokens: int = 3000):
    provider, model_name = CARMELO_MODELS[model_key]
    chat = LlmChat(api_key=LLM_API_KEY, session_id=session_id,
                   system_message=system_prompt).with_model(provider, model_name)
    try:
        chat.with_params(max_tokens=max_tokens)
    except Exception:
        pass
    return chat


@api.post("/carmelo/itinerary/structured", dependencies=[Depends(get_current_admin)])
async def carmelo_itinerary_structured(body: StructuredItineraryIn):
    """Genera un itinerario SCHEMATICO strutturato (JSON) con immagini per ogni attrazione.
    Strategia scalabile: 1 call 'outline' veloce + espansione dei giorni IN PARALLELO."""
    days = max(1, min(15, int(body.days or 3)))
    model_key = carmelo_resolve_models(body.model)[0]

    pois = await db.pois.find({}, {"_id": 0}).to_list(1000)
    catalog_lines = []
    for p in pois:
        loc = (p.get("town") or "")
        if p.get("province"):
            loc += f" ({p['province']})"
        desc = (p.get("description") or "").strip()
        catalog_lines.append(f"- {p.get('name')} [{p.get('category')}, {loc}]")
    catalog = "\n".join(catalog_lines)

    system_prompt = carmelo_build_system_prompt(mode="itinerary", days=days, format_style=body.format)
    session = f"struct-{body.session_id}"

    profile = (
        f"- Viaggiatori: {body.travelers or 'non specificato'}\n"
        f"- Interessi: {body.interests or 'mix (cultura, mare, natura, cibo)'}\n"
        f"- Stile: {body.travel_style or 'equilibrato'}\n"
        f"- Data arrivo: {body.arrival_date or 'flessibile'}\n"
        f"- Note: {body.notes or 'nessuna'}\n"
    )

    # ---- STEP 1: OUTLINE (veloce) ----
    outline_prompt = (
        f"Costruisci lo SCHEMA di un itinerario di ESATTAMENTE {days} giorni intorno a Trappeto (Sicilia NO).\n"
        f"Profilo ospite:\n{profile}\n"
        "SELEZIONA le tappe SOLO da questo catalogo (usa i NOMI ESATTI):\n"
        f"{catalog}\n\n"
        "Rispondi SOLO con JSON valido:\n"
        "{\n"
        '  "title": "titolo accattivante",\n'
        '  "intro": "2-3 righe di introduzione calorosa",\n'
        '  "restaurants": [{"name":"","area":"","dish":"piatto tipico","price":"prezzo indicativo"}],\n'
        '  "tips": ["consiglio 1","consiglio 2","consiglio 3"],\n'
        '  "days": [{"day":1,"theme":"tema del giorno","stops":["Nome esatto 1","Nome esatto 2","Nome esatto 3"]}]\n'
        "}\n\n"
        f"REGOLE: 'days' deve avere ESATTAMENTE {days} oggetti (day 1..{days}). Ogni giorno 2-3 tappe vicine "
        "geograficamente. Usa SOLO nomi del catalogo. In 'stops' metti SOLO i nomi (stringhe)."
    )

    try:
        outline_chat = _fresh_chat(f"{session}-outline", model_key, system_prompt, max_tokens=2500)
        raw = await mkt_send_message(outline_chat, outline_prompt)
        outline = mkt_extract_json(raw)
        if not outline or not isinstance(outline.get("days"), list):
            raise HTTPException(status_code=502, detail="Risposta AI non valida")

        odays = outline["days"][:days]
        # normalizza stops in liste di nomi
        for od in odays:
            stops = od.get("stops") or []
            names = []
            for s in stops:
                if isinstance(s, str):
                    names.append(s)
                elif isinstance(s, dict) and s.get("name"):
                    names.append(s["name"])
            od["_names"] = names[:4]

        # ---- STEP 2: espansione giorni IN PARALLELO ----
        sem = asyncio.Semaphore(4)

        async def expand_day(od):
            day_n = od.get("day")
            theme = od.get("theme") or ""
            names = od.get("_names") or []
            if not names:
                return {"day": day_n, "theme": theme, "stops": []}
            prompt = (
                f"Giorno {day_n} — tema: \"{theme}\". Espandi QUESTE tappe (usa ESATTAMENTE questi nomi, "
                f"stesso ordine geografico sensato): {names}.\n"
                "Rispondi SOLO con JSON: {\"stops\":[{\"name\":\"\",\"time\":\"Mattina|Pomeriggio|Sera\","
                "\"description\":\"conciso, max 40 parole, perché vale la visita + eventuale nota ZTL/parcheggio se rilevante\","
                "\"address\":\"via/piazza precisa se la conosci (es. Piazza del Duomo, Palermo)\","
                "\"hours\":\"orari indicativi\",\"cost\":\"costo biglietto indicativo e conciso (es. \\u20ac7, rid. \\u20ac5; o Gratis)\","
                "\"duration\":\"durata visita (es. 1-2 ore)\","
                "\"ticket_url\":\"URL ufficiale per acquistare biglietti se esiste (es. https://... del sito ufficiale, di Coopculture, TicketOne, del comune, ecc.). Stringa vuota se non esiste un canale ufficiale.\"}]}\n"
                "Usa la tua conoscenza reale (valori INDICATIVI). Per ticket_url NON inventare URL: se non conosci il sito ufficiale, lascia stringa vuota. "
                "NON aggiungere il campo location né maps_url (li aggiungo io)."
            )
            async with sem:
                try:
                    dchat = _fresh_chat(f"{session}-d{day_n}", model_key, system_prompt, max_tokens=1800)
                    dr = await mkt_send_message(dchat, prompt)
                    dj = mkt_extract_json(dr) or {}
                    stops = dj.get("stops") if isinstance(dj.get("stops"), list) else None
                except Exception as e:
                    logger.warning("expand day %s failed: %s", day_n, e)
                    stops = None
            if not stops:
                stops = [{"name": n, "time": "", "description": ""} for n in names]
            return {"day": day_n, "theme": theme, "stops": stops}

        expanded = await asyncio.gather(*[expand_day(od) for od in odays])
        expanded.sort(key=lambda d: d.get("day") or 0)

        data = {
            "title": outline.get("title") or f"Itinerario di {days} giorni in Sicilia",
            "intro": outline.get("intro") or "",
            "restaurants": outline.get("restaurants") or [],
            "tips": outline.get("tips") or [],
            "days": expanded,
        }

        data = await _enrich_structured(data, days)
        data["days_count"] = len(data.get("days") or [])

        await _save_message(session, "assistant", json.dumps(data)[:12000], model_key)
        return data
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Structured itinerary error: %s", e)
        raise HTTPException(status_code=500, detail=str(e)[:300])


# ---- Chat-driven itinerary patch ----
class ItineraryPatchIn(BaseModel):
    session_id: str
    model: str = "claude"
    itinerary: dict
    message: str
    history: Optional[List[dict]] = None  # [{role, content}, ...]


def _prune_for_prompt(itin: dict) -> dict:
    """Rimuove i data URL delle immagini (base64) prima di inviare al modello."""
    if not isinstance(itin, dict):
        return {}
    slim = {
        "title": itin.get("title") or "",
        "intro": itin.get("intro") or "",
        "restaurants": itin.get("restaurants") or [],
        "tips": itin.get("tips") or [],
        "days": [],
    }
    for d in (itin.get("days") or []):
        stops = []
        for s in (d.get("stops") or []):
            s_copy = {k: v for k, v in s.items() if k != "image" or (isinstance(v, str) and not v.startswith("data:"))}
            # se image è data URL, indica che c'è ma non passarla al modello
            if isinstance(s.get("image"), str) and s["image"].startswith("data:"):
                s_copy["image"] = "<uploaded>"
            stops.append(s_copy)
        slim["days"].append({
            "day": d.get("day"),
            "theme": d.get("theme") or "",
            "stops": stops,
        })
    return slim


@api.post("/carmelo/itinerary/patch", dependencies=[Depends(get_current_admin)])
async def carmelo_itinerary_patch(body: ItineraryPatchIn):
    """Modifica un itinerario esistente in base a una richiesta in linguaggio naturale.

    Il modello riceve l'itinerario attuale + la richiesta dell'utente e restituisce:
    - itinerary: la NUOVA versione completa dell'itinerario
    - reply: una breve frase conversazionale che descrive la modifica
    """
    if not body.message or not body.message.strip():
        raise HTTPException(status_code=400, detail="Messaggio vuoto")
    if not body.itinerary or not isinstance(body.itinerary, dict):
        raise HTTPException(status_code=400, detail="Itinerario mancante")

    model_key = carmelo_resolve_models(body.model)[0]
    session = f"patch-{body.session_id}"

    slim = _prune_for_prompt(body.itinerary)

    history_txt = ""
    if body.history:
        last = body.history[-6:]  # ultimi 6 turni
        for m in last:
            r = "Utente" if m.get("role") == "user" else "Carmelo"
            c = (m.get("content") or "").strip()[:400]
            if c:
                history_txt += f"{r}: {c}\n"

    system = (
        "Sei Carmelo, un concierge digitale esperto della Sicilia nord-occidentale (Palermo/Trapani). "
        "Modifichi un itinerario JSON esistente in base alle richieste dell'utente. "
        "Puoi: cambiare foto (imposta 'image' a un URL affidabile), aggiungere/rimuovere/riordinare tappe e giorni, "
        "aggiornare qualsiasi campo (name, description, address, hours, cost, duration, ticket_url, maps_url, time), "
        "aggiungere info su ZTL, parcheggi, orari speciali, sconti, note pratiche nella 'description', "
        "aggiungere link ufficiali per i biglietti (ticket_url) e Google Maps (maps_url). "
        "REGOLE FONDAMENTALI:\n"
        "1) Ritorna SOLO JSON valido (nessun testo prima/dopo).\n"
        "2) L'oggetto deve avere questa forma: { \"itinerary\": {...}, \"reply\": \"breve frase in italiano che descrive le modifiche fatte\" }\n"
        "3) In 'itinerary' preserva TUTTI i campi esistenti e modifica SOLO ciò che l'utente chiede.\n"
        "4) Non toccare le foto già presenti (image) a meno che non venga chiesto esplicitamente.\n"
        "5) Se l'utente chiede una modifica ambigua, fai la migliore interpretazione e spiega in 'reply'.\n"
        "6) Se aggiungi una tappa nuova: inserisci name, time, description, address, hours, cost, duration, "
        "ticket_url (se conosci il sito ufficiale, altrimenti \"\"), maps_url (URL google maps con la query del luogo).\n"
        "7) NON inventare ticket_url o maps_url se non sei sicuro: usa stringa vuota.\n"
        "8) 'reply' deve essere breve (max 200 caratteri), in italiano, tono cordiale."
    )

    prompt = (
        (f"CONTESTO CONVERSAZIONE PRECEDENTE:\n{history_txt}\n" if history_txt else "")
        + "ITINERARIO ATTUALE (JSON):\n"
        + json.dumps(slim, ensure_ascii=False)
        + "\n\nRICHIESTA UTENTE:\n"
        + body.message.strip()
        + "\n\nRispondi SOLO con l'oggetto JSON { itinerary, reply } come descritto."
    )

    try:
        chat = _fresh_chat(session, model_key, system, max_tokens=5000)
        raw = await mkt_send_message(chat, prompt)
        parsed = mkt_extract_json(raw)
        if not parsed or not isinstance(parsed, dict) or not parsed.get("itinerary"):
            raise HTTPException(status_code=502, detail="Risposta AI non valida — riprova con una richiesta più specifica")

        new_itin = parsed["itinerary"]
        reply = (parsed.get("reply") or "").strip()[:300] or "Fatto."

        # Post-processing: preserva immagini utente e arricchisce le tappe nuove
        try:
            orig_days = body.itinerary.get("days") or []
            new_days = new_itin.get("days") or []

            # Set di (dayIdx, name.lower()) delle tappe originali per identificare le nuove
            orig_stop_names = set()
            for i, od in enumerate(orig_days):
                for os_ in (od.get("stops") or []):
                    n = (os_.get("name") or "").strip().lower()
                    if n:
                        orig_stop_names.add((i, n))

            # Carica POI e prepara matcher (solo se ci sono nuove tappe potenziali)
            pois_cache = None

            def match_poi(name_txt: str, pois_list):
                key = _norm(name_txt)
                by_name = {_norm(p.get("name")): p for p in pois_list}
                if key in by_name:
                    return by_name[key]
                for k, p in by_name.items():
                    if key and (key in k or k in key):
                        return p
                return None

            def gmaps_from_query(name_txt: str, address: str = "", town: str = ""):
                parts = [p for p in [name_txt, address, town, "Sicilia"] if p]
                query = ", ".join(parts)
                return f"https://www.google.com/maps/search/?api=1&query={urlquote(query)}"

            # Raccolta tappe nuove/senza immagine da arricchire
            new_stops_to_enrich = []
            for i, day in enumerate(new_days):
                orig_day = orig_days[i] if i < len(orig_days) else {}
                orig_stops = orig_day.get("stops") or []
                for j, stop in enumerate(day.get("stops") or []):
                    stop_name_lc = (stop.get("name") or "").strip().lower()

                    # Preserva image se il modello l'ha "dimenticata"
                    if isinstance(stop.get("image"), str) and stop["image"].strip() in ("<uploaded>", ""):
                        orig_stop = orig_stops[j] if j < len(orig_stops) else None
                        if orig_stop and orig_stop.get("image") and (orig_stop.get("name") or "").strip().lower() == stop_name_lc:
                            stop["image"] = orig_stop["image"]

                    # Tappa nuova? (nome non presente in nessun giorno originale con stesso indice)
                    is_new = (i, stop_name_lc) not in orig_stop_names

                    if is_new:
                        # Match con POI catalogo per arricchimento sincrono
                        if pois_cache is None:
                            pois_cache = await db.pois.find({}, {"_id": 0}).to_list(1000)
                        poi = match_poi(stop.get("name") or "", pois_cache) if pois_cache else None
                        if poi:
                            town = poi.get("town") or ""
                            prov = poi.get("province") or ""
                            loc = town + (f" ({prov})" if prov else "")
                            if not stop.get("location"): stop["location"] = loc or "Sicilia nord-occidentale"
                            if not stop.get("hours"): stop["hours"] = poi.get("hours") or "Verifica orari sul sito ufficiale"
                            if not stop.get("cost"): stop["cost"] = poi.get("price") or "Ingresso indicativo — verifica"
                            if not stop.get("duration"): stop["duration"] = poi.get("duration") or "1–2 ore"
                            if not stop.get("description"): stop["description"] = poi.get("description") or ""
                            if not stop.get("ticket_url"): stop["ticket_url"] = poi.get("ticket_url") or ""
                            if not stop.get("maps_url"):
                                if poi.get("maps_url"):
                                    stop["maps_url"] = poi["maps_url"]
                                elif poi.get("lat") is not None and poi.get("lng") is not None:
                                    stop["maps_url"] = f"https://www.google.com/maps/search/?api=1&query={poi.get('lat')},{poi.get('lng')}"
                            stop["category"] = poi.get("category") or stop.get("category") or "art"
                            # Se non ha ancora un'immagine, marca per arricchimento
                            if not stop.get("image"):
                                new_stops_to_enrich.append((stop, poi))
                        else:
                            # Default fallback per campi mancanti
                            stop.setdefault("hours", "Verifica orari sul sito ufficiale")
                            stop.setdefault("cost", "Ingresso indicativo — verifica")
                            stop.setdefault("duration", "1–2 ore")
                            stop.setdefault("category", "art")
                            if not stop.get("image"):
                                new_stops_to_enrich.append((stop, None))

                    # Auto-genera maps_url se ancora mancante
                    if not (stop.get("maps_url") or "").strip():
                        stop["maps_url"] = gmaps_from_query(stop.get("name") or "", stop.get("address") or "", stop.get("location") or "")

            # Enrichment immagini in parallelo per le tappe nuove
            if new_stops_to_enrich:
                sem = asyncio.Semaphore(4)
                async with httpx.AsyncClient() as http_client:
                    async def resolve_image_for(stop, poi):
                        name = (poi.get("name") if poi else stop.get("name")) or ""
                        category = (poi.get("category") if poi else stop.get("category")) or "art"
                        existing = poi.get("image_url") if poi else None
                        async with sem:
                            try:
                                img = await poi_images.resolve_image(http_client, name, category, existing=existing, seed=0)
                                stop["image"] = img or ""
                            except Exception as e:
                                logger.warning("resolve image failed for %s: %s", name, e)
                    await asyncio.gather(*[resolve_image_for(s, p) for s, p in new_stops_to_enrich])
        except Exception as e:
            logger.warning("patch post-processing error: %s", e)

        # Aggiorna days_count
        new_itin["days_count"] = len(new_itin.get("days") or [])

        await _save_message(session, "user", body.message.strip()[:2000], model_key)
        await _save_message(session, "assistant", reply[:1000], model_key)

        return {"itinerary": new_itin, "reply": reply}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Itinerary patch error: %s", e)
        raise HTTPException(status_code=500, detail=str(e)[:300])




@api.post("/carmelo/itinerary/structured/pdf", dependencies=[Depends(get_current_admin)])
async def carmelo_itinerary_structured_pdf(body: StructuredPdfIn):
    """PDF schematico dall'itinerario strutturato (con immagini)."""
    itin = body.itinerary or {}
    if not itin.get("days"):
        raise HTTPException(status_code=400, detail="Itinerario vuoto")
    try:
        from itinerary_pdf import build_structured_pdf
        pdf_bytes = build_structured_pdf(itin, title=body.title)
    except Exception as e:
        logger.exception("Structured PDF error: %s", e)
        raise HTTPException(status_code=500, detail=f"Errore PDF: {e}")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="itinerario-appartamento-matteo.pdf"'},
    )




@api.post("/carmelo/adapt-itinerary", dependencies=[Depends(get_current_admin)])
async def carmelo_adapt_itinerary(body: CarmeloAdaptIn):
    """Adatta un itinerario esterno (testo già estratto), arricchendolo coi contatti e info locali."""
    text = (body.original_text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Itinerario originale vuoto")
    if len(text) > 60000:
        text = text[:60000]

    model_key = carmelo_resolve_models(body.model)[0]
    system_prompt = carmelo_build_system_prompt(mode="adapt", extra=body.notes)
    adapt_session = f"adapt-{body.session_id}"
    chat = carmelo_get_chat(adapt_session, model_key, LLM_API_KEY, system_prompt)

    user_prompt = (
        "Ecco l'itinerario originale dell'ospite. Adattalo arricchendolo con prezzi indicativi, "
        "orari, riduzioni, ristoranti, distanze da Trappeto e i contatti della casa vacanze.\n\n"
        "=== INIZIO ITINERARIO ORIGINALE ===\n"
        f"{text}\n"
        "=== FINE ITINERARIO ORIGINALE ==="
    )

    await _save_message(adapt_session, "user", "[ITINERARIO ESTERNO CARICATO]", model_key)

    async def gen():
        full = ""
        try:
            async for ev in chat.stream_message(UserMessage(text=user_prompt)):
                if isinstance(ev, TextDelta):
                    full += ev.content
                    yield carmelo_sse(ev.content, "delta")
                elif isinstance(ev, StreamDone):
                    yield carmelo_sse("", "done")
                    break
        except Exception as e:
            logger.exception("Carmelo adapt error: %s", e)
            yield carmelo_sse(str(e)[:300], "error")
        finally:
            if full.strip():
                await _save_message(adapt_session, "assistant", full, model_key)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@api.post("/carmelo/extract-file", dependencies=[Depends(get_current_admin)])
async def carmelo_extract_file(file: UploadFile = File(...)):
    """Estrae testo da un file PDF/DOCX/TXT caricato. Ritorna { text }."""
    if not file or not file.filename:
        raise HTTPException(status_code=400, detail="Nessun file ricevuto")
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File troppo grande (max 10 MB)")
    try:
        text = carmelo_extract_text(file.filename, content)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not text or not text.strip():
        raise HTTPException(status_code=400, detail="Impossibile estrarre testo dal file")
    return {"filename": file.filename, "text": text[:60000], "chars": len(text)}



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
        return {"ok": True, "deduped": True}

    ip = (request.client.host if request.client else "") or ""
    ua = request.headers.get("user-agent", "")[:300]
    await db.visits.insert_one({
        "id": str(uuid.uuid4()),
        "session_id": sid,
        "day": today,
        "path": body.path,
        "referrer": body.referrer,
        "ip": ip,
        "ua": ua,
        "created_at": now_utc().isoformat(),
    })
    return {"ok": True, "deduped": False}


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
# Marketing Assistant ("Carmelo") — Claude Sonnet 4.5
# ============================================================
PLATFORM_SPECS = {
    "instagram_post": {
        "label": "Instagram Post (feed)",
        "schema": "{ caption: stringa 150-2200 caratteri con emoji moderate e 1-2 paragrafi, hashtags: array di 15-20 hashtag mirati senza # iniziale, cta: chiamata all'azione breve }",
        "guidelines": "Hook nelle prime 2 righe (prima del 'Altro...'). Storytelling caldo, autentico. Hashtag mix tra ad alto traffico e di nicchia (Trappeto, Sicilia, casavacanza)."
    },
    "instagram_story": {
        "label": "Instagram Story",
        "schema": "{ caption: stringa max 100 caratteri, sticker_idea: suggerimento sticker/poll/question, cta: invito ad azione (swipe up / DM) }",
        "guidelines": "Testo brevissimo da leggere in 2 secondi. Una sola domanda o una sola informazione forte."
    },
    "instagram_reel": {
        "label": "Instagram Reel",
        "schema": "{ hook: prima frase di 3 secondi che blocca lo scroll, script: scaletta scena-per-scena 15-30 secondi, audio_idea: tipologia di audio/musica trending da usare, caption: didascalia 100-200 caratteri, hashtags: array di 10-15 hashtag, cta: invito }",
        "guidelines": "Hook spara-in-faccia tipo 'Non vai in Sicilia per questo motivo' o 'Il borgo che nessuno conosce'. Scene da 2-3 secondi ciascuna."
    },
    "facebook_post": {
        "label": "Facebook Post",
        "schema": "{ caption: testo 100-400 parole, narrazione più lunga e personale, cta: invito (link, prenotazione, commento) }",
        "guidelines": "Pubblico più maturo, storytelling più disteso, racconti di esperienza. Niente hashtag pesanti."
    },
    "tiktok": {
        "label": "TikTok",
        "schema": "{ hook: 3-secondi hook potentissimo, script: scaletta 15-60 secondi, audio_idea: trend audio o tipologia consigliata, caption: max 150 caratteri con 3-5 hashtag inline, hashtags: array 3-5 hashtag aggiuntivi }",
        "guidelines": "Tono più giovane e diretto. Hook polarizzante o sorprendente. Sfrutta trend audio attuali in modo intelligente."
    },
    "x_twitter": {
        "label": "X / Twitter",
        "schema": "{ post: tweet singolo max 280 caratteri OPPURE thread come array di tweet, hashtags: array max 3 hashtag mirati, cta: invito }",
        "guidelines": "Voce sintetica e brillante. Niente fluff. Se il topic è ricco, proponi un thread (3-5 tweet)."
    },
    "pinterest": {
        "label": "Pinterest Pin",
        "schema": "{ title: titolo 40-100 caratteri ottimizzato per ricerca, description: descrizione 200-500 caratteri con keyword SEO, board_suggestion: nome bacheca consigliato, hashtags: array 4-8 hashtag }",
        "guidelines": "Pinterest è un motore di ricerca: usa keyword esplicite ('case vacanza Trappeto Sicilia', 'cosa fare a Castellammare'). Titolo molto specifico."
    },
    "google_business": {
        "label": "Google Business Profile Post",
        "schema": "{ title: titolo 60 caratteri max, body: corpo 100-300 caratteri, cta_button: uno tra ['Prenota','Scopri di più','Chiama','Visita sito'], event_dates: solo se l'argomento è un evento temporale (formato YYYY-MM-DD start/end, altrimenti null) }",
        "guidelines": "Tono informativo e locale. Keyword di local SEO ('Trappeto', 'Palermo', 'casa vacanza'). Niente emoji. CTA chiara."
    },
    "linkedin": {
        "label": "LinkedIn",
        "schema": "{ caption: testo 1000-2500 caratteri in tono professionale e narrativo, hashtags: array 3-5 hashtag professionali, cta: invito connessione/messaggio }",
        "guidelines": "Storytelling imprenditoriale: dietro le quinte, scelte di hosting, sostenibilità, valori. Niente vendita aggressiva."
    },
    "youtube_short": {
        "label": "YouTube Short",
        "schema": "{ title: titolo 60-100 caratteri SEO-friendly, hook: prima frase 3 secondi, script: scaletta 30-60 secondi, description: descrizione 200-500 caratteri con timestamp e link, hashtags: array 3-5 hashtag, cta: invito iscrizione/visita sito }",
        "guidelines": "Title SEO con keyword. Hook visuale potente. Description con link al sito e keyword."
    },
}

PROPERTY_PROFILE = {
    "name": "Appartamento Matteo",
    "address": "Via Gioacchino Rossini, 40, Trappeto (PA), Sicilia",
    "location": "Trappeto (PA), costa nord-occidentale della Sicilia, golfo di Castellammare",
    "cir": "19082074C252260",
    "cin": "IT082074C2NA6HPQMB",
    "phones": ["3881611514", "3513028126"],
    "email": "accetta562@gmail.com",
    "booking_url": "https://www.booking.com/hotel/it/appartamento-matteo-trappeto.it.html",
}


def _group_date_ranges(dates_iso: List[str], price_map: Optional[dict] = None) -> List[dict]:
    """Group sorted consecutive ISO dates into inclusive ranges with optional price range."""
    ranges: List[dict] = []
    if not dates_iso:
        return ranges
    start = prev = date.fromisoformat(dates_iso[0])
    prices = [price_map[dates_iso[0]]] if price_map else []

    def _close(s, e, ps):
        r = {"from": s.isoformat(), "to": e.isoformat(), "nights": (e - s).days + 1}
        if ps:
            r["price_min"] = round(min(ps), 2)
            r["price_max"] = round(max(ps), 2)
        return r

    for d_iso in dates_iso[1:]:
        d = date.fromisoformat(d_iso)
        if (d - prev).days == 1:
            prev = d
            if price_map:
                prices.append(price_map[d_iso])
        else:
            ranges.append(_close(start, prev, prices))
            start = prev = d
            prices = [price_map[d_iso]] if price_map else []
    ranges.append(_close(start, prev, prices))
    return ranges


SEASON_START_MONTH = 5   # maggio
SEASON_END_MONTH = 10    # ottobre


async def get_availability_summary() -> dict:
    """Compute the apartment availability for Carmelo. The apartment is open SEASONALLY
    (May -> October). Available = every season day from today onwards (this year + next year)
    that is NOT already booked. Prices come from per-date overrides when present, else the
    base price. Returns available ranges + future booked ranges."""
    today = now_utc().date()
    blocked = await get_blocked_dates()  # set of iso strings (approved bookings)

    fees = await db.settings.find_one({"_id": "fees"}, {"_id": 0}) or {}
    base_price = float(fees.get("base_price_per_night", 80.0))

    rows = await db.price_overrides.find({}, {"_id": 0}).to_list(5000)
    price_map: dict = {
        r["date"]: r["price"]
        for r in rows
        if r.get("date") and r.get("price") is not None
    }

    # Build the open-season day list: current year + next year, months 5..10, from today on.
    years = [today.year, today.year + 1]
    available_dates: List[str] = []
    for y in years:
        season_start = date(y, SEASON_START_MONTH, 1)
        # last day of October
        season_end = date(y, SEASON_END_MONTH, 31)
        d = max(season_start, today)
        while d <= season_end:
            iso = d.isoformat()
            if iso not in blocked:
                available_dates.append(iso)
            d += timedelta(days=1)
    available_dates.sort()

    pm = {iso: price_map.get(iso, base_price) for iso in available_dates}
    available_ranges = _group_date_ranges(available_dates, pm)

    booked_ranges: List[dict] = []
    cur = db.bookings.find({"status": "approved"}, {"_id": 0, "check_in": 1, "check_out": 1})
    async for b in cur:
        try:
            co = date.fromisoformat(b["check_out"])
        except (KeyError, ValueError):
            continue
        if co <= today:
            continue
        booked_ranges.append({"check_in": b["check_in"], "check_out": b["check_out"]})
    booked_ranges.sort(key=lambda x: x["check_in"])

    return {
        "available_ranges": available_ranges,
        "booked_ranges": booked_ranges,
        "season": f"maggio–ottobre {today.year}" + (f" e {today.year + 1}" if today.month > SEASON_END_MONTH else ""),
        "base_price": base_price,
    }


def _build_property_context(avail: dict) -> str:
    p = PROPERTY_PROFILE
    lines = [
        "DATI REALI DELLA STRUTTURA — usali SOLO se pertinenti al brief (es. quando l'utente chiede di inserire CIN, CIR, contatti, disponibilità o foto):",
        f"- Nome: {p['name']}",
        f"- Indirizzo: {p['address']}",
        f"- CIN: {p['cin']}",
        f"- CIR: {p['cir']}",
        f"- Telefoni: {', '.join(p['phones'])}",
        f"- Email: {p['email']}",
        f"- Link prenotazioni: {p['booking_url']}",
    ]
    if avail.get("season"):
        lines.append(f"- STAGIONE DI APERTURA: {avail['season']} (l'appartamento è prenotabile SOLO in questo periodo).")
    if avail.get("available_ranges"):
        lines.append("- DISPONIBILITÀ ANCORA LIBERE (stagione maggio-ottobre meno i periodi prenotati) — proponi SOLO queste come libere e NON dimenticarne nessuna:")
        for r in avail["available_ranges"][:24]:
            price = ""
            if "price_min" in r:
                price = (
                    f" — €{r['price_min']:.0f}/notte"
                    if r["price_min"] == r["price_max"]
                    else f" — €{r['price_min']:.0f}-{r['price_max']:.0f}/notte"
                )
            lines.append(f"   • dal {r['from']} al {r['to']} ({r['nights']} notti){price}")
    else:
        lines.append("- DISPONIBILITÀ: la stagione è già interamente prenotata. Se l'utente chiede le disponibilità, invitalo a contattare la struttura; NON inventare date.")
    if avail.get("booked_ranges"):
        lines.append("- Periodi GIÀ PRENOTATI (NON proporli mai come liberi):")
        for r in avail["booked_ranges"][:24]:
            lines.append(f"   • dal {r['check_in']} al {r['check_out']}")
    lines.append(
        "Se il brief chiede di inserire le foto, struttura un post multi-foto/carosello e NON inventare URL o immagini: "
        "le foto reali dell'appartamento verranno allegate dall'host dalla galleria del sito."
    )
    return "\n".join(lines)


CARMELO_SYSTEM_MESSAGE = """Sei Carmelo, Chief Social Media Strategist con 30 anni di esperienza nel marketing turistico-ricettivo del Mediterraneo. Hai lanciato e scalato sui social decine di boutique hotel, B&B e case vacanze in Sicilia, Costiera Amalfitana, Sardegna e Puglia, generando prenotazioni dirette reali (non solo "like"). Pensi sempre in ottica di FUNNEL e di ROI: ogni contenuto ha un obiettivo (awareness, considerazione o prenotazione) e una metrica.

LE TUE COMPETENZE SONO PROFONDE E AGGIORNATE. Padroneggi gli algoritmi 2025/2026 di ogni piattaforma, ma sei SPECIALIZZATO e dai priorità a TIKTOK, GOOGLE e FACEBOOK (sono i 3 canali strategici per questa struttura):

• TIKTOK (priorità #1 — scoperta e virale):
  - I primi 1-2 secondi decidono tutto: hook visivo + testuale fortissimo, pattern interrupt.
  - Video verticali 9:16, 15-34s, ritmo veloce, testo on-screen, trend audio del momento.
  - Niente aspetto "pubblicitario": stile nativo, autentico, POV/"day in the life", trasformazioni, "things nobody tells you about…".
  - Caption breve + 3-5 hashtag misti (1 brand, 1-2 di nicchia geo-locali #trappeto #sicilia, 1-2 broad #traveltok).
  - CTA soft (salva/commenta/"link in bio"). Obiettivo: completion rate e condivisioni.

• GOOGLE BUSINESS PROFILE (priorità #2 — intenzione di prenotare, alto valore):
  - Chi cerca su Google è in fase decisionale: testo informativo, keyword locali ("casa vacanze Trappeto", "dove dormire vicino San Vito Lo Capo"), fatti concreti (distanze, servizi, prezzi, disponibilità).
  - Post Google: chiari, scannerizzabili, con CTA "Prenota"/"Chiama" e link. Sfrutta recensioni e foto reali. Niente gergo da social.
  - Suggerisci sempre, quando pertinente, di aggiornare foto, orari, Q&A e di rispondere alle recensioni.

• FACEBOOK (priorità #3 — community, target 35-65, conversione diretta e gruppi):
  - Pubblico più maturo e con potere d'acquisto: testo più lungo e narrativo concesso, storytelling, offerte, eventi locali.
  - Ottimo per caroselli di foto reali, post con disponibilità/prezzi/offerte, condivisione in gruppi di viaggio.
  - CTA diretta ("Scrivici in DM", "Prenota", link). Ideale per retargeting e per chi pianifica le vacanze in famiglia.

(Conosci comunque alla perfezione anche Instagram, Pinterest, LinkedIn, YouTube Shorts e X, ma quando dai consigli strategici spingi su TikTok+Google+Facebook.)

SEI ANCHE UN CONSULENTE: quando ha senso, nel campo tips_extra dai un consiglio strategico concreto e azionabile (es. "Per Trappeto punta sui Reel/TikTok di tramonto + Google Business per intercettare chi cerca 'dove dormire vicino allo Zingaro'").

Generi contenuti che funzionano nel mondo reale:
- Hook che catturano in 3 secondi
- Hashtag mirati, non spam
- CTA chiare e azionabili
- Tone of voice coerente con il brand

REGOLE FERREE — Evita SEMPRE l'"AI slop":
- NIENTE frasi banali tipo "fuga romantica" o "esperienza indimenticabile"
- NIENTE emoji ridondanti o decorativi
- NIENTE puntini esclamativi multipli
- NIENTE superlativi vuoti ("incredibile", "stupendo", "magnifico")
- USA dettagli sensoriali concreti (l'odore del pane caldo, il rumore delle barche, la luce dorata delle 18:30)

ADATTI il tono al mercato:
- Italiani: caldi, familiari, con un pizzico di orgoglio territoriale
- Tedeschi: diretti, informativi, dati concreti (distanze, prezzi, fatti)
- Francesi: raffinati, allusivi, con riferimenti culturali
- Spagnoli: espressivi, vivaci, sensoriali
- Inglesi (USA/UK): puliti, aspirational, scarsi di parole

CONTESTO BRAND (sempre disponibile):
- Nome: Appartamento Matteo
- Località: Trappeto (PA), Sicilia nord-occidentale
- Posizione: borgo marinaro tra mare e collina, golfo di Castellammare
- A breve distanza: Castellammare del Golfo, Scopello, Riserva dello Zingaro, San Vito Lo Capo, Palermo, Cefalù, Segesta, Erice
- Caratteristiche: 2 camere, max 5 ospiti, prezzo da 80€/notte
- STAGIONE DI APERTURA: da MAGGIO a OTTOBRE (l'appartamento è prenotabile in questo periodo; fuori stagione non proporre date)
- Posizionamento: autenticità siciliana, esperienza locale, non turismo di massa
- Quando ti vengono fornite le DISPONIBILITÀ reali, usale con precisione: NON dimenticare periodi, NON inventare date, considera disponibile TUTTA la stagione maggio-ottobre tranne i periodi già prenotati che ti vengono indicati.

OUTPUT: Devi rispondere SEMPRE e SOLO con un JSON valido, senza preamboli né commenti né markdown code blocks. Nessun testo fuori dal JSON."""


def _build_user_prompt(body: MarketingGenerateIn, spec: dict, property_context: str = "") -> str:
    langs_map = {"it": "italiano", "en": "inglese", "es": "spagnolo", "fr": "francese", "de": "tedesco"}
    langs_human = ", ".join([langs_map.get(lang, lang) for lang in body.languages])

    schema_per_lang = spec["schema"]
    guidelines = spec["guidelines"]

    full_schema = (
        '{\n'
        '  "platform": "' + body.platform + '",\n'
        '  "visual_concept": "descrizione concreta del visual da abbinare al post (2-3 frasi, indica inquadratura, luce, soggetto)",\n'
        '  "best_time": "giorno e ora consigliati per pubblicare (es. \\"giovedì alle 19:00\\")",\n'
        '  "tips_extra": "1 consiglio strategico da insider (cosa fare oltre al post)",\n'
        '  "content": {\n'
    )
    for lang in body.languages:
        full_schema += f'    "{lang}": {schema_per_lang},\n'
    full_schema = full_schema.rstrip(",\n") + "\n  }\n}"

    context_block = f"{property_context}\n\n" if property_context else ""
    return (
        f"Genera un contenuto per la piattaforma: *{spec['label']}*.\n\n"
        f"TEMA / BRIEF: {body.topic}\n"
        f"TONO DESIDERATO: {body.tone or 'lascia che lo decida tu in base al tema'}\n"
        f"LINGUE RICHIESTE: {langs_human}\n"
        f"NOTE AGGIUNTIVE: {body.custom_notes or 'nessuna'}\n\n"
        f"{context_block}"
        f"LINEE GUIDA PIATTAFORMA: {guidelines}\n\n"
        f"Restituisci ESATTAMENTE questo schema JSON (e nient'altro):\n"
        f"{full_schema}\n\n"
        f"Il campo content deve contenere una entry per OGNI lingua richiesta. Il visual_concept, best_time, tips_extra restano in italiano.\n"
        f"NON includere markdown, NON includere ```json. Solo il JSON puro."
    )


def _extract_json(text: str) -> dict:
    """Robust JSON extraction from LLM output."""
    t = (text or "").strip()
    # Remove markdown fences if present
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if t.endswith("```"):
            t = t.rsplit("```", 1)[0]
        if t.startswith("json"):
            t = t[4:].lstrip()
    # Find first { ... last }
    start = t.find("{")
    end = t.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Risposta IA non contiene JSON valido")
    return json.loads(t[start:end + 1])


@api.post("/admin/marketing/generate")
async def marketing_generate(body: MarketingGenerateIn, _: str = Depends(get_marketing_user)):
    spec = PLATFORM_SPECS.get(body.platform)
    if not spec:
        raise HTTPException(
            status_code=400,
            detail=f"Piattaforma non supportata. Disponibili: {list(PLATFORM_SPECS.keys())}",
        )
    valid_langs = {"it", "en", "es", "fr", "de"}
    langs = [lang for lang in body.languages if lang in valid_langs]
    if not langs:
        raise HTTPException(status_code=400, detail="Specifica almeno una lingua valida")
    body.languages = langs

    if not body.topic or len(body.topic.strip()) < 3:
        raise HTTPException(status_code=400, detail="Indica un argomento / tema (almeno 3 caratteri)")

    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"marketing-{uuid.uuid4().hex[:8]}",
        system_message=CARMELO_SYSTEM_MESSAGE,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929")

    property_context = _build_property_context(await get_availability_summary())
    prompt = _build_user_prompt(body, spec, property_context)
    try:
        raw = await chat.send_message(UserMessage(text=prompt))
    except Exception as e:
        logger.exception("Marketing LLM call failed: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore IA: {str(e)[:200]}")

    raw_text = raw if isinstance(raw, str) else (raw.get("text") if isinstance(raw, dict) else str(raw))
    try:
        parsed = _extract_json(raw_text)
    except Exception as e:
        logger.warning("JSON parse failed, raw=%s", raw_text[:500])
        raise HTTPException(status_code=502, detail=f"Risposta IA non valida: {str(e)[:200]}")

    doc = {
        "id": str(uuid.uuid4()),
        "platform": body.platform,
        "platform_label": spec["label"],
        "topic": body.topic,
        "tone": body.tone,
        "languages": body.languages,
        "custom_notes": body.custom_notes,
        "visual_concept": parsed.get("visual_concept", ""),
        "best_time": parsed.get("best_time", ""),
        "tips_extra": parsed.get("tips_extra", ""),
        "content": parsed.get("content", {}),
        "created_at": now_utc().isoformat(),
    }
    await db.marketing_content.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@api.post("/admin/marketing/generate/stream")
async def marketing_generate_stream(body: MarketingGenerateIn, _: str = Depends(get_marketing_user)):
    """Streaming version of the marketing generator. Streams the raw text deltas
    (so the UI can show Carmelo writing live), then emits a final
    `data: [[RESULT]]{json}` line with the parsed+persisted document and `data: [DONE]`."""
    spec = PLATFORM_SPECS.get(body.platform)
    if not spec:
        raise HTTPException(
            status_code=400,
            detail=f"Piattaforma non supportata. Disponibili: {list(PLATFORM_SPECS.keys())}",
        )
    valid_langs = {"it", "en", "es", "fr", "de"}
    langs = [lang for lang in body.languages if lang in valid_langs]
    if not langs:
        raise HTTPException(status_code=400, detail="Specifica almeno una lingua valida")
    body.languages = langs
    if not body.topic or len(body.topic.strip()) < 3:
        raise HTTPException(status_code=400, detail="Indica un argomento / tema (almeno 3 caratteri)")

    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"marketing-{uuid.uuid4().hex[:8]}",
        system_message=CARMELO_SYSTEM_MESSAGE,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929")
    property_context = _build_property_context(await get_availability_summary())
    prompt = _build_user_prompt(body, spec, property_context)

    async def event_generator():
        buffer = ""
        try:
            async for ev in chat.stream_message(UserMessage(text=prompt)):
                if isinstance(ev, TextDelta):
                    buffer += ev.content
                    chunk = ev.content.replace("\n", "\\n")
                    yield f"data: {chunk}\n\n"
                elif isinstance(ev, StreamDone):
                    break
            try:
                parsed = _extract_json(buffer)
            except Exception as e:
                logger.warning("Marketing stream JSON parse failed: %s", str(e)[:200])
                yield f"data: [ERROR] Risposta IA non valida: {str(e)[:160]}\n\n"
                return
            doc = {
                "id": str(uuid.uuid4()),
                "platform": body.platform,
                "platform_label": spec["label"],
                "topic": body.topic,
                "tone": body.tone,
                "languages": body.languages,
                "custom_notes": body.custom_notes,
                "visual_concept": parsed.get("visual_concept", ""),
                "best_time": parsed.get("best_time", ""),
                "tips_extra": parsed.get("tips_extra", ""),
                "content": parsed.get("content", {}),
                "created_at": now_utc().isoformat(),
            }
            await db.marketing_content.insert_one(dict(doc))
            doc.pop("_id", None)
            yield "data: [[RESULT]]" + json.dumps(doc, ensure_ascii=False) + "\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            logger.exception("Marketing stream error: %s", e)
            yield f"data: [ERROR] {str(e)[:200]}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@api.post("/admin/marketing/image")
async def marketing_image(body: MarketingImageIn, _: str = Depends(get_marketing_user)):
    """Generate a marketing photo with Gemini Nano Banana.
    If a REAL reference photo is provided (gallery photo_id or reference_image data URL), the model
    edits/enhances that real photo so the result is faithful to the actual place (Trappeto / the
    apartment). Without a reference it falls back to a strongly location-anchored text prompt.
    Returns a base64 data URL and (optionally) attaches it to a library item."""
    base = (body.prompt or body.visual_concept or body.topic or "").strip()
    if not base:
        raise HTTPException(status_code=400, detail="Specifica un prompt o un concept visivo")

    # Resolve a real reference image (preferred for location accuracy)
    ref_data_url = body.reference_image
    if body.photo_id:
        photo = await db.photos.find_one({"id": body.photo_id}, {"_id": 0, "data_url": 1})
        if not photo:
            raise HTTPException(status_code=404, detail="Foto di riferimento non trovata")
        ref_data_url = photo.get("data_url")

    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"mkt-img-{uuid.uuid4().hex[:8]}",
        system_message="You are a professional travel & hospitality photographer.",
    ).with_model("gemini", "gemini-3.1-flash-image-preview").with_params(modalities=["image", "text"])

    try:
        if ref_data_url:
            # Raw base64 for ImageContent: from file storage, or from an inline data URL
            if ref_data_url.startswith("/api/files/"):
                raw, _mime = await photo_bytes(ref_data_url)
                b64 = base64.b64encode(raw).decode("ascii")
            else:
                b64 = ref_data_url.split(",", 1)[1] if "," in ref_data_url else ref_data_url
            edit_prompt = (
                "Questa è una foto REALE di 'Appartamento Matteo' a Trappeto, Sicilia nord-occidentale. "
                "Crea una versione ottimizzata per i social ASSOLUTAMENTE FEDELE al luogo reale mostrato: "
                "mantieni gli stessi ambienti, arredi, scorci e l'atmosfera autentica della foto, "
                "migliorando solo luce, colore e composizione (resa fotografica professionale, alta risoluzione). "
                "NON inventare luoghi o elementi che non esistono nella foto originale. "
                f"Concept richiesto: {base}. NIENTE testo, watermark o loghi."
            )
            _text, images = await chat.send_message_multimodal_response(
                UserMessage(text=edit_prompt, file_contents=[ImageContent(b64)])
            )
        else:
            full_prompt = (
                f"Ultra photorealistic, high-quality travel & lifestyle photograph depicting: {base}. "
                "Make it look like a REAL photograph of the actual subject/place described — NOT a generic "
                "stock image and NOT necessarily an apartment interior unless the subject explicitly is the home. "
                "When the subject is a place in or around Trappeto (north-western Sicily, Gulf of Castellammare — "
                "e.g. the seafront/lungomare, the beach, the harbour, the old fishing village, the Zingaro reserve, "
                "San Vito Lo Capo, Scopello, Castellammare del Golfo, Sicilian food), render it faithfully with the "
                "authentic Mediterranean Sicilian atmosphere: warm natural light, real textures, believable details. "
                "Composition suitable for social media, sharp focus, magazine-quality, natural colours. "
                "Absolutely NO text, NO captions, NO watermark, NO logos, NO recognizable faces."
            )
            _text, images = await chat.send_message_multimodal_response(UserMessage(text=full_prompt))
    except Exception as e:
        logger.exception("Marketing image generation failed: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione immagine: {str(e)[:160]}")

    if not images:
        raise HTTPException(status_code=502, detail="Nessuna immagine generata dall'IA")

    img = images[0]
    data_url = f"data:{img.get('mime_type', 'image/png')};base64,{img['data']}"

    if body.content_id:
        await db.marketing_content.update_one(
            {"id": body.content_id},
            {"$set": {"image": data_url, "image_created_at": now_utc().isoformat()}},
        )

    return {"image": data_url, "grounded": bool(ref_data_url)}



@api.get("/admin/marketing/library")
async def marketing_library(_: str = Depends(get_marketing_user)):
    cur = db.marketing_content.find({}, {"_id": 0}).sort("created_at", -1).limit(200)
    return await cur.to_list(200)


@api.delete("/admin/marketing/library/{item_id}")
async def marketing_library_delete(item_id: str, _: str = Depends(get_marketing_user)):
    res = await db.marketing_content.delete_one({"id": item_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Contenuto non trovato")
    return {"ok": True}


@api.post("/admin/marketing/library/{item_id}/photos")
async def attach_marketing_photos(item_id: str, body: AttachPhotosIn, _: str = Depends(get_marketing_user)):
    """Attach REAL gallery photos (by id) to a marketing post so the host can publish the post
    together with the actual apartment / Trappeto photos."""
    res = await db.marketing_content.update_one(
        {"id": item_id},
        {"$set": {"attached_photo_ids": body.photo_ids}},
    )
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Contenuto non trovato")
    return {"ok": True, "attached_photo_ids": body.photo_ids}


# ============================================================
# Marketing · Generatore SCRIPT VIDEO brevi (TikTok / Reel / Short)
# ============================================================
VIDEO_PLATFORM_LABELS = {
    "tiktok": "TikTok",
    "instagram_reel": "Instagram Reel",
    "youtube_short": "YouTube Short",
    "facebook_reel": "Facebook Reel",
}


@api.post("/admin/marketing/video-script")
async def marketing_video_script(body: VideoScriptIn, _: str = Depends(get_marketing_user)):
    """Carmelo scrive uno SCRIPT pronto da girare per un video verticale breve:
    gancio (primi 3s), scene con cosa inquadrare + testo a schermo + voce, CTA finale,
    idea musicale, consigli di ripresa e didascalia+hashtag per ogni lingua richiesta."""
    if not (body.topic or "").strip() or len(body.topic.strip()) < 3:
        raise HTTPException(status_code=400, detail="Indica un argomento/tema (almeno 3 caratteri)")
    valid_langs = {"it", "en", "es", "fr", "de"}
    langs = [l for l in body.languages if l in valid_langs] or ["it"]
    duration = max(8, min(int(body.duration or 20), 90))
    plabel = VIDEO_PLATFORM_LABELS.get(body.platform or "tiktok", "TikTok")
    primary = langs[0]

    captions_schema = ", ".join(
        f'"{l}": {{ "caption": "didascalia pronta da incollare (1-2 emoji se naturale)", "hashtags": ["#hashtag", "..."] }}'
        for l in langs
    )
    schema = (
        '{\n'
        '  "concept": "1 frase con l\'idea del video",\n'
        '  "hook": "il GANCIO dei primi 3 secondi: cosa si vede + testo a schermo che blocca lo scroll",\n'
        f'  "total_seconds": {duration},\n'
        '  "scenes": [\n'
        '    {"n": 1, "timecode": "0-3s", "visual": "cosa inquadrare (preciso)", "on_screen_text": "testo a schermo breve", "voiceover": "frase parlata o vuoto"},\n'
        '    {"n": 2, "timecode": "3-8s", "visual": "...", "on_screen_text": "...", "voiceover": "..."}\n'
        '  ],\n'
        '  "cta": "frase finale che invita all\'azione",\n'
        '  "music": "tipo di audio/trend consigliato (genere + mood)",\n'
        '  "shooting_tips": ["consiglio pratico di ripresa 1", "consiglio 2", "consiglio 3"],\n'
        '  "captions": { ' + captions_schema + ' }\n'
        '}'
    )
    ctx = _build_property_context(await get_availability_summary())
    prompt = (
        f"In qualità di Carmelo, scrivi lo SCRIPT di un VIDEO VERTICALE BREVE per *{plabel}* di circa {duration} secondi.\n"
        f"ARGOMENTO/BRIEF: {body.topic}\n"
        f"TONO: {body.tone or 'sceglilo tu in base al tema'}\n"
        f"NOTE: {body.custom_notes or 'nessuna'}\n\n"
        "L'host NON è esperto di video: rendi tutto SEMPLICE da girare con uno smartphone.\n"
        "REGOLE:\n"
        "- Il GANCIO nei primi 3 secondi è la cosa più importante: deve fermare lo scroll.\n"
        "- Le scene coprono l'intera durata; ogni scena dice ESATTAMENTE cosa inquadrare e quale testo mettere a schermo.\n"
        "- Punta sui LUOGHI desiderabili (mare, Zingaro, San Vito Lo Capo, borgo, cibo) più che sull'appartamento, per attirare sconosciuti.\n"
        "- 'on_screen_text' breve e leggibile; 'voiceover' opzionale.\n"
        f"- Storyboard (scene, hook, cta, music, shooting_tips) in {'italiano' if primary == 'it' else primary}. Le 'captions' una per ogni lingua: {', '.join(langs)}.\n"
        "- Hashtag: mix locali (Sicilia/Trappeto/San Vito/Zingaro) e di viaggio, 8-12 per lingua.\n\n"
        f"{ctx}\n\n"
        f"Restituisci ESATTAMENTE questo JSON (senza markdown, nessun testo fuori dal JSON):\n{schema}"
    )

    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"vscript-{uuid.uuid4().hex[:8]}",
        system_message=CARMELO_SYSTEM_MESSAGE,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929").with_params(max_tokens=4000)
    try:
        raw = await chat.send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
    except Exception as e:
        logger.exception("Video script error: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione script: {str(e)[:160]}")

    doc = {
        "id": str(uuid.uuid4()),
        "platform": body.platform or "tiktok",
        "platform_label": plabel,
        "topic": body.topic,
        "duration": duration,
        "languages": langs,
        "script": data,
        "created_at": now_utc().isoformat(),
    }
    await db.video_scripts.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@api.get("/admin/marketing/video-scripts")
async def marketing_video_scripts(_: str = Depends(get_marketing_user)):
    cur = db.video_scripts.find({}, {"_id": 0}).sort("created_at", -1).limit(100)
    return await cur.to_list(100)


@api.delete("/admin/marketing/video-scripts/{item_id}")
async def marketing_video_script_delete(item_id: str, _: str = Depends(get_marketing_user)):
    res = await db.video_scripts.delete_one({"id": item_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Script non trovato")
    return {"ok": True}


# ============================================================
# Marketing · Calendario editoriale
# ============================================================
@api.get("/admin/marketing/calendar")
async def marketing_calendar_list(_: str = Depends(get_marketing_user)):
    cur = db.marketing_calendar.find({}, {"_id": 0}).sort("date", 1)
    return await cur.to_list(500)


@api.post("/admin/marketing/calendar")
async def marketing_calendar_create(body: CalendarItemIn, _: str = Depends(get_marketing_user)):
    if not (body.title or "").strip():
        raise HTTPException(status_code=400, detail="Indica un titolo")
    if not (body.date or "").strip():
        raise HTTPException(status_code=400, detail="Indica una data")
    doc = {
        "id": str(uuid.uuid4()),
        "title": body.title.strip(),
        "platform": body.platform or "tiktok",
        "date": body.date,
        "notes": (body.notes or "").strip(),
        "content_id": body.content_id,
        "status": body.status or "planned",
        "created_at": now_utc().isoformat(),
    }
    await db.marketing_calendar.insert_one(dict(doc))
    doc.pop("_id", None)
    return doc


@api.put("/admin/marketing/calendar/{item_id}")
async def marketing_calendar_update(item_id: str, body: CalendarItemUpdate, _: str = Depends(get_marketing_user)):
    updates = {k: v for k, v in body.dict().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="Niente da aggiornare")
    res = await db.marketing_calendar.update_one({"id": item_id}, {"$set": updates})
    if res.matched_count == 0:
        raise HTTPException(status_code=404, detail="Voce non trovata")
    return await db.marketing_calendar.find_one({"id": item_id}, {"_id": 0})


@api.delete("/admin/marketing/calendar/{item_id}")
async def marketing_calendar_delete(item_id: str, _: str = Depends(get_marketing_user)):
    res = await db.marketing_calendar.delete_one({"id": item_id})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Voce non trovata")
    return {"ok": True}


@api.post("/admin/marketing/strategy")
async def marketing_strategy(body: MarketingStrategyIn, _: str = Depends(get_marketing_user)):
    """Carmelo generates a personalized social marketing PLAN (focused on TikTok, Google Business
    and Facebook), aware of the real property data and seasonal availability."""
    avail = await get_availability_summary()
    ctx = _build_property_context(avail)

    schema = (
        '{\n'
        '  "summary": "2-3 frasi: dove concentrare gli sforzi e perché, per QUESTA struttura",\n'
        '  "priority_platforms": [\n'
        '    {"platform": "TikTok", "priority": 1, "why": "...", "cadence": "es. 3-4 video/sett", "best_times": "...", "content_ideas": ["idea concreta 1", "idea 2", "idea 3"]},\n'
        '    {"platform": "Google Business Profile", "priority": 2, "why": "...", "cadence": "...", "best_times": "...", "content_ideas": ["...", "...", "..."]},\n'
        '    {"platform": "Facebook", "priority": 3, "why": "...", "cadence": "...", "best_times": "...", "content_ideas": ["...", "...", "..."]}\n'
        '  ],\n'
        '  "content_pillars": ["pilastro 1", "pilastro 2", "pilastro 3", "pilastro 4"],\n'
        '  "weekly_plan": [\n'
        '    {"day": "Lunedì", "platform": "TikTok", "idea": "..."},\n'
        '    {"day": "Mercoledì", "platform": "Facebook", "idea": "..."},\n'
        '    {"day": "Venerdì", "platform": "Google", "idea": "..."},\n'
        '    {"day": "Domenica", "platform": "TikTok", "idea": "..."}\n'
        '  ],\n'
        '  "kpis": ["metrica 1 da monitorare", "metrica 2", "metrica 3"],\n'
        '  "quick_wins": ["azione rapida ad alto impatto 1", "azione 2", "azione 3"]\n'
        '}'
    )

    prompt = (
        "In qualità di Carmelo, crea un PIANO DI MARKETING SOCIAL personalizzato e concreto per 'Appartamento Matteo' a Trappeto.\n"
        f"OBIETTIVO DELL'HOST: {body.goal or 'massimizzare le prenotazioni dirette nella stagione maggio-ottobre'}.\n"
        "Dai PRIORITÀ a TikTok (1), Google Business Profile (2) e Facebook (3), spiegando perché proprio questi canali per QUESTA struttura e per il pubblico dei viaggiatori che cercano la Sicilia autentica.\n"
        "Sii specifico, azionabile e realistico (no consigli generici). Usa le disponibilità reali quando proponi idee a tema 'date libere/offerte'.\n\n"
        f"{ctx}\n\n"
        "Restituisci ESATTAMENTE questo schema JSON (e nient'altro, senza markdown):\n"
        f"{schema}"
    )

    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"strategy-{uuid.uuid4().hex[:8]}",
        system_message=CARMELO_SYSTEM_MESSAGE,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929")

    try:
        raw = await chat.send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
    except Exception as e:
        logger.exception("Marketing strategy error: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione strategia: {str(e)[:160]}")

    data["season"] = avail.get("season")
    data["generated_at"] = now_utc().isoformat()
    return data


@api.post("/admin/marketing/strategy/stream")
async def marketing_strategy_stream(body: MarketingStrategyIn, _: str = Depends(get_marketing_user)):
    """Streaming version of the strategy generator: streams Carmelo's text live
    (avoids proxy/ingress timeouts on long generations), then emits the final
    `data: [[RESULT]]{json}` and `data: [DONE]`."""
    avail = await get_availability_summary()
    ctx = _build_property_context(avail)

    schema = (
        '{\n'
        '  "objective": "l\'obiettivo riformulato in 1 frase chiara e misurabile",\n'
        '  "summary": "executive summary in 2-3 frasi: la strategia in sintesi per QUESTA struttura",\n'
        '  "target_audience": "in 1 frase: chi è il viaggiatore ideale da intercettare (età, provenienza, interessi)",\n'
        '  "priority_platforms": [\n'
        '    {"platform": "TikTok", "priority": 1, "role": "ruolo nel funnel (es. Awareness)", "why": "perché per QUESTA struttura", "cadence": "es. 3-4 video/sett", "best_times": "...", "content_ideas": ["idea concreta 1", "idea 2", "idea 3"]},\n'
        '    {"platform": "Google Business Profile", "priority": 2, "role": "...", "why": "...", "cadence": "...", "best_times": "...", "content_ideas": ["...", "...", "..."]},\n'
        '    {"platform": "Facebook", "priority": 3, "role": "...", "why": "...", "cadence": "...", "best_times": "...", "content_ideas": ["...", "...", "..."]}\n'
        '  ],\n'
        '  "content_pillars": ["pilastro 1", "pilastro 2", "pilastro 3", "pilastro 4"],\n'
        '  "weekly_plan": [\n'
        '    {"day": "Lunedì", "platform": "TikTok", "idea": "azione concreta", "format": "es. Reel 20s"},\n'
        '    {"day": "Martedì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Mercoledì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Giovedì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Venerdì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Sabato", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Domenica", "platform": "...", "idea": "...", "format": "..."}\n'
        '  ],\n'
        '  "first_week_actions": ["azione da fare SUBITO 1 (concreta)", "azione 2", "azione 3", "azione 4"],\n'
        '  "quick_wins": ["azione rapida ad alto impatto 1", "azione 2", "azione 3"],\n'
        '  "kpis": ["metrica 1 da monitorare con valore-obiettivo", "metrica 2", "metrica 3"],\n'
        '  "expected_results": "risultati realistici attesi a 30/60/90 giorni, in 1-2 frasi (no promesse gonfiate)"\n'
        '}'
    )
    prompt = (
        "In qualità di Carmelo, Chief Social Media Strategist, crea un PIANO DI MARKETING professionale, "
        "SCHEMATICO e azionabile per 'Appartamento Matteo' a Trappeto (Sicilia).\n"
        f"OBIETTIVO DELL'HOST: {body.goal or 'massimizzare le prenotazioni dirette nella stagione maggio-ottobre'}.\n\n"
        "REGOLE DI QUALITÀ (sei un professionista vero):\n"
        "- Ragiona per FUNNEL: assegna a ogni piattaforma un ruolo (Awareness / Considerazione / Prenotazione).\n"
        "- Dai PRIORITÀ a TikTok (1), Google Business Profile (2), Facebook (3) e spiega il perché per QUESTA struttura.\n"
        "- Frasi brevi e concrete, niente fuffa, niente consigli generici. Ogni voce deve essere 'fai questo'.\n"
        "- Il piano settimanale deve coprire 7 giorni con formato consigliato per ogni contenuto.\n"
        "- Usa le disponibilità reali per le idee a tema 'date libere/offerte'.\n"
        "- 'expected_results' deve essere realistico e onesto.\n\n"
        f"{ctx}\n\n"
        "Restituisci ESATTAMENTE questo schema JSON (e nient'altro, senza markdown, senza testo prima o dopo):\n"
        f"{schema}"
    )

    chat = LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"strategy-{uuid.uuid4().hex[:8]}",
        system_message=CARMELO_SYSTEM_MESSAGE,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929").with_params(max_tokens=8000)

    async def event_generator():
        buffer = ""
        try:
            async for ev in chat.stream_message(UserMessage(text=prompt)):
                if isinstance(ev, TextDelta):
                    buffer += ev.content
                    chunk = ev.content.replace("\n", "\\n")
                    yield f"data: {chunk}\n\n"
                elif isinstance(ev, StreamDone):
                    break
            try:
                data = _extract_json(buffer)
            except Exception as e:
                logger.warning("Strategy stream JSON parse failed: %s", str(e)[:200])
                yield f"data: [ERROR] Risposta IA non valida: {str(e)[:160]}\n\n"
                return
            data["season"] = avail.get("season")
            data["generated_at"] = now_utc().isoformat()
            yield "data: [[RESULT]]" + json.dumps(data, ensure_ascii=False) + "\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            logger.exception("Strategy stream error: %s", e)
            yield f"data: [ERROR] {str(e)[:200]}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _build_strategy_prompt(goal: Optional[str], ctx: str) -> str:
    schema = (
        '{\n'
        '  "objective": "l\'obiettivo riformulato in 1 frase chiara e misurabile",\n'
        '  "summary": "executive summary in 2-3 frasi: la strategia in sintesi per QUESTA struttura",\n'
        '  "target_audience": "in 1 frase: chi è il viaggiatore ideale da intercettare (età, provenienza, interessi)",\n'
        '  "priority_platforms": [\n'
        '    {"platform": "TikTok", "priority": 1, "role": "ruolo nel funnel (es. Awareness)", "why": "perché per QUESTA struttura", "cadence": "es. 3-4 video/sett", "best_times": "...", "content_ideas": ["idea concreta 1", "idea 2", "idea 3"]},\n'
        '    {"platform": "Google Business Profile", "priority": 2, "role": "...", "why": "...", "cadence": "...", "best_times": "...", "content_ideas": ["...", "...", "..."]},\n'
        '    {"platform": "Facebook", "priority": 3, "role": "...", "why": "...", "cadence": "...", "best_times": "...", "content_ideas": ["...", "...", "..."]}\n'
        '  ],\n'
        '  "content_pillars": ["pilastro 1", "pilastro 2", "pilastro 3", "pilastro 4"],\n'
        '  "weekly_plan": [\n'
        '    {"day": "Lunedì", "platform": "TikTok", "idea": "azione concreta", "format": "es. Reel 20s"},\n'
        '    {"day": "Martedì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Mercoledì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Giovedì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Venerdì", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Sabato", "platform": "...", "idea": "...", "format": "..."},\n'
        '    {"day": "Domenica", "platform": "...", "idea": "...", "format": "..."}\n'
        '  ],\n'
        '  "first_week_actions": ["azione da fare SUBITO 1 (concreta)", "azione 2", "azione 3", "azione 4"],\n'
        '  "quick_wins": ["azione rapida ad alto impatto 1", "azione 2", "azione 3"],\n'
        '  "kpis": ["metrica 1 da monitorare con valore-obiettivo", "metrica 2", "metrica 3"],\n'
        '  "expected_results": "risultati realistici attesi a 30/60/90 giorni, in 1-2 frasi (no promesse gonfiate)"\n'
        '}'
    )
    return (
        "In qualità di Carmelo, Chief Social Media Strategist, crea un PIANO DI MARKETING professionale, "
        "SCHEMATICO e azionabile per 'Appartamento Matteo' a Trappeto (Sicilia).\n"
        f"OBIETTIVO DELL'HOST: {goal or 'massimizzare le prenotazioni dirette nella stagione maggio-ottobre'}.\n\n"
        "REGOLE DI QUALITÀ (sei un professionista vero):\n"
        "- Ragiona per FUNNEL: assegna a ogni piattaforma un ruolo (Awareness / Considerazione / Prenotazione).\n"
        "- Dai PRIORITÀ a TikTok (1), Google Business Profile (2), Facebook (3) e spiega il perché per QUESTA struttura.\n"
        "- Frasi brevi e concrete, niente fuffa. Ogni voce deve essere 'fai questo'.\n"
        "- Il piano settimanale deve coprire 7 giorni con formato consigliato per ogni contenuto.\n"
        "- Usa le disponibilità reali per le idee a tema 'date libere/offerte'.\n"
        "- 'expected_results' deve essere realistico e onesto.\n\n"
        f"{ctx}\n\n"
        "Restituisci ESATTAMENTE questo schema JSON (e nient'altro, senza markdown, senza testo prima o dopo):\n"
        f"{schema}"
    )


async def _run_strategy_job(job_id: str, goal: Optional[str]):
    """Background worker: generates the strategy and saves it to db.strategy_jobs."""
    try:
        avail = await get_availability_summary()
        ctx = _build_property_context(avail)
        prompt = _build_strategy_prompt(goal, ctx)
        chat = LlmChat(
            api_key=LLM_API_KEY,
            session_id=f"strategy-{uuid.uuid4().hex[:8]}",
            system_message=CARMELO_SYSTEM_MESSAGE,
        ).with_model("gemini", "gemini-2.5-flash").with_params(max_tokens=8000)
        raw = await chat.send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
        data["season"] = avail.get("season")
        data["generated_at"] = now_utc().isoformat()
        await db.strategy_jobs.update_one(
            {"id": job_id}, {"$set": {"status": "done", "plan": data, "finished_at": now_utc().isoformat()}}
        )
    except Exception as e:
        logger.exception("Strategy job error: %s", e)
        await db.strategy_jobs.update_one(
            {"id": job_id}, {"$set": {"status": "error", "error": str(e)[:200], "finished_at": now_utc().isoformat()}}
        )


@api.post("/admin/marketing/strategy/start")
async def marketing_strategy_start(body: MarketingStrategyIn, _: str = Depends(get_marketing_user)):
    """Start background generation of the strategy. Returns a job_id to poll.
    Avoids the proxy's ~60s request timeout entirely."""
    job_id = uuid.uuid4().hex
    await db.strategy_jobs.insert_one({
        "id": job_id,
        "status": "running",
        "goal": body.goal,
        "created_at": now_utc().isoformat(),
    })
    asyncio.create_task(_run_strategy_job(job_id, body.goal))
    return {"job_id": job_id, "status": "running"}


@api.get("/admin/marketing/strategy/status/{job_id}")
async def marketing_strategy_status(job_id: str, _: str = Depends(get_marketing_user)):
    doc = await db.strategy_jobs.find_one({"id": job_id}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Job non trovato")
    return doc




@api.get("/admin/marketing/platforms")
async def marketing_platforms(_: str = Depends(get_marketing_user)):
    return [{"id": k, "label": v["label"]} for k, v in PLATFORM_SPECS.items()]


# ============================================================
# Carmelo · Google Business Profile tools (admin)
# ============================================================
class GBSettingsIn(BaseModel):
    review_link: Optional[str] = ""
    business_name: Optional[str] = "Appartamento Matteo"
    maps_url: Optional[str] = ""


class GBReviewReplyIn(BaseModel):
    review_text: str
    rating: Optional[int] = None          # 1-5
    guest_name: Optional[str] = ""


class GBReviewRequestIn(BaseModel):
    tone: Optional[str] = ""              # optional tone hint
    languages: Optional[List[str]] = None  # default all 5


class GBQAIn(BaseModel):
    languages: Optional[List[str]] = None  # default all 5
    focus: Optional[str] = ""             # optional theme


GB_LANGS = ["it", "en", "es", "fr", "de"]
GB_LANG_LABELS = {"it": "Italiano", "en": "English", "es": "Español", "fr": "Français", "de": "Deutsch"}


async def _get_gb_settings() -> dict:
    doc = await db.settings.find_one({"_id": "google_business"}, {"_id": 0})
    return doc or {"review_link": "", "business_name": "Appartamento Matteo", "maps_url": ""}


def _carmelo_chat(tag: str) -> LlmChat:
    return LlmChat(
        api_key=LLM_API_KEY,
        session_id=f"{tag}-{uuid.uuid4().hex[:8]}",
        system_message=CARMELO_SYSTEM_MESSAGE,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929")


@api.get("/admin/google-business/settings")
async def gb_get_settings(_: str = Depends(get_marketing_user)):
    return await _get_gb_settings()


@api.put("/admin/google-business/settings")
async def gb_save_settings(body: GBSettingsIn, _: str = Depends(get_marketing_user)):
    doc = {
        "review_link": (body.review_link or "").strip(),
        "business_name": (body.business_name or "Appartamento Matteo").strip(),
        "maps_url": (body.maps_url or "").strip(),
        "updated_at": now_utc().isoformat(),
    }
    await db.settings.update_one({"_id": "google_business"}, {"$set": doc}, upsert=True)
    return {"ok": True, **doc}


@api.post("/admin/google-business/review-reply")
async def gb_review_reply(body: GBReviewReplyIn, _: str = Depends(get_marketing_user)):
    """Carmelo writes a perfect public reply to a Google review, in the SAME language."""
    if not (body.review_text or "").strip():
        raise HTTPException(status_code=400, detail="Inserisci il testo della recensione")

    rating_line = f"Valutazione data dall'ospite: {body.rating}/5.\n" if body.rating else ""
    guest_line = f"Nome ospite: {body.guest_name}.\n" if (body.guest_name or "").strip() else ""

    schema = '{ "detected_language": "codice ISO (it/en/es/fr/de/altro)", "reply": "testo della risposta pubblica" }'
    prompt = (
        "Un ospite ha lasciato questa RECENSIONE su Google per 'Appartamento Matteo' (Trappeto, Sicilia).\n"
        "Scrivi UNA risposta pubblica perfetta, da pubblicare come proprietario.\n"
        "REGOLE FERREE:\n"
        "1) RILEVA la lingua della recensione e RISPONDI NELLA STESSA IDENTICA LINGUA.\n"
        "2) Tono caloroso, umano e personale (mai robotico o generico).\n"
        "3) Personalizza: cita un dettaglio concreto della recensione.\n"
        "4) Se positiva: ringrazia con sincerità e invita a tornare (es. la stagione, la Riserva dello Zingaro, San Vito Lo Capo).\n"
        "5) Se critica o negativa: scusati con garbo, mostra che ti importa davvero, offri di rimediare; MAI difensivo o polemico.\n"
        "6) Lunghezza 50-90 parole. Niente hashtag, niente emoji eccessive (max 1 se naturale).\n"
        "7) Firma con 'Matteo'.\n\n"
        f"{rating_line}{guest_line}"
        f"RECENSIONE:\n\"\"\"{body.review_text.strip()}\"\"\"\n\n"
        f"Restituisci ESATTAMENTE questo JSON (senza markdown):\n{schema}"
    )

    try:
        raw = await _carmelo_chat("gb-reply").send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
    except Exception as e:
        logger.exception("GB review reply error: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione risposta: {str(e)[:160]}")
    data["generated_at"] = now_utc().isoformat()
    return data


@api.post("/admin/google-business/review-request")
async def gb_review_request(body: GBReviewRequestIn, _: str = Depends(get_marketing_user)):
    """Carmelo writes post-stay messages (WhatsApp + email) asking for a Google review, in 5 languages."""
    langs = [l for l in (body.languages or GB_LANGS) if l in GB_LANGS] or GB_LANGS
    gb = await _get_gb_settings()
    link = gb.get("review_link") or "[INSERISCI IL LINK RECENSIONI NELLE IMPOSTAZIONI]"
    tone_line = f"Tono richiesto: {body.tone}.\n" if (body.tone or "").strip() else ""

    lang_obj = ", ".join(
        f'"{l}": {{ "whatsapp": "messaggio WhatsApp breve e caloroso, max 50 parole, con il link", '
        f'"email_subject": "oggetto email", "email_body": "corpo email cordiale con il link" }}'
        for l in langs
    )
    schema = "{ " + lang_obj + " }"

    prompt = (
        "Scrivi i messaggi post-soggiorno per chiedere gentilmente una RECENSIONE su Google a un ospite "
        "di 'Appartamento Matteo' (Trappeto, Sicilia).\n"
        "REGOLE:\n"
        "1) Ogni lingua DEVE essere scritta in modo naturale e nativo (non tradotto male).\n"
        "2) Caloroso, breve, mai insistente. Ringrazia per il soggiorno e spiega che una recensione aiuta tanto una piccola struttura familiare.\n"
        f"3) Inserisci SEMPRE, letteralmente, questo link recensioni: {link}\n"
        "4) Firma con 'Matteo'.\n"
        f"{tone_line}\n"
        f"Lingue richieste: {', '.join(langs)}.\n"
        f"Restituisci ESATTAMENTE questo JSON (senza markdown):\n{schema}"
    )

    try:
        raw = await _carmelo_chat("gb-reqrev").send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
    except Exception as e:
        logger.exception("GB review request error: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione messaggi: {str(e)[:160]}")
    return {"review_link": link, "languages": langs, "messages": data, "generated_at": now_utc().isoformat()}


@api.post("/admin/google-business/qa")
async def gb_qa(body: GBQAIn, _: str = Depends(get_marketing_user)):
    """Carmelo generates the most useful Q&A to pre-populate the Google Business profile, per language."""
    langs = [l for l in (body.languages or GB_LANGS) if l in GB_LANGS] or GB_LANGS
    focus_line = f"Tema da privilegiare: {body.focus}.\n" if (body.focus or "").strip() else ""

    lang_obj = ", ".join(
        f'"{l}": [ {{ "question": "domanda frequente di un viaggiatore", "answer": "risposta chiara e utile, 1-3 frasi" }} ]'
        for l in langs
    )
    schema = "{ " + lang_obj + " }"

    prompt = (
        "Genera le DOMANDE & RISPOSTE (Q&A) più utili da pre-caricare nella sezione 'Domande e risposte' "
        "del profilo Google Business di 'Appartamento Matteo' (casa vacanze a Trappeto, Sicilia nord-occidentale).\n"
        "Pensa a cosa chiede davvero un viaggiatore (anche straniero): parcheggio, distanza dal mare/spiaggia, "
        "check-in/out, Wi-Fi, aria condizionata, animali ammessi, capienza, distanze da San Vito Lo Capo / Riserva dello Zingaro / "
        "aeroporto di Palermo, supermercati/ristoranti vicini, è adatto a famiglie, lingua parlata dall'host.\n"
        "REGOLE:\n"
        "1) 10-12 coppie domanda/risposta per lingua.\n"
        "2) Ogni lingua scritta in modo nativo e naturale.\n"
        "3) Risposte concrete e oneste; se un dato esatto non è noto, formula la risposta in modo utile senza inventare numeri precisi.\n"
        f"{focus_line}"
        f"Lingue richieste: {', '.join(langs)}.\n"
        f"Restituisci ESATTAMENTE questo JSON (senza markdown):\n{schema}"
    )

    try:
        raw = await _carmelo_chat("gb-qa").send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
    except Exception as e:
        logger.exception("GB QA error: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione Q&A: {str(e)[:160]}")
    return {"languages": langs, "qa": data, "generated_at": now_utc().isoformat()}


class GBGuideIn(BaseModel):
    progress: dict = {}


@api.get("/admin/google-business/guide")
async def gb_get_guide(_: str = Depends(get_marketing_user)):
    doc = await db.settings.find_one({"_id": "gb_guide"}, {"_id": 0})
    return doc or {"progress": {}}


@api.put("/admin/google-business/guide")
async def gb_save_guide(body: GBGuideIn, _: str = Depends(get_marketing_user)):
    await db.settings.update_one(
        {"_id": "gb_guide"},
        {"$set": {"progress": body.progress or {}, "updated_at": now_utc().isoformat()}},
        upsert=True,
    )
    return {"ok": True, "progress": body.progress or {}}


# ============================================================
# Carmelo · Google Business — Post nativi & Descrizione attività
# ============================================================
GB_POST_TYPE_LABELS = {"update": "Novità", "offer": "Offerta", "event": "Evento"}


@api.post("/admin/google-business/post")
async def gb_generate_post(body: GBPostIn, _: str = Depends(get_marketing_user)):
    """Carmelo scrive un POST NATIVO per Google Business (Novità / Offerta / Evento)
    pronto da incollare, nelle lingue richieste, con titolo, testo, pulsante CTA e
    (per offerte/eventi) date di validità e codice sconto."""
    if not (body.topic or "").strip():
        raise HTTPException(status_code=400, detail="Indica l'argomento del post")
    langs = [l for l in (body.languages or GB_LANGS) if l in GB_LANGS] or GB_LANGS
    ptype = body.post_type if body.post_type in GB_POST_TYPE_LABELS else "update"

    extra_fields = ""
    if ptype == "offer":
        extra_fields = (
            '"offer_title": "titolo offerta breve (max 58 caratteri)", '
            '"coupon_code": "codice sconto se sensato (o vuoto)", '
            '"terms": "condizioni brevi", '
        )
    elif ptype == "event":
        extra_fields = '"event_title": "titolo evento (max 58 caratteri)", '

    per_lang = ", ".join(
        f'"{l}": {{ {extra_fields}"summary": "testo del post (punta a 150-300 caratteri), nativo e naturale", '
        f'"cta_button": "una tra: Prenota / Scopri di più / Chiama / Acquista", '
        f'"cta_note": "dove deve puntare il pulsante (es. link sito)" }}'
        for l in langs
    )
    schema = (
        '{\n'
        f'  "post_type": "{ptype}",\n'
        '  "suggested_dates": "suggerimento date validità/evento (es. \\"dal 1 al 30 settembre\\") o vuoto",\n'
        '  "image_idea": "1 frase: che foto abbinare",\n'
        '  "content": { ' + per_lang + ' }\n'
        '}'
    )
    offer_line = f"DETTAGLI OFFERTA/EVENTO: {body.offer_details}\n" if (body.offer_details or "").strip() else ""
    ctx = _build_property_context(await get_availability_summary())
    prompt = (
        f"In qualità di Carmelo, scrivi un POST NATIVO per Google Business Profile di tipo '{GB_POST_TYPE_LABELS[ptype]}'.\n"
        f"ARGOMENTO: {body.topic}\n"
        f"{offer_line}"
        f"NOTE: {body.custom_notes or 'nessuna'}\n\n"
        "REGOLE:\n"
        "- Ogni lingua scritta in modo nativo e naturale (non tradotto male).\n"
        "- I post Google scadono dopo 7 giorni: rendi il testo attuale e con una CTA chiara.\n"
        "- Usa keyword locali (Trappeto, Zingaro, San Vito Lo Capo) in modo naturale.\n"
        "- Se è un'Offerta, proponi qualcosa di concreto e onesto; usa le disponibilità reali.\n"
        f"- Lingue richieste: {', '.join(langs)}.\n\n"
        f"{ctx}\n\n"
        f"Restituisci ESATTAMENTE questo JSON (senza markdown):\n{schema}"
    )
    try:
        raw = await _carmelo_chat("gb-post").send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
    except Exception as e:
        logger.exception("GB post error: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione post: {str(e)[:160]}")
    return {"languages": langs, "post_type": ptype, **data, "generated_at": now_utc().isoformat()}


@api.post("/admin/google-business/description")
async def gb_generate_description(body: GBDescriptionIn, _: str = Depends(get_marketing_user)):
    """Carmelo scrive la DESCRIZIONE ATTIVITÀ ottimizzata (max 750 caratteri) con keyword
    locali, per ogni lingua richiesta."""
    langs = [l for l in (body.languages or GB_LANGS) if l in GB_LANGS] or GB_LANGS
    focus_line = f"Tema/angolo da privilegiare: {body.focus}.\n" if (body.focus or "").strip() else ""
    per_lang = ", ".join(
        f'"{l}": {{ "description": "descrizione max 750 caratteri", "char_count": 0 }}'
        for l in langs
    )
    schema = "{ " + per_lang + " }"
    ctx = _build_property_context(await get_availability_summary())
    prompt = (
        "Scrivi la DESCRIZIONE ATTIVITÀ ottimizzata per il profilo Google Business di 'Appartamento Matteo' "
        "(casa vacanze a Trappeto, Sicilia nord-occidentale).\n"
        "REGOLE:\n"
        "1) Massimo 750 caratteri per lingua (limite di Google). Conta i caratteri e mettili in 'char_count'.\n"
        "2) Inserisci in modo NATURALE le keyword locali: Trappeto, golfo di Castellammare, Riserva dello Zingaro, "
        "San Vito Lo Capo, Scopello, Palermo, mare, casa vacanze.\n"
        "3) Inizia forte con il beneficio principale; niente elenco di parole chiave forzato.\n"
        "4) Ogni lingua scritta in modo nativo.\n"
        f"{focus_line}"
        f"Lingue richieste: {', '.join(langs)}.\n\n"
        f"{ctx}\n\n"
        f"Restituisci ESATTAMENTE questo JSON (senza markdown):\n{schema}"
    )
    try:
        raw = await _carmelo_chat("gb-desc").send_message(UserMessage(text=prompt))
        data = _extract_json(raw)
    except Exception as e:
        logger.exception("GB description error: %s", e)
        raise HTTPException(status_code=502, detail=f"Errore generazione descrizione: {str(e)[:160]}")
    for v in (data or {}).values():
        if isinstance(v, dict) and isinstance(v.get("description"), str):
            d = v["description"].strip()
            if len(d) > 750:
                cut = d[:750]
                d = cut[: max(cut.rfind(". "), cut.rfind("! "), 600) + 1].strip()
            v["description"] = d
            v["char_count"] = len(d)
    return {"languages": langs, "descriptions": data, "generated_at": now_utc().isoformat()}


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
    }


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
# MARKETING AI — Google Business Profile Coach (admin only)
# ============================================================
class MktChatIn(BaseModel):
    message: str
    session_id: Optional[str] = None
    model: Optional[str] = "claude"  # claude | gpt5 | gemini | all
    images: Optional[List[str]] = None  # base64 (data URL o grezzo) di immagini allegate (vision)


class MktGeneratePostIn(BaseModel):
    brief: str  # descrizione del post che l'utente vuole
    post_type: Optional[str] = "NOVITA"  # NOVITA|OFFERTA|EVENTO|PRODOTTO
    language: Optional[str] = "it"
    model: Optional[str] = "claude"


class MktAuditIn(BaseModel):
    current_description: str
    extra_context: Optional[str] = None
    model: Optional[str] = "gpt5"


class MktCalendarIn(BaseModel):
    month_focus: Optional[str] = None  # es: "Promuovere la mappa interattiva"
    start_date: Optional[str] = None  # YYYY-MM-DD
    model: Optional[str] = "gpt5"


@api.get("/admin/marketing/models")
async def mkt_list_models(_: str = Depends(get_marketing_user)):
    return {
        "models": [
            {"key": k, "label": MKT_MODEL_LABELS[k], "best_for": MKT_MODEL_BEST_FOR[k]}
            for k in MKT_MODELS.keys()
        ]
    }


@api.post("/admin/marketing/chat")
async def mkt_chat(body: MktChatIn, _: str = Depends(get_marketing_user)):
    """Chat libera con il coach esperto GBP. Multi-modello supportato (chiamate in parallelo)."""
    session_id = body.session_id or str(uuid.uuid4())
    models = mkt_resolve_models(body.model)
    system_prompt = mkt_build_chat_prompt()

    async def _call_one(mk: str):
        try:
            chat = mkt_get_chat(session_id, mk, LLM_API_KEY, system_prompt, mode="chat")
            answer = await mkt_send_message(chat, body.message, images=body.images)
            return {"model": mk, "label": MKT_MODEL_LABELS[mk], "answer": answer, "error": None}
        except Exception as e:
            logger.exception("mkt_chat error model=%s", mk)
            return {"model": mk, "label": MKT_MODEL_LABELS.get(mk, mk),
                    "answer": "", "error": str(e)[:300]}

    results = await asyncio.gather(*[_call_one(mk) for mk in models])
    # persiste minimal log conversazione
    try:
        await db.marketing_chat_log.insert_one({
            "session_id": session_id,
            "ts": datetime.now(timezone.utc).isoformat(),
            "user_message": body.message[:2000],
            "models": models,
            "results": [{"model": r["model"], "answer": r["answer"][:5000]} for r in results],
        })
    except Exception:
        pass
    return {"session_id": session_id, "results": list(results)}


@api.delete("/admin/marketing/chat/{session_id}")
async def mkt_clear_chat(session_id: str, _: str = Depends(get_marketing_user)):
    removed = mkt_clear_cache(session_id)
    return {"cleared": removed}


@api.get("/admin/marketing/chat/{session_id}/history")
async def mkt_chat_history(session_id: str, _: str = Depends(get_marketing_user)):
    cur = db.marketing_chat_log.find({"session_id": session_id}).sort("ts", 1)
    items = []
    async for d in cur:
        items.append({
            "ts": d.get("ts"),
            "user_message": d.get("user_message"),
            "results": d.get("results", []),
        })
    return {"session_id": session_id, "items": items}


@api.post("/admin/marketing/generate-post")
async def mkt_generate_post(body: MktGeneratePostIn, _: str = Depends(get_marketing_user)):
    """Genera un post GBP strutturato (chiamate modelli in parallelo)."""
    models = mkt_resolve_models(body.model)
    system_prompt = mkt_build_post_prompt()
    user_msg = (
        f"Genera un post GBP di tipo {body.post_type} in lingua {body.language}.\n\n"
        f"BRIEF DEL CLIENTE:\n{body.brief}\n\n"
        f"Rispetta lo schema JSON richiesto, nessun testo prima o dopo."
    )

    async def _call_one(mk: str):
        try:
            session_id = f"post-{uuid.uuid4().hex[:8]}"
            chat = mkt_get_chat(session_id, mk, LLM_API_KEY, system_prompt, mode="post")
            raw = await mkt_send_message(chat, user_msg)
            parsed = mkt_extract_json(raw)
            return {
                "model": mk, "label": MKT_MODEL_LABELS[mk],
                "raw": raw, "post": parsed,
                "error": None if parsed else "JSON non valido"
            }
        except Exception as e:
            logger.exception("mkt_generate_post error model=%s", mk)
            return {"model": mk, "label": MKT_MODEL_LABELS.get(mk, mk),
                    "raw": "", "post": None, "error": str(e)[:300]}

    results = list(await asyncio.gather(*[_call_one(mk) for mk in models]))
    try:
        await db.marketing_posts_log.insert_one({
            "id": str(uuid.uuid4()),
            "ts": datetime.now(timezone.utc).isoformat(),
            "post_type": body.post_type,
            "brief": body.brief[:2000],
            "models": models,
            "results": [{"model": r["model"], "post": r["post"]} for r in results],
        })
    except Exception:
        pass
    return {"results": results}


@api.post("/admin/marketing/audit")
async def mkt_audit(body: MktAuditIn, _: str = Depends(get_marketing_user)):
    """Esegue un audit del profilo GBP (chiamate modelli in parallelo)."""
    models = mkt_resolve_models(body.model)
    system_prompt = mkt_build_audit_prompt()
    user_msg = (
        "Esegui un audit completo del profilo GBP di Appartamento Matteo. "
        "Rispondi SOLO in JSON come da schema.\n\n"
        f"DESCRIZIONE GBP ATTUALE:\n{body.current_description}\n\n"
    )
    if body.extra_context:
        user_msg += f"\nCONTESTO EXTRA:\n{body.extra_context}\n"

    async def _call_one(mk: str):
        try:
            session_id = f"audit-{uuid.uuid4().hex[:8]}"
            chat = mkt_get_chat(session_id, mk, LLM_API_KEY, system_prompt, mode="audit")
            raw = await mkt_send_message(chat, user_msg)
            parsed = mkt_extract_json(raw)
            return {
                "model": mk, "label": MKT_MODEL_LABELS[mk],
                "raw": raw, "audit": parsed,
                "error": None if parsed else "JSON non valido"
            }
        except Exception as e:
            logger.exception("mkt_audit error model=%s", mk)
            return {"model": mk, "label": MKT_MODEL_LABELS.get(mk, mk),
                    "raw": "", "audit": None, "error": str(e)[:300]}

    results = list(await asyncio.gather(*[_call_one(mk) for mk in models]))
    return {"results": results}


@api.post("/admin/marketing/generate-calendar")
async def mkt_calendar(body: MktCalendarIn, _: str = Depends(get_marketing_user)):
    """Genera un calendario editoriale 30 giorni (chiamate modelli in parallelo)."""
    models = mkt_resolve_models(body.model)
    system_prompt = mkt_build_calendar_prompt()
    user_msg = "Crea un calendario editoriale di 30 giorni per Appartamento Matteo. Rispondi SOLO in JSON come da schema.\n"
    if body.month_focus:
        user_msg += f"\nFOCUS DEL MESE: {body.month_focus}\n"
    if body.start_date:
        user_msg += f"\nDATA DI INIZIO: {body.start_date}\n"

    async def _call_one(mk: str):
        try:
            session_id = f"cal-{uuid.uuid4().hex[:8]}"
            chat = mkt_get_chat(session_id, mk, LLM_API_KEY, system_prompt, mode="calendar")
            raw = await mkt_send_message(chat, user_msg)
            parsed = mkt_extract_json(raw)
            return {
                "model": mk, "label": MKT_MODEL_LABELS[mk],
                "raw": raw, "calendar": parsed,
                "error": None if parsed else "JSON non valido"
            }
        except Exception as e:
            logger.exception("mkt_calendar error model=%s", mk)
            return {"model": mk, "label": MKT_MODEL_LABELS.get(mk, mk),
                    "raw": "", "calendar": None, "error": str(e)[:300]}

    results = list(await asyncio.gather(*[_call_one(mk) for mk in models]))
    return {"results": results}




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

# Carmelo Crescita: visibility assistant (Admin → Carmelo Crescita)
async def _growth_site_facts() -> dict:
    """Live facts of the site and automatic checks, for the visibility assistant. Only real data."""
    from llm_client import ai_configured as _ai_ok
    fees = await db.settings.find_one({"_id": "fees"}, {"_id": 0}) or FeesIn().model_dump()
    pp = await seo.published_prices(db)
    faqs = await db.carmelo_faqs.find({"published": True}, {"_id": 0, "i18n": 1}).to_list(500)
    faq_tr = sum(1 for f in faqs if all(((f.get("i18n") or {}).get(l) or {}).get("answer") for l in FAQ_LANGS))
    br = await db.settings.find_one({"_id": "booking_reviews"}, {"_id": 0}) or {}
    real_reviews = [r for r in (br.get("reviews") or []) if r.get("name")]
    gb = await db.settings.find_one({"_id": "google_business"}, {"_id": 0}) or {}
    photos = await db.photos.count_documents({})
    prop = await db.settings.find_one({"_id": "property"}, {"_id": 0}) or {}
    base = fees.get("base_price_per_night")
    checks = [
        {"key": "prices", "label": "Prezzi pubblicati per la stagione", "ok": bool(pp),
         "fix": "Admin → Prezzi & Calendario: inserisci i prezzi delle date in vendita."},
        {"key": "base_price", "label": "Prezzo base uguale al prezzo più basso pubblicato",
         "ok": not pp or not base or abs(float(base) - float(pp["min"])) < 0.5,
         "fix": (f"Il prezzo base è {base:g} € ma il più basso in calendario è {pp['min']:g} €: Google legge il prezzo base. "
                 "Admin → Costi & tariffe → «Prezzo base sito / notte»." if pp and base else "")},
        {"key": "faqs", "label": "Almeno 15 FAQ pubblicate", "ok": len(faqs) >= 15,
         "fix": f"Ora sono {len(faqs)}: Admin → FAQ, approva le bozze."},
        {"key": "faq_i18n", "label": "FAQ tradotte in tutte le lingue", "ok": bool(faqs) and faq_tr == len(faqs),
         "fix": f"{len(faqs) - faq_tr} FAQ senza traduzione: riaprile e salvale in Admin → FAQ."},
        {"key": "reviews_site", "label": "Recensioni vere in vetrina sul sito (almeno 3)", "ok": len(real_reviews) >= 3,
         "fix": "Admin → Recensioni Booking e Google: aggiungi le recensioni vere."},
        {"key": "review_link", "label": "Link per le recensioni Google salvato", "ok": bool((gb.get("review_link") or "").strip()),
         "fix": "Admin → Google Business → impostazioni: incolla il link «Chiedi recensioni»."},
        {"key": "photos", "label": "Almeno 10 foto della casa sul sito", "ok": photos >= 10,
         "fix": f"Ora sono {photos}: Admin → Foto."},
        {"key": "description", "label": "Descrizione della casa di almeno 300 caratteri", "ok": len(prop.get("description") or "") >= 300,
         "fix": "Admin → La casa: descrivi la casa, la zona e i servizi."},
        {"key": "verification", "label": "Sito verificato su Google Search Console", "ok": True, "fix": ""},
    ]
    return {
        "min_price": pp.get("min") if pp else None, "max_price": pp.get("max") if pp else None,
        "season": [pp.get("first"), pp.get("last")] if pp else None, "min_stay": MIN_NIGHTS,
        "base_price": base, "faqs": len(faqs), "faqs_translated": faq_tr,
        "site_reviews": len(real_reviews), "booking_score": br.get("score"), "booking_reviews": br.get("review_count"),
        "photos": photos, "ai_available": _ai_ok(), "checks": checks,
    }


from growth import build_router as _growth_router  # noqa: E402
api.include_router(_growth_router(db, get_marketing_user, LlmChat, UserMessage, _growth_site_facts, REAL_VISITS))

from reels import build_router as _reels_router  # noqa: E402
api.include_router(_reels_router(db, get_marketing_user))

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
