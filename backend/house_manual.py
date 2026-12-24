"""House manual for guests ("Manuale della casa").

One settings document holds the Italian texts written by the host, plus Claude translations.
Texts still equal to the starting examples are never shown to guests. Wi-Fi and the way in
are shown only with a valid guest code (same rules as the rest of the guest area).
"""
import asyncio
import copy
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)

DOC_ID = "house_manual"
LANGS = ("en", "es", "fr", "de")
LANG_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German"}
SEED = Path(__file__).parent / "assets" / "seed" / "house_manual.json"

SECTIONS = ("arrivo", "casa", "regole", "rifiuti", "dintorni", "servizi", "itinerari", "faq", "partenza")
PRIVATE = ("wifi_rete", "wifi_password", "wifi_dove", "entrare")
BINS = ("Organico", "Plastica", "Carta", "Vetro", "Indifferenziato")
RULE_ICONS = ("fumo", "luna", "festa", "luce", "ospiti", "regole")
TEXTS = ("benvenuto", "wifi_rete", "wifi_password", "wifi_dove", "checkin", "checkout", "entrare",
         "parcheggio", "pagare", "rifiuti_dove", "saluto")

# The starting examples: while a text equals one of these, guests do not see it.
DEFAULTS: dict = {
    "benvenuto": "Il tuo messaggio di benvenuto per gli ospiti.",
    "wifi_rete": "AppartamentoMatteo",
    "wifi_password": "",
    "wifi_dove": "Dove trovare la password.",
    "checkin": "15:00", "checkout": "10:00",
    "entrare": "Dove trovare le chiavi o la cassetta, e il piano. Il codice lo metti nell'admin del sito.",
    "parcheggio": "Dove lasciare l'auto e se si paga.",
    "pagare": "Cosa pagare all'arrivo e come.",
    "casa": [{"t": t, "p": "Come si usa, in poche righe."} for t in ("Aria condizionata", "Lavatrice", "Piano cottura e forno", "Acqua calda")],
    "regole": [{"i": "fumo", "t": "Vietato fumare in casa"}, {"i": "luna", "t": "Silenzio dalle 22 alle 8"}, {"i": "festa", "t": "Niente feste"}, {"i": "luce", "t": "Spegnere luci e clima quando si esce"}],
    "rifiuti_dove": "Dove si trovano i bidoni e a che ora esporli.",
    "rifiuti_cal": {"1": ["Organico"], "2": ["Plastica"], "3": ["Organico"], "4": ["Carta"], "5": ["Vetro"], "6": ["Organico", "Indifferenziato"], "0": []},
    "dintorni": [{"t": "Spesa", "p": "Supermercato più vicino, orari e distanza."}, {"t": "Farmacia", "p": "Dove si trova e orari."},
                 {"t": "Ristorante consigliato", "p": "Il tuo consiglio e cosa ordinare."}, {"t": "Bar per la colazione", "p": "Il tuo consiglio."}],
    "faq": [{"q": "A che ora posso arrivare e ripartire?", "a": "Check-in dalle 15:00, check-out entro le 10:00. Se vi serve un orario diverso, scriveteci prima."},
            {"q": "Dove lascio l'auto?", "a": "Trovate tutti i dettagli nella sezione Arrivo."},
            {"q": "Ci sono asciugamani e lenzuola?", "a": "Sì, trovate tutto pronto in casa."}],
    "partenza": ["Lasciate le chiavi dove le avete trovate", "Buttate i rifiuti del giorno", "Chiudete le finestre e spegnete il clima", "Controllate di non aver dimenticato nulla"],
    "saluto": "Il tuo messaggio di arrivederci per gli ospiti.",
    "colori": {},
    "nascoste": [],
    "confermati": [],
}
# Older wording of the same examples (before the texts were moved to "voi").
OLD_EXAMPLES = {
    "faq": [{"q": "A che ora posso arrivare e ripartire?", "a": "Check-in dalle 15:00, check-out entro le 10:00. Se ti serve un orario diverso scrivimi prima."},
            {"q": "Dove lascio l'auto?", "a": "Trovi tutti i dettagli nella sezione Arrivo."},
            {"q": "Ci sono asciugamani e lenzuola?", "a": "Sì, trovi tutto pronto in casa."}],
    "partenza": ["Lascia le chiavi dove le hai trovate", "Butta i rifiuti del giorno", "Chiudi finestre e spegni il clima", "Controlla di non aver dimenticato nulla"],
}

