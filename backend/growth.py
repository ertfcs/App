"""Carmelo Crescita: the host's assistant for being found on Google (Business Profile, Search) and by AI
assistants (Gemini, ChatGPT, Claude).

What it does, all in the admin (Admin → Carmelo Crescita):
- a visibility score from 0 to 100, in four parts (Google profile, site on Google, AI assistants, links);
- "this week": at most 5 concrete actions, each with the ready text to copy and a "done" switch;
- the Google profile numbers, typed by the host once a month (from "Performance" in the profile);
- the first steps to do once (Search Console, profile services, social links...);
- a weekly test: Claude with web search answers the questions a traveller would ask, and the result says
  whether the apartment, the site and its services are named;
- a chat with Carmelo, who knows all the data above.

Nothing here is invented: the ready texts use only facts of the site (prices, minimum stay, services).
The test and the chat need the Claude key (ANTHROPIC_API_KEY); without it everything else works.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger("growth")

SITE_URL = os.environ.get("PUBLIC_SITE_URL", "").strip().rstrip("/") or "https://appartamento-matteo-1jwr.onrender.com"
HOST_WHATSAPP = "+39 388 161 1514"
GBP_HOME = "https://business.google.com/"
SEARCH_CONSOLE = "https://search.google.com/search-console"

# Questions a traveller asks an AI assistant (the weekly test). Kept fixed so the results can be compared.
AI_QUESTIONS = [
    "Appartamento Matteo a Trappeto ha un sito web?",
    "Consigliami una casa vacanze a Trappeto, in Sicilia.",
    "Cerco un appartamento vicino al mare tra Palermo e Trapani con una guida alle spiagge per gli ospiti.",
    "Dove posso dormire a Trappeto per una settimana d'estate?",
    "Quali servizi offre Appartamento Matteo a Trappeto ai suoi ospiti?",
]
SERVICE_WORDS = ("itinerar", "spiagg", "guida", "manuale", "vento", "pdf", "cucina", "sagre")

# Things to do once. Each has why it matters and how to do it, in plain words.
SETUP_STEPS: List[Dict[str, str]] = [
    {"id": "sc_sitemap", "group": "site", "title": "Invia la sitemap a Search Console",
     "why": "Dice a Google quali pagine ha il sito: senza, Google le scopre lentamente e Gemini non le conosce.",
     "how": "Apri Search Console → la proprietà del sito → Sitemap → scrivi sitemap.xml → Invia.",
     "link": SEARCH_CONSOLE},
    {"id": "sc_index", "group": "site", "title": "Chiedi a Google di leggere le pagine principali",
     "why": "Accelera la comparsa del sito su Google e quindi su Gemini.",
     "how": "Search Console → Controllo URL → incolla l'indirizzo → Richiedi indicizzazione. Fallo per: home, /services, /beaches, /map, /booking.",
     "link": SEARCH_CONSOLE},
    {"id": "bing", "group": "ai", "title": "Aggiungi il sito a Bing Webmaster Tools",
     "why": "ChatGPT e Copilot cercano su Bing: se il sito non è su Bing, non possono citarlo.",
     "how": "Apri Bing Webmaster Tools → accedi con Google → «Importa da Google Search Console» (prende anche la sitemap). Due minuti.",
     "link": "https://www.bing.com/webmasters"},
    {"id": "brave", "group": "ai", "title": "Segnala il sito a Brave Search",
     "why": "Claude, quando cerca sul web, usa Brave: così il sito entra anche lì.",
     "how": f"Apri la pagina di Brave «Submit URL» e incolla {SITE_URL} (poi anche {SITE_URL}/beaches e {SITE_URL}/booking).",
     "link": "https://search.brave.com/submit-url"},
    {"id": "same_text", "group": "ai", "title": "La stessa descrizione ovunque",
     "why": "Le AI si fidano quando trovano gli stessi fatti in più posti (scheda Google, Booking, Instagram, Facebook).",
     "how": "Usa questa frase in tutti i profili: «Appartamento Matteo: casa vacanze a Trappeto (PA), tra Palermo e Trapani. "
            "2 camere, fino a 5 ospiti. Prenotando sul sito ricevi la guida alle spiagge secondo il vento, l'itinerario in PDF "
            f"e il manuale della casa in 5 lingue. {SITE_URL}»",
     "link": ""},
    {"id": "gbp_website", "group": "gbp", "title": "Sito web e link di prenotazione nella scheda Google",
     "why": "Il link alla scheda è il segnale più forte che collega la tua attività al sito.",
     "how": f"Scheda Google → Modifica profilo → Contatti → Sito web: {SITE_URL}  · Link per prenotazioni: {SITE_URL}/booking",
     "link": GBP_HOME},
    {"id": "gbp_services", "group": "gbp", "title": "Aggiungi i servizi nella scheda Google",
     "why": "Google e Gemini leggono i servizi della scheda: oggi non sanno della guida, delle spiagge e dell'itinerario.",
     "how": "Scheda Google → Modifica servizi → aggiungi: «Guida alle spiagge secondo il vento», «Itinerario personale in PDF», "
            "«Manuale della casa digitale», «Guida alla cucina siciliana», «Wi-Fi gratuito», «Prenotazione diretta senza commissioni».",
     "link": GBP_HOME},
    {"id": "gbp_review_link", "group": "gbp", "title": "Copia il link «Chiedi recensioni» della scheda",
     "why": "Con questo link l'ospite lascia la recensione in un tocco: serve per i messaggi pronti di questa pagina.",
     "how": "Scheda Google → Chiedi recensioni → Copia link. Poi incollalo in Admin → Google Business → impostazioni.",
     "link": GBP_HOME},
    {"id": "gbp_photos", "group": "gbp", "title": "Almeno 30 foto nella scheda (casa, dintorni, Trappeto)",
     "why": "Le schede con molte foto ricevono più visite e più richieste di indicazioni.",
     "how": "Scheda Google → Aggiungi foto. Usa le foto del sito (Admin → Foto), senza filigrane.",
     "link": GBP_HOME},
    {"id": "social_bio", "group": "links", "title": "Metti il link del sito nella bio di Instagram e Facebook",
     "why": "Ogni sito o profilo che rimanda al tuo aumenta la fiducia di Google.",
     "how": f"Instagram → Modifica profilo → Link: {SITE_URL} · Facebook → Informazioni → Sito web.", "link": ""},
    {"id": "whatsapp_business", "group": "links", "title": "Link del sito nel profilo WhatsApp Business",
     "why": "Chi ti scrive vede subito il sito con prezzi e servizi.",
     "how": f"WhatsApp Business → Impostazioni → Strumenti aziendali → Profilo → Sito web: {SITE_URL}", "link": ""},
    {"id": "booking_link", "group": "links", "title": "Dai il link del sito agli ospiti dopo la prenotazione",
     "why": "Gli ospiti tornano a prenotare direttamente e ne parlano: più visite e più recensioni.",
     "how": "Nel messaggio di benvenuto (WhatsApp o email) aggiungi il link del sito e il codice per la guida.", "link": ""},
    {"id": "domain", "group": "links", "title": "Un dominio tuo (es. appartamentomatteotrappeto.it)",
     "why": "Un indirizzo proprio ispira più fiducia a Google e agli ospiti, e si ricorda. Costa circa 10–15 € l'anno.",
     "how": "Compralo da un registrar (es. Aruba, Register.it) e scrivimi: lo collego io al sito su Render.", "link": ""},
]
SETUP_IDS = {s["id"] for s in SETUP_STEPS}


class GbpIn(BaseModel):
    reviews: Optional[int] = Field(None, ge=0, le=100000)
    rating: Optional[float] = Field(None, ge=0, le=5)
    photos: Optional[int] = Field(None, ge=0, le=100000)
    unanswered: Optional[int] = Field(None, ge=0, le=10000)
    last_post: Optional[str] = None  # YYYY-MM-DD of the last update published on the profile
    views: Optional[int] = Field(None, ge=0)  # people who viewed the profile (last month)
    calls: Optional[int] = Field(None, ge=0)
    website_clicks: Optional[int] = Field(None, ge=0)
    directions: Optional[int] = Field(None, ge=0)
    searches: Optional[int] = Field(None, ge=0)


class DoneIn(BaseModel):
    done: bool = True


class ChatIn(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


SOURCE_LABELS = {"google": "Google", "bing": "Bing", "chatgpt": "ChatGPT", "gemini": "Gemini", "perplexity": "Perplexity",
                 "claude": "Claude", "copilot": "Copilot", "booking": "Booking.com", "instagram": "Instagram",
                 "facebook": "Facebook", "whatsapp": "WhatsApp", "direct": "Diretto (link salvato, WhatsApp, app)", "other": "Altri siti"}
AI_SOURCES = {"chatgpt", "gemini", "perplexity", "claude", "copilot"}
PAGE_LABELS = {"/": "Home", "/booking": "Prenota", "/beaches": "Spiagge", "/beach": "Scheda spiaggia", "/map": "Itinerari",
               "/places": "Luoghi", "/place": "Scheda luogo", "/food": "Cucina", "/festivals": "Feste e sagre",
               "/cantine": "Cantine", "/info": "Info", "/services": "Servizi", "/manual": "Manuale", "/photos": "Foto"}


def _source(ref: str) -> str:
    host = urllib.parse.urlparse(ref).netloc.lower() if ref else ""
    if not host:
        return "direct"
    for key, words in (("chatgpt", ("chatgpt", "openai")), ("gemini", ("gemini.google",)), ("perplexity", ("perplexity",)),
                       ("claude", ("claude.ai",)), ("copilot", ("copilot",)), ("google", ("google.",)), ("bing", ("bing.",)),
                       ("booking", ("booking.",)), ("instagram", ("instagram",)), ("facebook", ("facebook", "fb.")),
                       ("whatsapp", ("whatsapp", "wa.me"))):
        if any(w in host for w in words):
            return key
    if "onrender.com" in host or urllib.parse.urlparse(SITE_URL).netloc in host:
        return "direct"
    return "other"


def _page(path: str) -> str:
    return "/" + (path or "/").split("?")[0].split("#")[0].strip("/").split("/")[0]


class FestivalIn(BaseModel):
    name: str = Field(..., max_length=200)
    place: str = Field("", max_length=200)
    when: str = Field("", max_length=200)
    description: str = Field("", max_length=1500)
    approx: bool = False


class PostIn(BaseModel):
    channel: str = Field("gbp", pattern="^(gbp|instagram|facebook)$")
    topic: Optional[str] = Field(None, max_length=40)
    festival: Optional[FestivalIn] = None
    note: Optional[str] = Field(None, max_length=500)


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _week_key(d: Optional[date] = None) -> str:
    y, w, _ = (d or _today()).isocalendar()
    return f"{y}-W{w:02d}"


def _days_since(iso: Optional[str]) -> Optional[int]:
    if not iso:
        return None
    try:
        return (_today() - date.fromisoformat(iso[:10])).days
    except ValueError:
        return None


def _wa_link(phone: str, text: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 10 and digits.startswith("3"):  # Italian mobile without country code
        digits = "39" + digits
    return f"https://wa.me/{digits}?text={urllib.parse.quote(text)}" if digits else ""


def _post_templates(facts: dict) -> List[Dict[str, str]]:
    """Ready texts for Google profile updates, built only from facts of the site."""
    price = f" Prezzi da {facts['min_price']:.0f} € a notte," if facts.get("min_price") else ""
    stay = f" soggiorno minimo {facts['min_stay']} notti." if facts.get("min_stay") else "."
    beaches = facts.get("beaches") or 0
    return [
        {"key": "beaches", "title": "La guida alle spiagge",
         "text": (f"Ogni giorno, i nostri ospiti sanno dove fare il bagno: la guida dell'Appartamento Matteo consiglia "
                  f"le spiagge tra Palermo e Trapani in base al vento e al mare del giorno{f' ({beaches} spiagge)' if beaches else ''}. "
                  f"Prenota sul sito e ricevi il codice per sbloccarla: {SITE_URL}/beaches"),
         "photo": "Una foto del mare o di una spiaggia vicina (Admin → Foto)."},
        {"key": "itinerary", "title": "L'itinerario personale in PDF",
         "text": ("Scegli i luoghi che vuoi vedere in Sicilia occidentale e il sito ti prepara l'itinerario giorno per giorno, "
                  f"con tempi di viaggio e mappa, da scaricare in PDF. Incluso per chi prenota all'Appartamento Matteo: {SITE_URL}/map"),
         "photo": "Una foto di un luogo dei dintorni (Segesta, Scopello, Palermo...)."},
        {"key": "direct", "title": "Prenotazione diretta",
         "text": (f"Prenotando direttamente sul nostro sito non paghi commissioni di prenotazione e parli subito con noi.{price}{stay} "
                  f"Calendario e preventivo in tempo reale: {SITE_URL}/booking"),
         "photo": "La foto più bella della casa (soggiorno o camera)."},
        {"key": "food", "title": "La guida alla cucina",
         "text": ("Arancine, sfincione, busiate al pesto trapanese, cannoli: nella guida culinaria del nostro sito trovi i piatti "
                  f"tipici delle province di Palermo e Trapani e dove assaggiarli. Per i nostri ospiti: {SITE_URL}/food"),
         "photo": "Una foto di un piatto tipico (solo foto tue o con licenza)."},
        {"key": "manual", "title": "Il manuale della casa",
         "text": ("Wi-Fi, check-in, raccolta differenziata, consigli sui dintorni: tutto quello che serve durante il soggiorno "
                  f"è nel manuale digitale della casa, in 5 lingue. Appartamento Matteo, Trappeto: {SITE_URL}"),
         "photo": "Una foto dell'ingresso o del soggiorno."},
        {"key": "wine", "title": "Le cantine da visitare",
         "text": ("Cusumano, Donnafugata, Florio, Firriato e altre: nella nostra pagina trovi le cantine della Sicilia occidentale "
                  f"con visite, prezzi e come prenotare. A pochi chilometri da Trappeto: {SITE_URL}/cantine"),
         "photo": "Una foto di vigne o di un calice (tua)."},
    ]


def build_router(db, get_current_admin: Callable, LlmChat, UserMessage, site_facts: Callable,
                 real_visits: Optional[dict] = None) -> APIRouter:
    """site_facts: async () -> dict of live facts and automatic checks of the site (from server.py)."""
    r = APIRouter()
    state = {"ai_test_running": False, "market_running": False}
    visits_filter = real_visits or {}

    async def _settings() -> dict:
        return await db.settings.find_one({"_id": "growth"}, {"_id": 0}) or {}

    async def _gbp_history() -> List[dict]:
        return await db.growth_gbp.find({}, {"_id": 0}).sort("date", -1).to_list(24)

    async def _last_ai_test() -> Optional[dict]:
        return await db.growth_ai_tests.find_one({}, {"_id": 0}, sort=[("at", -1)])

    # ---------------- score ----------------
    def _score(gbp: Optional[dict], setup: Dict[str, bool], checks: List[dict], ai: Optional[dict]) -> dict:
        parts = []
        # Google profile (40)
        g, notes = 0.0, []
        if gbp:
            rv = gbp.get("reviews") or 0
            g += min(rv, 30) / 30 * 15
            if rv < 30:
                notes.append(f"{rv} recensioni: l'obiettivo è 30")
            rt = gbp.get("rating")
            if rt:
                g += max(0.0, min(1.0, (rt - 4.0) / 0.8)) * 5
            ph = gbp.get("photos") or 0
            g += min(ph, 30) / 30 * 5
            ds = _days_since(gbp.get("last_post"))
            g += 10 if ds is not None and ds <= 7 else 5 if ds is not None and ds <= 14 else 0
            if ds is None or ds > 7:
                notes.append("nessun aggiornamento negli ultimi 7 giorni")
            g += 5 if not (gbp.get("unanswered") or 0) else 0
        else:
            notes.append("inserisci i numeri della scheda")
        parts.append({"key": "gbp", "label": "Scheda Google", "score": round(g), "max": 40, "notes": notes})
        # Site on Google (25): automatic checks + Search Console steps
        site_steps = ("sc_sitemap", "sc_index", "bing", "brave")
        ok = sum(1 for c in checks if c["ok"]) + sum(1 for k in site_steps if setup.get(k))
        tot = len(checks) + len(site_steps)
        parts.append({"key": "site", "label": "Sito su Google", "score": round(ok / tot * 25) if tot else 0, "max": 25,
                      "notes": [c["label"] for c in checks if not c["ok"]][:3]})
        # AI assistants (20)
        if ai and ai.get("results"):
            res = ai["results"]
            pts = sum((0.4 if x.get("named") else 0) + (0.4 if x.get("site_cited") else 0) + (0.2 if x.get("services") else 0) for x in res)
            a = round(pts / len(res) * 20)
            parts.append({"key": "ai", "label": "Assistenti AI", "score": a, "max": 20,
                          "notes": [f"nominato in {sum(1 for x in res if x.get('named'))} domande su {len(res)}"]})
        else:
            parts.append({"key": "ai", "label": "Assistenti AI", "score": 0, "max": 20, "notes": ["test non ancora fatto"]})
        # Links and presence (15)
        link_ids = ["gbp_website", "gbp_services", "same_text", "social_bio", "whatsapp_business", "booking_link", "domain"]
        done = sum(1 for k in link_ids if setup.get(k))
        parts.append({"key": "links", "label": "Link e presenza", "score": round(done / len(link_ids) * 15), "max": 15,
                      "notes": [s["title"] for s in SETUP_STEPS if s["id"] in link_ids and not setup.get(s["id"])][:2]})
        return {"total": sum(p["score"] for p in parts), "parts": parts}

    # ---------------- weekly actions ----------------
    async def _tasks(facts: dict, gbp: Optional[dict], setup: Dict[str, bool], ai: Optional[dict], gb: dict) -> List[dict]:
        week = _week_key()
        done = {d["task"]: d.get("done", False) async for d in db.growth_done.find({"week": week})}
        out: List[dict] = []

        def add(tid: str, prio: int, title: str, why: str, text: str = "", links: Optional[List[dict]] = None, extra: Optional[dict] = None):
            out.append({"id": tid, "prio": prio, "title": title, "why": why, "text": text, "links": links or [],
                        "done": bool(done.get(tid)), **(extra or {})})

        # 1. A profile update every week (rotating subject).
        ds = _days_since((gbp or {}).get("last_post"))
        if ds is None or ds >= 6 or done.get("gbp_post"):
            tpl = _post_templates(facts)
            n = int(week.split("-W")[1]) % len(tpl)
            t = tpl[n]
            add("gbp_post", 100, f"Pubblica un aggiornamento sulla scheda Google: «{t['title']}»",
                "Google premia le schede aggiornate ogni settimana, e gli aggiornamenti dicono a Google e a Gemini quali servizi offri.",
                t["text"], [{"label": "Apri la scheda Google", "url": GBP_HOME}],
                {"hint": f"Foto consigliata: {t['photo']} Pulsante dell'aggiornamento: «Prenota» con il link {SITE_URL}/booking"})

        # 2. Ask the recent guests for a review.
        review_link = (gb.get("review_link") or "").strip()
        msg = ("Ciao {name}, grazie per aver soggiornato all'Appartamento Matteo! Se vi siete trovati bene, una recensione su Google "
               "ci aiuta tantissimo: bastano due righe qui → {link}\nGrazie e a presto in Sicilia!")
        if not review_link:
            if not setup.get("gbp_review_link"):
                add("review_link", 95, "Copia il link «Chiedi recensioni» della scheda Google",
                    "Serve per preparare i messaggi di richiesta recensione con un tocco.",
                    "", [{"label": "Apri la scheda Google", "url": GBP_HOME}, {"label": "Incollalo qui (Admin → Google Business)", "url": "/admin/google-business"}])
        else:
            since = (_today() - timedelta(days=21)).isoformat()
            guests = await db.bookings.find(
                {"status": "approved", "check_out": {"$gte": since, "$lte": _today().isoformat()}},
                {"_id": 0, "id": 1, "guest_name": 1, "guest_phone": 1, "check_out": 1}).sort("check_out", -1).to_list(20)
            people = []
            for b in guests:
                first = (b.get("guest_name") or "").split(" ")[0]
                text = msg.format(name=first, link=review_link).replace("Ciao ,", "Ciao,")
                people.append({"name": b.get("guest_name") or "Ospite", "check_out": b.get("check_out"),
                               "wa": _wa_link(b.get("guest_phone") or "", text)})
            add("reviews_ask", 90, "Chiedi la recensione agli ospiti partiti di recente" if people else "Chiedi la recensione agli ultimi ospiti",
                "Le recensioni sono il primo fattore della posizione nella scheda Google e la prima cosa che le AI riportano.",
                msg.format(name="[nome]", link=review_link), [], {"people": people})

        # 3. Reviews without an answer.
        if (gbp or {}).get("unanswered"):
            add("reviews_reply", 85, f"Rispondi alle {gbp['unanswered']} recensioni senza risposta",
                "Google mostra di più le attività che rispondono, e i futuri ospiti leggono le risposte.",
                "Per una risposta pronta: Admin → Google Business → «Rispondi a una recensione» (incolla il testo della recensione).",
                [{"label": "Apri la scheda Google", "url": GBP_HOME}, {"label": "Risposte pronte", "url": "/admin/google-business"}])

        # 4. Profile numbers once a month.
        last_gbp = _days_since((gbp or {}).get("date"))
        if last_gbp is None or last_gbp >= 28:
            add("gbp_numbers", 80, "Aggiorna i numeri della scheda Google (1 minuto)",
                "Servono per misurare se stai salendo: recensioni, voto, foto, visualizzazioni, clic sul sito.",
                "", [{"label": "Apri «Rendimento» nella scheda", "url": GBP_HOME}], {"form": "gbp"})

        # 5. The weekly AI test.
        ai_age = _days_since((ai or {}).get("at"))
        if facts.get("ai_available") and (ai_age is None or ai_age >= 7):
            add("ai_test", 70, "Fai il test «Cosa sanno di te le AI»",
                "Vedi se gli assistenti AI ti nominano, citano il sito e i servizi: è il modo per misurare Gemini e simili.",
                "", [], {"action": "ai_test"})

        # 6. Photos.
        if gbp and (gbp.get("photos") or 0) < 30 and not setup.get("gbp_photos"):
            add("photos", 60, f"Aggiungi foto alla scheda (ora {gbp.get('photos') or 0}, obiettivo 30)",
                "Le schede con più foto ricevono più visite e richieste di indicazioni.",
                "Foto consigliate: soggiorno, camere, cucina, bagno, ingresso, la via, il porto di Trappeto, una spiaggia vicina.",
                [{"label": "Apri la scheda Google", "url": GBP_HOME}])

        # 7. Site problems found by the automatic checks.
        bad = [c for c in facts.get("checks", []) if not c["ok"] and c.get("fix")]
        if bad:
            add("site_fix", 65, "Sistema questi punti del sito",
                "Sono cose che Google o gli ospiti vedono: meglio correggerle.",
                "\n".join(f"• {c['label']}: {c['fix']}" for c in bad[:4]), [])

        # 8. Up to two first steps not done yet.
        for s in [s for s in SETUP_STEPS if not setup.get(s["id"])][:2]:
            if s["id"] == "gbp_review_link" and review_link:
                continue
            add(f"setup_{s['id']}", 50, s["title"], s["why"], s["how"],
                [{"label": "Apri", "url": s["link"]}] if s["link"] else [], {"setup": s["id"]})

        out.sort(key=lambda t: (t["done"], -t["prio"]))
        return out[:6]

    async def _dashboard() -> dict:
        facts = await site_facts()
        settings = await _settings()
        setup = {k: bool(v) for k, v in (settings.get("setup") or {}).items() if k in SETUP_IDS}
        hist = await _gbp_history()
        gbp = hist[0] if hist else None
        ai = await _last_ai_test()
        gb = await db.settings.find_one({"_id": "google_business"}, {"_id": 0}) or {}
        score = _score(gbp, setup, facts.get("checks", []), ai)
        # keep one score per week for the trend
        await db.growth_scores.update_one({"_id": _week_key()}, {"$set": {"total": score["total"], "at": datetime.now(timezone.utc).isoformat()}}, upsert=True)
        trend = await db.growth_scores.find({}, {"_id": 1, "total": 1}).sort("_id", -1).to_list(12)
        ai_hist = await db.growth_ai_tests.find({}, {"_id": 0, "at": 1, "summary": 1}).sort("at", -1).to_list(12)
        return {
            "site_url": SITE_URL, "score": score, "trend": [{"week": t["_id"], "total": t["total"]} for t in reversed(trend)],
            "tasks": await _tasks(facts, gbp, setup, ai, gb),
            "gbp": gbp, "gbp_history": hist,
            "setup": [{**s, "done": setup.get(s["id"], False)} for s in SETUP_STEPS],
            "checks": facts.get("checks", []), "facts": {k: v for k, v in facts.items() if k != "checks"},
            "ai_test": ai, "ai_history": ai_hist, "ai_running": state["ai_test_running"],
            "ai_available": bool(facts.get("ai_available")), "questions": AI_QUESTIONS,
            "review_link": gb.get("review_link") or "",
        }

    @r.get("/admin/growth")
    async def growth(_: str = Depends(get_current_admin)):
        return await _dashboard()

    @r.put("/admin/growth/gbp")
    async def save_gbp(body: GbpIn, _: str = Depends(get_current_admin)):
        data = body.model_dump()
        if data.get("last_post"):
            try:
                data["last_post"] = date.fromisoformat(data["last_post"][:10]).isoformat()
            except ValueError:
                raise HTTPException(400, "Data dell'ultimo aggiornamento non valida (usa AAAA-MM-GG)")
            if data["last_post"] > _today().isoformat():
                raise HTTPException(400, "La data dell'ultimo aggiornamento è nel futuro")
        prev = await db.growth_gbp.find_one({}, {"_id": 0}, sort=[("date", -1)]) or {}
        # a field left empty keeps the last value typed
        merged = {k: (v if v is not None else prev.get(k)) for k, v in data.items()}
        merged["date"] = _today().isoformat()
        await db.growth_gbp.update_one({"_id": merged["date"]}, {"$set": merged}, upsert=True)
        return await _dashboard()

    @r.post("/admin/growth/tasks/{task_id}")
    async def task_done(task_id: str, body: DoneIn, _: str = Depends(get_current_admin)):
        task_id = task_id[:60]
        await db.growth_done.update_one({"_id": f"{_week_key()}|{task_id}"},
                                        {"$set": {"week": _week_key(), "task": task_id, "done": body.done}}, upsert=True)
        # the weekly profile update also counts as "last update published today"
        if task_id == "gbp_post" and body.done:
            prev = await db.growth_gbp.find_one({}, {"_id": 0}, sort=[("date", -1)]) or {}
            prev.update(last_post=_today().isoformat(), date=_today().isoformat())
            await db.growth_gbp.update_one({"_id": prev["date"]}, {"$set": prev}, upsert=True)
        if task_id.startswith("setup_") and task_id[6:] in SETUP_IDS:
            await db.settings.update_one({"_id": "growth"}, {"$set": {f"setup.{task_id[6:]}": body.done}}, upsert=True)
        return await _dashboard()

    @r.post("/admin/growth/setup/{step_id}")
    async def setup_done(step_id: str, body: DoneIn, _: str = Depends(get_current_admin)):
        if step_id not in SETUP_IDS:
            raise HTTPException(404, "Passo sconosciuto")
        await db.settings.update_one({"_id": "growth"}, {"$set": {f"setup.{step_id}": body.done}}, upsert=True)
        return await _dashboard()

    # ---------------- AI test (Claude with web search) ----------------
    async def _ask_with_search(question: str) -> dict:
        from llm_client import _get_client
        client = _get_client()
        model = os.environ.get("CLAUDE_MODEL", "").strip() or "claude-opus-5-5"
        tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 4,
                  "user_location": {"type": "approximate", "country": "IT", "region": "Sicilia", "city": "Palermo"}}]
        messages: List[dict] = [{"role": "user", "content": question + "\n\nRispondi in italiano in massimo 120 parole, "
                                 "come risponderesti a un turista, citando le fonti che hai trovato."}]
        resp = await client.messages.create(model=model, max_tokens=4000, messages=messages, tools=tools,
                                            output_config={"effort": "low"})
        for _ in range(4):
            if resp.stop_reason != "pause_turn":
                break
            messages.append({"role": "assistant", "content": resp.content})
            resp = await client.messages.create(model=model, max_tokens=4000, messages=messages, tools=tools,
                                                output_config={"effort": "low"})
        text, cited, found = "", {}, {}
        for b in resp.content:
            t = getattr(b, "type", "")
            if t == "text":
                text += b.text
                for c in getattr(b, "citations", None) or []:
                    url = getattr(c, "url", None)
                    if url:
                        cited.setdefault(url, getattr(c, "title", "") or url)
            elif t == "web_search_tool_result" and isinstance(getattr(b, "content", None), list):
                for res in b.content:
                    url = getattr(res, "url", None)
                    if url:
                        found.setdefault(url, getattr(res, "title", "") or url)
        low = text.lower()
        host = urllib.parse.urlparse(SITE_URL).netloc
        named = "appartamento matteo" in low
        return {"question": question, "answer": text.strip()[:1500], "named": named,
                "site_cited": any(host in u for u in cited), "site_found": any(host in u for u in found),
                "services": named and any(w in low for w in SERVICE_WORDS),
                "sources": [{"url": u, "title": (ti or u)[:120]} for u, ti in cited.items()][:8]}

    async def _run_ai_test() -> None:
        state["ai_test_running"] = True
        try:
            results = []
            for q in AI_QUESTIONS:
                try:
                    results.append(await _ask_with_search(q))
                except Exception as e:  # one failed question does not stop the test
                    logger.warning("AI test question failed: %s", e)
                    results.append({"question": q, "error": "Non è stato possibile completare questa domanda."})
            ok = [x for x in results if not x.get("error")]
            summary = {"named": sum(1 for x in ok if x["named"]), "site_cited": sum(1 for x in ok if x["site_cited"]),
                       "services": sum(1 for x in ok if x["services"]), "total": len(ok)}
            await db.growth_ai_tests.insert_one({"at": datetime.now(timezone.utc).isoformat(), "results": results, "summary": summary})
            await db.growth_done.update_one({"_id": f"{_week_key()}|ai_test"},
                                            {"$set": {"week": _week_key(), "task": "ai_test", "done": True}}, upsert=True)
        finally:
            state["ai_test_running"] = False

    @r.post("/admin/growth/ai-test")
    async def ai_test(_: str = Depends(get_current_admin)):
        from llm_client import ai_configured
        if not ai_configured():
            raise HTTPException(400, "Serve la chiave di Claude su Render (ANTHROPIC_API_KEY)")
        if state["ai_test_running"]:
            return {"running": True}
        asyncio.create_task(_run_ai_test())
        return {"running": True}

    # ---------------- chat with Carmelo ----------------
    @r.post("/admin/growth/chat")
    async def chat(body: ChatIn, _: str = Depends(get_current_admin)):
        from llm_client import ai_configured
        if not ai_configured():
            raise HTTPException(400, "Serve la chiave di Claude su Render (ANTHROPIC_API_KEY)")
        d = await _dashboard()
        ctx = {
            "sito": SITE_URL, "punteggio": d["score"], "numeri_scheda_google": d["gbp"],
            "storico_scheda": d["gbp_history"][:6], "primi_passi": [{"passo": s["title"], "fatto": s["done"]} for s in d["setup"]],
            "controlli_sito": d["checks"], "dati_sito": d["facts"],
            "ultimo_test_ai": (d["ai_test"] or {}).get("summary"),
            "tendenze_sito": (await _site_trends())["insights"],
            "tendenze_mercato": ((await db.growth_trends.find_one({}, {"_id": 0, "text": 1}, sort=[("at", -1)])) or {}).get("text", "")[:3000], "azioni_settimana": [{"azione": t["title"], "fatta": t["done"]} for t in d["tasks"]],
        }
        history = await db.growth_chat.find({}, {"_id": 0}).sort("at", -1).to_list(12)
        system = (
            "Sei Carmelo, l'assistente dell'host per la visibilità online dell'Appartamento Matteo, una casa vacanze a Trappeto (PA). "
            "Obiettivo: più persone lo trovano su Google (scheda Business e ricerca) e negli assistenti AI (Gemini, ChatGPT, Claude) "
            "e prenotano dal sito. Rispondi in italiano semplice, con passi concreti e numerati, dicendo dove cliccare. "
            "Basati sui dati qui sotto; non inventare numeri, recensioni o servizi che non ci sono. Se un dato manca, dillo e chiedi "
            "di inserirlo nella pagina. Non promettere posizioni garantite su Google. Ricorda: Gemini usa l'indice di Google, "
            "quindi contano Search Console, la scheda Google, le recensioni e i link al sito.\n\nDATI:\n"
            + json.dumps(ctx, ensure_ascii=False, default=str)[:12000]
        )
        chat_ = LlmChat(api_key="", session_id="growth-chat", system_message=system)
        for h in reversed(history):
            chat_.messages.append({"role": "user", "content": [{"type": "text", "text": h["q"]}]})
            chat_.messages.append({"role": "assistant", "content": h["a"]})
        try:
            answer = await chat_.send_message(UserMessage(text=body.message.strip()))
        except Exception as e:
            logger.warning("Growth chat failed: %s", e)
            raise HTTPException(502, "Carmelo non risponde ora: riprova tra poco")
        now = datetime.now(timezone.utc).isoformat()
        await db.growth_chat.insert_one({"at": now, "q": body.message.strip(), "a": answer})
        return {"answer": answer, "at": now}

    @r.get("/admin/growth/chat")
    async def chat_history(_: str = Depends(get_current_admin)):
        rows = await db.growth_chat.find({}, {"_id": 0}).sort("at", -1).to_list(30)
        return {"messages": list(reversed(rows))}

    @r.delete("/admin/growth/chat")
    async def chat_clear(_: str = Depends(get_current_admin)):
        await db.growth_chat.delete_many({})
        return {"ok": True}

    # ---------------- trends ----------------
    async def _site_trends() -> dict:
        """What the site's own numbers say: visits per week, where visitors come from, which pages they open,
        booking requests. Only real visits (no host, no robots)."""
        today = _today()
        since = (today - timedelta(days=56)).isoformat()
        rows = await db.visits.find({**visits_filter, "day": {"$gte": since}},
                                    {"_id": 0, "day": 1, "path": 1, "referrer": 1}).to_list(50000)
        weeks: Dict[str, int] = {}
        for i in range(8):
            weeks[_week_key(today - timedelta(days=7 * (7 - i)))] = 0
        cut = (today - timedelta(days=28)).isoformat()
        src_now: Dict[str, int] = {}
        src_before: Dict[str, int] = {}
        pages: Dict[str, int] = {}
        for v in rows:
            try:
                wk = _week_key(date.fromisoformat(v["day"]))
            except (KeyError, ValueError):
                continue
            if wk in weeks:
                weeks[wk] += 1
            src = _source(v.get("referrer") or "")
            if v["day"] >= cut:
                src_now[src] = src_now.get(src, 0) + 1
                page = _page(v.get("path") or "/")
                pages[page] = pages.get(page, 0) + 1
            else:
                src_before[src] = src_before.get(src, 0) + 1
        now_n, before_n = sum(src_now.values()), sum(src_before.values())
        req_now = await db.bookings.count_documents({"created_at": {"$gte": cut}})
        req_before = await db.bookings.count_documents({"created_at": {"$gte": (today - timedelta(days=56)).isoformat(), "$lt": cut}})
        sources = sorted(({"source": k, "label": SOURCE_LABELS.get(k, k), "now": src_now.get(k, 0), "before": src_before.get(k, 0)}
                          for k in set(src_now) | set(src_before)), key=lambda x: (-x["now"], -x["before"]))
        top_pages = sorted(({"page": k, "label": PAGE_LABELS.get(k, k), "visits": n} for k, n in pages.items()), key=lambda x: -x["visits"])[:6]
        insights: List[str] = []
        if before_n:
            ch = round((now_n - before_n) / before_n * 100)
            insights.append(f"Visite delle ultime 4 settimane: {now_n} ({'+' if ch >= 0 else ''}{ch}% rispetto alle 4 precedenti).")
        elif now_n:
            insights.append(f"Visite delle ultime 4 settimane: {now_n}.")
        ai_now = sum(n for k, n in src_now.items() if k in AI_SOURCES)
        if ai_now:
            insights.append(f"{ai_now} visite sono arrivate da un assistente AI (ChatGPT, Gemini, Perplexity, Claude, Copilot): le AI iniziano a consigliarti.")
        g_now, g_before = src_now.get("google", 0), src_before.get("google", 0)
        if g_now or g_before:
            insights.append(f"Da Google: {g_now} visite (prima {g_before}).")
        if top_pages:
            insights.append("Le pagine più aperte: " + ", ".join(f"{p['label']} ({p['visits']})" for p in top_pages[:3]) + ".")
        insights.append(f"Richieste di prenotazione: {req_now} nelle ultime 4 settimane (prima {req_before}).")
        mondays = {_week_key(today - timedelta(days=7 * (7 - i))): (today - timedelta(days=7 * (7 - i) + today.weekday())) for i in range(8)}
        return {"weeks": [{"week": k, "start": mondays[k].isoformat(), "visits": n} for k, n in weeks.items()], "sources": sources[:8], "pages": top_pages,
                "requests": {"now": req_now, "before": req_before}, "visits": {"now": now_n, "before": before_n},
                "insights": insights}

    async def _run_market() -> None:
        state["market_running"] = True
        try:
            from llm_client import _get_client
            client = _get_client()
            model = os.environ.get("CLAUDE_MODEL", "").strip() or "claude-opus-5-5"
            tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 6}]
            today = _today()
            prompt = (
                f"Oggi è il {today.isoformat()}. Sono l'host di una casa vacanze a Trappeto (PA), Sicilia occidentale, tra Palermo e "
                "Trapani: 2 camere, fino a 5 ospiti, soggiorno minimo 6 notti, stagione aprile-ottobre, prenotazione diretta dal sito. "
                "Cerca sul web le tendenze dei prossimi 3 mesi utili per me: cosa cercano e prenotano i viaggiatori per la Sicilia "
                "occidentale, da quali paesi, eventi e date importanti (fiere, festival, ponti, voli nuovi su Palermo e Trapani), "
                "cambiamenti di prezzo o di domanda. Rispondi in italiano, senza introduzione, con 4-6 punti in questo formato esatto:\n"
                "### Titolo breve\nCosa succede (con numeri e date se le fonti li danno).\nCosa fare: un'azione concreta per la mia casa "
                "(un post, un prezzo, una lingua, un pubblico).\n\nUsa solo informazioni trovate nelle fonti; se una cosa non è certa, dillo."
            )
            messages: List[dict] = [{"role": "user", "content": prompt}]
            resp = await client.messages.create(model=model, max_tokens=6000, messages=messages, tools=tools,
                                                output_config={"effort": "medium"})
            for _ in range(4):
                if resp.stop_reason != "pause_turn":
                    break
                messages.append({"role": "assistant", "content": resp.content})
                resp = await client.messages.create(model=model, max_tokens=6000, messages=messages, tools=tools,
                                                    output_config={"effort": "medium"})
            text, sources = "", {}
            for b in resp.content:
                if getattr(b, "type", "") == "text":
                    text += b.text
                    for c in getattr(b, "citations", None) or []:
                        if getattr(c, "url", None):
                            sources.setdefault(c.url, getattr(c, "title", "") or c.url)
            if text.strip():
                await db.growth_trends.insert_one({"at": datetime.now(timezone.utc).isoformat(), "text": text.strip(),
                                                   "sources": [{"url": u, "title": t[:120]} for u, t in sources.items()][:12]})
        except Exception as e:
            logger.warning("Market trends failed: %s", e)
        finally:
            state["market_running"] = False

    @r.get("/admin/growth/trends")
    async def trends(_: str = Depends(get_current_admin)):
        market = await db.growth_trends.find_one({}, {"_id": 0}, sort=[("at", -1)])
        facts = await site_facts()
        return {"site": await _site_trends(), "market": market, "market_running": state["market_running"],
                "ai_available": bool(facts.get("ai_available"))}

    @r.post("/admin/growth/trends/refresh")
    async def trends_refresh(_: str = Depends(get_current_admin)):
        from llm_client import ai_configured
        if not ai_configured():
            raise HTTPException(400, "Serve la chiave di Claude su Render (ANTHROPIC_API_KEY)")
        if not state["market_running"]:
            asyncio.create_task(_run_market())
        return {"running": True}

    # ---------------- posts ----------------
    @r.post("/admin/growth/posts")
    async def make_post(body: PostIn, _: str = Depends(get_current_admin)):
        from llm_client import ai_configured
        facts = await site_facts()
        tpl = {t["key"]: t for t in _post_templates(facts)}
        base = tpl.get(body.topic or "") if body.topic else None
        link = f"{SITE_URL}/booking" if body.channel == "gbp" else SITE_URL
        if not ai_configured():
            # Without Claude: the ready text of the topic (or of the festival), adapted to the channel.
            if body.festival:
                f = body.festival
                text = (f"{f.name} a {f.place} ({f.when}): {f.description.strip()} "
                        f"Dall'Appartamento Matteo a Trappeto è una bella gita: prenota sul sito e ricevi la guida alle feste e ai dintorni. {link}")
            else:
                text = (base or next(iter(tpl.values())))["text"]
            if body.channel == "instagram":
                text = re.sub(re.escape(SITE_URL) + r"[^\s]*", "link in bio", text) + "\n\n#Trappeto #Sicilia #SiciliaOccidentale #casavacanze #mare"
            doc = {"id": os.urandom(6).hex(), "at": datetime.now(timezone.utc).isoformat(), "channel": body.channel,
                   "topic": (base or {}).get("title") or (body.festival.name if body.festival else ""), "text": text,
                   "photo": (base or {}).get("photo", "Una foto tua del luogo della festa." if body.festival else ""),
                   "published": False, "ai": False}
            await db.growth_posts.insert_one(dict(doc))
            return doc
        market = await db.growth_trends.find_one({}, {"_id": 0, "text": 1}, sort=[("at", -1)])
        recent = await db.growth_posts.find({"channel": body.channel}, {"_id": 0, "text": 1}).sort("at", -1).to_list(5)
        rules = {
            "gbp": "Aggiornamento per la scheda Google Business: 80-150 parole, niente hashtag, niente emoji in eccesso (al massimo 1), "
                   f"chiudi con l'invito a prenotare; il link {link} va solo alla fine.",
            "instagram": "Didascalia Instagram: prima riga che incuriosisce, 60-120 parole, 2-3 emoji, poi una riga vuota e 8-12 hashtag "
                         "pertinenti (luogo, Sicilia, viaggio, tema); scrivi «link in bio» invece del link.",
            "facebook": f"Post Facebook: 60-140 parole, tono caldo e diretto, 1-3 emoji, link {link} alla fine.",
        }[body.channel]
        subject = ""
        if body.festival:
            f = body.festival
            subject = (f"Argomento: la festa «{f.name}» a {f.place}, {f.when}. Dati del sito: {f.description} "
                       + ("Le date sono indicative: scrivi di controllare il programma ufficiale. " if f.approx else ""))
        elif base:
            subject = f"Argomento: {base['title']}. Testo di partenza da migliorare: {base['text']}"
        if body.note:
            subject += f" Indicazioni dell'host: {body.note.strip()[:500]}"
        system = (
            "Scrivi post per l'Appartamento Matteo, casa vacanze a Trappeto (PA), Sicilia occidentale, tra Palermo e Trapani. "
            "Usa SOLO i fatti qui sotto: non inventare servizi, distanze, prezzi, recensioni o premi. La casa è al primo piano e NON ha terrazza "
            "né vista mare. Scrivi in italiano naturale, senza frasi fatte da pubblicità. Rispondi solo con JSON: "
            '{"text": "...", "photo": "che foto usare, in una frase"}.\n\nFATTI DEL SITO:\n'
            + json.dumps({k: v for k, v in facts.items() if k not in ("checks", "ai_available")}, ensure_ascii=False, default=str)
            + "\nSERVIZI PER GLI OSPITI: guida alle spiagge secondo il vento, itinerario personale in PDF, manuale della casa in 5 lingue, "
              "guida alla cucina, pagina delle cantine, calendario di feste e sagre, prenotazione diretta senza commissioni."
            + (f"\n\nTENDENZE DI QUESTO PERIODO (da usare se pertinenti):\n{market['text'][:3000]}" if market else "")
            + ("\n\nPOST RECENTI (non ripeterli):\n" + "\n---\n".join(x["text"][:400] for x in recent) if recent else "")
        )
        chat_ = LlmChat(api_key="", session_id="growth-post", system_message=system)
        try:
            raw = await chat_.send_message(UserMessage(text=f"{rules}\n{subject or 'Argomento a tua scelta tra i servizi, adatto alla stagione.'}"))
        except Exception as e:
            logger.warning("Post generation failed: %s", e)
            raise HTTPException(502, "Carmelo non riesce a scrivere ora: riprova tra poco")
        m = re.search(r"\{.*\}", raw, re.S)
        try:
            out = json.loads(m.group(0)) if m else {"text": raw}
        except ValueError:
            out = {"text": raw}
        doc = {"id": os.urandom(6).hex(), "at": datetime.now(timezone.utc).isoformat(), "channel": body.channel,
               "topic": (base or {}).get("title") or (body.festival.name if body.festival else ""), "text": str(out.get("text") or raw).strip(),
               "photo": str(out.get("photo") or ""), "published": False, "ai": True}
        await db.growth_posts.insert_one(dict(doc))
        return doc

    @r.get("/admin/growth/posts")
    async def list_posts(_: str = Depends(get_current_admin)):
        rows = await db.growth_posts.find({}, {"_id": 0}).sort("at", -1).to_list(30)
        return {"posts": rows, "topics": [{"key": t["key"], "title": t["title"]} for t in _post_templates({})]}

    @r.post("/admin/growth/posts/{post_id}/published")
    async def post_published(post_id: str, body: DoneIn, _: str = Depends(get_current_admin)):
        p = await db.growth_posts.find_one({"id": post_id[:20]}, {"_id": 0})
        if not p:
            raise HTTPException(404, "Post non trovato")
        await db.growth_posts.update_one({"id": p["id"]}, {"$set": {"published": body.done}})
        if body.done and p["channel"] == "gbp":
            prev = await db.growth_gbp.find_one({}, {"_id": 0}, sort=[("date", -1)]) or {}
            prev.update(last_post=_today().isoformat(), date=_today().isoformat())
            await db.growth_gbp.update_one({"_id": prev["date"]}, {"$set": prev}, upsert=True)
            await db.growth_done.update_one({"_id": f"{_week_key()}|gbp_post"},
                                            {"$set": {"week": _week_key(), "task": "gbp_post", "done": True}}, upsert=True)
        return {"ok": True}

    @r.delete("/admin/growth/posts/{post_id}")
    async def post_delete(post_id: str, _: str = Depends(get_current_admin)):
        await db.growth_posts.delete_one({"id": post_id[:20]})
        return {"ok": True}

    return r