MAX_TEXT = 1500
MAX_ITEMS = 30
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3])[:.][0-5]\d$")


def _s(v: Any, n: int = MAX_TEXT) -> str:
    return str(v or "").strip()[:n]


def clean_content(raw: dict) -> dict:
    """Validated copy of what the admin sent (unknown keys dropped, sizes capped)."""
    if not isinstance(raw, dict):
        raise HTTPException(400, "Contenuto non valido")
    c: dict = {}
    for k in TEXTS:
        c[k] = _s(raw.get(k), 200 if k in ("wifi_rete", "wifi_password", "checkin", "checkout") else MAX_TEXT)
    for k in ("checkin", "checkout"):
        if c[k] and not TIME_RE.match(c[k]):
            raise HTTPException(400, "Scrivi gli orari come 15:00")
        c[k] = c[k].replace(".", ":")

    def items(key, fields):
        out = []
        for it in (raw.get(key) or [])[:MAX_ITEMS]:
            if isinstance(it, dict):
                row = {f: _s(it.get(f)) for f in fields}
                if any(row.values()):
                    out.append(row)
        return out

    c["casa"] = items("casa", ("t", "p"))
    c["dintorni"] = items("dintorni", ("t", "p"))
    c["faq"] = items("faq", ("q", "a"))
    c["regole"] = []
    for it in (raw.get("regole") or [])[:MAX_ITEMS]:
        if isinstance(it, dict) and _s(it.get("t")):
            c["regole"].append({"i": it.get("i") if it.get("i") in RULE_ICONS else "regole", "t": _s(it.get("t"))})
    c["partenza"] = [_s(x) for x in (raw.get("partenza") or [])[:MAX_ITEMS] if _s(x)]
    cal = raw.get("rifiuti_cal") or {}
    c["rifiuti_cal"] = {str(d): [b for b in BINS if b in (cal.get(str(d)) or [])] for d in range(7)}
    c["colori"] = {k: v for k, v in (raw.get("colori") or {}).items() if k in SECTIONS and isinstance(v, str) and COLOR_RE.match(v)}
    c["nascoste"] = [k for k in (raw.get("nascoste") or []) if k in SECTIONS]
    c["confermati"] = [k for k in (raw.get("confermati") or []) if k in DEFAULTS]
    return c


def examples_left(c: dict) -> list:
    """Parts still showing an example (hidden from guests until changed or confirmed)."""
    ok = set(c.get("confermati") or [])
    out = []
    for k in DEFAULTS:
        if k in ("colori", "nascoste", "confermati", "wifi_password") or k in ok:
            continue
        val = c.get(k)
        if k in ("casa", "dintorni", "faq"):
            ex = DEFAULTS[k] + OLD_EXAMPLES.get(k, [])
            if any(it in ex for it in val or []):
                out.append(k)
        elif is_example(k, val):
            out.append(k)
    return out


def _norm_cal(cal: dict) -> dict:
    return {str(d): sorted(cal.get(str(d)) or []) for d in range(7)}


def is_example(key: str, value: Any) -> bool:
    if key == "rifiuti_cal":
        return _norm_cal(value or {}) == _norm_cal(DEFAULTS["rifiuti_cal"])
    return value == DEFAULTS.get(key) or value == OLD_EXAMPLES.get(key)


def guest_view(c: dict) -> dict:
    """What guests may see. Examples are removed unless the host marked them as right ("confermati"):
    texts and the calendar while equal to the example, the rules and the check-list while the whole list
    is the example, single example items of La casa, Dintorni and FAQ."""
    v = copy.deepcopy(c)
    ok = set(v.pop("confermati", []) or [])
    for k in TEXTS:
        if k not in ok and v.get(k) and v[k] == DEFAULTS.get(k) and k != "wifi_password":
            v[k] = ""
    for k in ("casa", "dintorni", "faq"):
        if k not in ok:
            examples = DEFAULTS[k] + OLD_EXAMPLES.get(k, [])
            v[k] = [it for it in v.get(k, []) if it not in examples]
    for k in ("regole", "partenza"):
        if k not in ok and is_example(k, v.get(k)):
            v[k] = []
    if "rifiuti_cal" not in ok and is_example("rifiuti_cal", v.get("rifiuti_cal")):
        v["rifiuti_cal"] = {}
    return v


# ---- translations -------------------------------------------------------------------------------
TR_FIELDS = ("benvenuto", "wifi_dove", "entrare", "parcheggio", "pagare", "rifiuti_dove", "saluto")


def flatten(v: dict) -> dict:
    out = {k: v[k] for k in TR_FIELDS if v.get(k)}
    for k, fields in (("casa", "tp"), ("dintorni", "tp"), ("faq", "qa"), ("regole", "t")):
        for i, it in enumerate(v.get(k, [])):
            for f in fields:
                if it.get(f):
                    out[f"{k}.{i}.{f}"] = it[f]
    for i, x in enumerate(v.get("partenza", [])):
        out[f"partenza.{i}"] = x
    return out


def apply_flat(v: dict, flat: dict) -> dict:
    out = copy.deepcopy(v)
    for path, text in flat.items():
        parts = path.split(".")
        try:
            if len(parts) == 1 and parts[0] in TR_FIELDS:
                out[parts[0]] = text
            elif len(parts) == 2 and parts[0] == "partenza":
                out["partenza"][int(parts[1])] = text
            elif len(parts) == 3:
                out[parts[0]][int(parts[1])][parts[2]] = text
        except (KeyError, IndexError, ValueError):
            pass
    return out


# Ready translations of the host's current texts (assets/owner_i18n.json: lang -> {Italian text: translation}).
# Used when Claude has not translated the manual (e.g. no API key): every text found there is shown translated,
# a new or changed text stays in Italian until it is translated.
OWNER_I18N_FILE = Path(__file__).parent / "assets" / "owner_i18n.json"
try:
    OWNER_I18N: dict = json.loads(OWNER_I18N_FILE.read_text(encoding="utf-8"))
except Exception:  # missing or broken file: Italian as before
    OWNER_I18N = {}


def owner_text(text: str, lang: str) -> str:
    return (OWNER_I18N.get(lang) or {}).get(text, text)


def src_hash(flat: dict) -> str:
    return hashlib.sha256(json.dumps(flat, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def build_router(db, get_current_admin, guest_code_access: Callable[[str], Awaitable[Optional[dict]]],
                 LlmChat, UserMessage, now_iso: Callable[[], str]) -> APIRouter:
    r = APIRouter()
    state: dict = {"task": None}

    async def load() -> dict:
        doc = await db.settings.find_one({"_id": DOC_ID})
        if not doc:
            seed = clean_content(json.loads(SEED.read_text(encoding="utf-8"))) if SEED.exists() else clean_content(DEFAULTS)
            doc = {"_id": DOC_ID, "content": seed, "i18n": {}, "updated_at": now_iso()}
            await db.settings.update_one({"_id": DOC_ID}, {"$setOnInsert": doc}, upsert=True)
            doc = await db.settings.find_one({"_id": DOC_ID})
        return doc

    async def translate_one(lang: str, flat: dict) -> dict:
        chat = LlmChat(
            api_key="", session_id=f"manual-i18n-{lang}",
            system_message=(
                f"You translate the house manual of a holiday apartment in Trappeto, Sicily, from Italian to {LANG_NAMES[lang]}. "
                "The text is addressed to the guests, warm and clear. Keep names of places, prices, times, phone numbers and line breaks. "
                "Translate every value and keep every key. Reply ONLY with a JSON object with the same keys."
            ),
        )
        raw = (await chat.send_message(UserMessage(text=json.dumps(flat, ensure_ascii=False))) or "").strip()
        if "{" not in raw:
            raise ValueError(f"no JSON in the reply: {raw[:120]!r}")
        out = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        if not isinstance(out, dict):
            raise ValueError("the reply is not a JSON object")
        good = {k: out[k].strip() for k in flat if isinstance(out.get(k), str) and out[k].strip()}
        if len(good) < len(flat) * 0.8:
            raise ValueError(f"only {len(good)} of {len(flat)} texts translated")
        # A text the model skipped stays in Italian rather than losing the whole language.
        return {k: good.get(k, v) for k, v in flat.items()}

    async def translate_pending() -> int:
        doc = await load()
        flat = flatten(guest_view(doc["content"]))
        h = src_hash(flat)
        done = 0
        errors: dict = {}
        for lang in LANGS:
            cur = (doc.get("i18n") or {}).get(lang) or {}
            if cur.get("src") == h:
                continue
            try:
                tr = await translate_one(lang, flat) if flat else {}
            except Exception as e:
                logger.warning("Manual translation %s failed: %s", lang, e)
                errors[lang] = f"{type(e).__name__}: {e}"[:300]
                continue
            # Save only if the Italian text did not change meanwhile.
            res = await db.settings.update_one({"_id": DOC_ID, "content": doc["content"]},
                                               {"$set": {f"i18n.{lang}": {"src": h, "flat": tr, "at": now_iso()}}})
            done += res.modified_count
        # The last problem is shown to the host in the admin page.
        await db.settings.update_one({"_id": DOC_ID}, {"$set": {"i18n_error": errors or None}})
        return done

    def spawn():
        t = state.get("task")
        if t and not t.done():
            state["again"] = True
            return

        async def run():
            while True:
                state["again"] = False
                try:
                    await translate_pending()
                except Exception as e:
                    logger.warning("Manual translations failed: %s", e)
                if not state.get("again"):
                    break
        state["task"] = asyncio.create_task(run())

    def status(doc: dict) -> dict:
        h = src_hash(flatten(guest_view(doc["content"])))
        return {lang: ((doc.get("i18n") or {}).get(lang) or {}).get("src") == h for lang in LANGS}

    @r.get("/manual")
    async def public_manual(lang: str = "it", code: Optional[str] = None):
        doc = await load()
        v = guest_view(doc["content"])
        lang = (lang or "it")[:2].lower()
        translated = "it"
        if lang in LANGS:
            tr = (doc.get("i18n") or {}).get(lang) or {}
            flat = flatten(v)
            if tr.get("src") == src_hash(flat):
                v = apply_flat(v, tr.get("flat") or {})
                translated = lang
            else:
                ready = {k: owner_text(t, lang) for k, t in flat.items() if owner_text(t, lang) != t}
                if ready:
                    v = apply_flat(v, ready)
                    translated = lang
        acc = await guest_code_access(code) if code else None
        if not acc:
            for k in PRIVATE:
                v.pop(k, None)
        else:
            v.pop("wifi_password", None) if not v.get("wifi_password") else None
        v["sezioni"] = [k for k in SECTIONS if k not in v.pop("nascoste", [])]
        return {"content": v, "lang": translated, "unlocked": bool(acc),
                "expires_at": acc["expires_at"] if acc else None, "updated_at": doc.get("updated_at")}

    @r.get("/manual/code-start")
    async def code_start(code: str = ""):
        """When a guest opens a link whose code is not active yet: from when it will be (else null)."""
        c = (code or "").strip().upper()[:40]
        doc = await db.discount_codes.find_one({"code": c, "active": True, "type": "ai_access"}, {"_id": 0, "starts_at": 1}) if c else None
        try:
            later = datetime.fromisoformat(doc["starts_at"]) > datetime.fromisoformat(now_iso())
        except Exception:  # no code, or a code without a start time
            later = False
        return {"starts_at": doc["starts_at"] if later else None}

    @r.get("/admin/manual")
    async def admin_get(_: str = Depends(get_current_admin)):
        doc = await load()
        c = doc["content"]
        return {"content": c, "defaults": DEFAULTS,
                "examples": examples_left(c),
                "translations": status(doc), "translation_error": doc.get("i18n_error"), "updated_at": doc.get("updated_at")}

    class ManualIn(BaseModel):
        content: dict

    @r.put("/admin/manual")
    async def admin_put(body: ManualIn, _: str = Depends(get_current_admin)):
        c = clean_content(body.content)
        await db.settings.update_one({"_id": DOC_ID}, {"$set": {"content": c, "updated_at": now_iso()}}, upsert=True)
        spawn()
        return await admin_get(_)

    @r.post("/admin/manual/translate")
    async def admin_translate(_: str = Depends(get_current_admin)):
        n = await translate_pending()
        doc = await load()
        return {"translated": n, "translations": status(doc), "translation_error": doc.get("i18n_error")}

    async def on_start():
        state["start"] = asyncio.current_task()  # kept referenced so it is not dropped while waiting
        await asyncio.sleep(30)
        try:
            await load()
            spawn()
        except Exception as e:
            logger.warning("Manual start failed: %s", e)

    r.on_start = on_start  # type: ignore[attr-defined]
    return r
