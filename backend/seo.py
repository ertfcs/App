"""Search-engine support for the web app (served as a single-page Expo export).

Every page request gets the app's index.html with, already in the HTML:
- a title, meta description, canonical URL, hreflang alternates (?lang=xx), Open Graph tags and
  JSON-LD for that page, in the requested language;
- readable content inside #root (heading, text, links) that crawlers and link previews can read
  without running JavaScript. React replaces it as soon as the app starts, so visitors see the app.
Unknown paths answer 404, admin pages are marked noindex. /sitemap.xml and /robots.txt are served too.
"""
import base64
import html
import json
import os
import re
from pathlib import Path
from typing import Optional

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

LANGS = ["it", "en", "es", "fr", "de"]
OG_LOCALE = {"it": "it_IT", "en": "en_GB", "es": "es_ES", "fr": "fr_FR", "de": "de_DE"}
GUIDE = json.loads((Path(__file__).parent / "assets" / "seo" / "guide.json").read_text(encoding="utf-8"))
DISHES = {d["id"]: d for d in GUIDE["dishes"]}
BEACHES = {b["id"]: b for b in GUIDE["beaches"]}
BEACH_IDS = list(BEACHES)
HOME_GEO = (38.0676, 13.0363)  # Via Gioacchino Rossini, Trappeto (street position from OpenStreetMap)
# Same data as the Google Business profile, so search engines and AI tools link site and profile.
BUSINESS = {
    "streetAddress": "Via Gioacchino Rossini, 40",
    "postalCode": "90040",
    "telephone": "+39 388 161 1514",
    "email": "info@appartamentomatteo.it",
    "sameAs": [
        "https://www.booking.com/hotel/it/appartamento-matteo-trappeto.html",
        "https://www.google.com/search?kgmid=/g/11mcsd_xvc",
    ],
}
AMENITIES = {
    "Wi-Fi gratuito": {"en": "Free Wi-Fi", "es": "Wi-Fi gratis", "fr": "Wi-Fi gratuit", "de": "Kostenloses WLAN"},
    "Aria condizionata": {"en": "Air conditioning", "es": "Aire acondicionado", "fr": "Climatisation", "de": "Klimaanlage"},
    "Cucina attrezzata": {"en": "Equipped kitchen", "es": "Cocina equipada", "fr": "Cuisine équipée", "de": "Ausgestattete Küche"},
    "TV": {"en": "TV", "es": "TV", "fr": "TV", "de": "TV"},
    "Lavatrice": {"en": "Washing machine", "es": "Lavadora", "fr": "Lave-linge", "de": "Waschmaschine"},
    "Terrazza": {"en": "Terrace", "es": "Terraza", "fr": "Terrasse", "de": "Terrasse"},
}

# Page texts: title (about 60 characters) and description (about 155) per language.
T = {
    "": {
        "it": ("Appartamento Matteo · Casa vacanze a Trappeto, Sicilia",
               "Appartamento per 5 persone a Trappeto, sul mare tra Palermo e Trapani. Prenotando qui ricevi la guida a luoghi, spiagge, sagre e cucina siciliana."),
        "en": ("Appartamento Matteo · Holiday apartment in Trappeto, Sicily",
               "Apartment for 5 by the sea in Trappeto, between Palermo and Trapani. Book direct and get our guide to sights, beaches, festivals and Sicilian food."),
        "es": ("Appartamento Matteo · Apartamento vacacional en Trappeto, Sicilia",
               "Apartamento para 5 junto al mar en Trappeto, entre Palermo y Trapani. Reserva directa y recibe la guía de lugares, playas, fiestas y cocina siciliana."),
        "fr": ("Appartamento Matteo · Location de vacances à Trappeto, Sicile",
               "Appartement pour 5 au bord de la mer à Trappeto, entre Palerme et Trapani. Réservez en direct et recevez le guide des sites, plages, fêtes et cuisine."),
        "de": ("Appartamento Matteo · Ferienwohnung in Trappeto, Sizilien",
               "Ferienwohnung für 5 Personen am Meer in Trappeto, zwischen Palermo und Trapani. Direkt buchen und den Guide zu Orten, Stränden, Festen und Küche erhalten."),
    },
    "places": {
        "it": ("Luoghi e attrazioni tra Palermo e Trapani: orari e biglietti",
               "Oltre 100 luoghi da visitare vicino a Trappeto: monumenti, borghi, riserve e spiagge, con orari, prezzi, come arrivare e link ai biglietti ufficiali."),
        "en": ("Sights between Palermo and Trapani: hours and tickets",
               "Over 100 places to visit near Trappeto: monuments, villages, nature reserves and beaches, with opening hours, prices, directions and official ticket links."),
        "es": ("Qué ver entre Palermo y Trapani: horarios y entradas",
               "Más de 100 lugares cerca de Trappeto: monumentos, pueblos, reservas y playas, con horarios, precios, cómo llegar y enlaces a las entradas oficiales."),
        "fr": ("Que voir entre Palerme et Trapani : horaires et billets",
               "Plus de 100 lieux à visiter près de Trappeto : monuments, villages, réserves et plages, avec horaires, prix, accès et liens vers les billets officiels."),
        "de": ("Sehenswürdigkeiten zwischen Palermo und Trapani",
               "Über 100 Orte nahe Trappeto: Monumente, Dörfer, Naturreservate und Strände, mit Öffnungszeiten, Preisen, Anfahrt und Links zu offiziellen Tickets."),
    },
    "food": {
        "it": ("Cucina siciliana: i piatti tipici di Palermo e Trapani",
               "70 piatti della tradizione di Palermo, Trapani, Egadi e Pantelleria: cosa sono, ingredienti e curiosità, dallo street food ai dolci."),
        "en": ("Sicilian food: typical dishes of Palermo and Trapani",
               "70 traditional dishes from Palermo, Trapani, the Egadi Islands and Pantelleria: what they are, ingredients and fun facts, from street food to desserts."),
        "es": ("Cocina siciliana: platos típicos de Palermo y Trapani",
               "70 platos tradicionales de Palermo, Trapani, las Égadas y Pantelleria: qué son, ingredientes y curiosidades, de la comida callejera a los dulces."),
        "fr": ("Cuisine sicilienne : plats typiques de Palerme et Trapani",
               "70 plats traditionnels de Palerme, Trapani, des Égades et de Pantelleria : description, ingrédients et anecdotes, de la cuisine de rue aux desserts."),
        "de": ("Sizilianische Küche: typische Gerichte aus Palermo und Trapani",
               "70 traditionelle Gerichte aus Palermo, Trapani, den Ägadischen Inseln und Pantelleria: was sie sind, Zutaten und Wissenswertes, vom Streetfood bis zu Desserts."),
    },
    "beaches": {
        "it": ("Spiagge tra Palermo e Trapani consigliate in base al vento",
               "48 spiagge vicino a Trappeto, da Mondello a San Vito Lo Capo e Favignana: quali scegliere oggi in base al vento, parcheggio, fondale e servizi."),
        "en": ("Beaches between Palermo and Trapani, picked by today's wind",
               "48 beaches near Trappeto, from Mondello to San Vito Lo Capo and Favignana: which to choose today based on the wind, parking, seabed and facilities."),
        "es": ("Playas entre Palermo y Trapani según el viento de hoy",
               "48 playas cerca de Trappeto, de Mondello a San Vito Lo Capo y Favignana: cuál elegir hoy según el viento, aparcamiento, fondo y servicios."),
        "fr": ("Plages entre Palerme et Trapani selon le vent du jour",
               "48 plages près de Trappeto, de Mondello à San Vito Lo Capo et Favignana : laquelle choisir aujourd'hui selon le vent, le parking, le fond et les services."),
        "de": ("Strände zwischen Palermo und Trapani je nach Wind",
               "48 Strände nahe Trappeto, von Mondello bis San Vito Lo Capo und Favignana: welcher heute je nach Wind passt, mit Parken, Meeresgrund und Service."),
    },
    "festivals": {
        "it": ("Sagre e feste in provincia di Palermo e Trapani",
               "Calendario di sagre, feste patronali, eventi folkloristici e festività in tutti i comuni delle province di Palermo e Trapani, aggiornato ogni anno."),
        "en": ("Festivals and food fairs in Palermo and Trapani provinces",
               "Calendar of food festivals, patron-saint feasts, folk events and holidays in every town of the provinces of Palermo and Trapani, updated every year."),
        "es": ("Fiestas y ferias gastronómicas en Palermo y Trapani",
               "Calendario de fiestas gastronómicas, patronales, eventos folclóricos y festivos en todos los municipios de las provincias de Palermo y Trapani."),
        "fr": ("Fêtes et sagre dans les provinces de Palerme et Trapani",
               "Calendrier des sagre, fêtes patronales, événements folkloriques et jours fériés dans toutes les communes des provinces de Palerme et de Trapani."),
        "de": ("Feste und Volksfeste in den Provinzen Palermo und Trapani",
               "Kalender der Food-Feste, Patronatsfeste, Folklore-Events und Feiertage in allen Gemeinden der Provinzen Palermo und Trapani, jedes Jahr aktuell."),
    },
    "services": {
        "it": ("Servizi per gli ospiti · Appartamento Matteo, Trappeto",
               "Cosa ricevi prenotando l'Appartamento Matteo: guida a luoghi e attrazioni, spiagge in base al vento, sagre e feste, guida alla cucina siciliana."),
        "en": ("Guest services · Appartamento Matteo, Trappeto",
               "What you get when you book Appartamento Matteo: a guide to sights, beaches chosen by the wind, festivals and a guide to Sicilian food."),
        "es": ("Servicios para huéspedes · Appartamento Matteo, Trappeto",
               "Lo que recibes al reservar Appartamento Matteo: guía de lugares, playas según el viento, fiestas y guía de la cocina siciliana."),
        "fr": ("Services aux hôtes · Appartamento Matteo, Trappeto",
               "Ce que vous recevez en réservant Appartamento Matteo : guide des sites, plages selon le vent, fêtes et guide de la cuisine sicilienne."),
        "de": ("Gästeservice · Appartamento Matteo, Trappeto",
               "Was du bei einer Buchung im Appartamento Matteo bekommst: Guide zu Sehenswürdigkeiten, Strände je nach Wind, Feste und sizilianische Küche."),
    },
    "map": {
        "it": ("Itinerari consigliati in Sicilia occidentale",
               "Itinerari di uno o più giorni partendo da Trappeto: Palermo, Segesta, Erice, Scopello, Zingaro e isole Egadi. Oppure crea il tuo itinerario."),
        "en": ("Suggested itineraries in western Sicily",
               "One-day and multi-day itineraries from Trappeto: Palermo, Segesta, Erice, Scopello, the Zingaro reserve and the Egadi Islands. Or build your own."),
        "es": ("Itinerarios recomendados en Sicilia occidental",
               "Itinerarios de uno o varios días desde Trappeto: Palermo, Segesta, Erice, Scopello, el Zingaro y las islas Égadas. O crea el tuyo."),
        "fr": ("Itinéraires conseillés en Sicile occidentale",
               "Itinéraires d'un ou plusieurs jours depuis Trappeto : Palerme, Ségeste, Erice, Scopello, le Zingaro et les îles Égades. Ou créez le vôtre."),
        "de": ("Empfohlene Routen in Westsizilien",
               "Ein- und mehrtägige Routen ab Trappeto: Palermo, Segesta, Erice, Scopello, das Zingaro-Reservat und die Ägadischen Inseln. Oder plane deine eigene."),
    },
    "info": {
        "it": ("Informazioni e contatti · Appartamento Matteo, Trappeto",
               "Check-in, check-out, regole della casa, come arrivare a Trappeto e contatti dell'Appartamento Matteo."),
        "en": ("Information and contact · Appartamento Matteo, Trappeto",
               "Check-in, check-out, house rules, how to get to Trappeto and how to contact Appartamento Matteo."),
        "es": ("Información y contacto · Appartamento Matteo, Trappeto",
               "Check-in, check-out, normas de la casa, cómo llegar a Trappeto y contacto de Appartamento Matteo."),
        "fr": ("Informations et contact · Appartamento Matteo, Trappeto",
               "Arrivée, départ, règles de la maison, comment venir à Trappeto et contact d'Appartamento Matteo."),
        "de": ("Infos und Kontakt · Appartamento Matteo, Trappeto",
               "Check-in, Check-out, Hausregeln, Anreise nach Trappeto und Kontakt zum Appartamento Matteo."),
    },
    "photos": {
        "it": ("Foto dell'Appartamento Matteo a Trappeto",
               "Le foto dell'appartamento e dei dintorni di Trappeto: camere, cucina, terrazza e vista sul porto."),
        "en": ("Photos of Appartamento Matteo in Trappeto",
               "Photos of the apartment and of Trappeto: bedrooms, kitchen, terrace and harbour views."),
        "es": ("Fotos del Appartamento Matteo en Trappeto",
               "Fotos del apartamento y de Trappeto: habitaciones, cocina, terraza y vistas al puerto."),
        "fr": ("Photos de l'Appartamento Matteo à Trappeto",
               "Photos de l'appartement et de Trappeto : chambres, cuisine, terrasse et vue sur le port."),
        "de": ("Fotos vom Appartamento Matteo in Trappeto",
               "Fotos der Wohnung und von Trappeto: Zimmer, Küche, Terrasse und Blick auf den Hafen."),
    },
    "booking": {
        "it": ("Prenota l'Appartamento Matteo a Trappeto: prezzi e disponibilità",
               "Scegli le date e prenota direttamente l'Appartamento Matteo a Trappeto, senza commissioni. Con la prenotazione ricevi il codice per la guida completa."),
        "en": ("Book Appartamento Matteo in Trappeto: prices and availability",
               "Pick your dates and book Appartamento Matteo in Trappeto directly, with no booking fees. Your booking includes the code for the full guide."),
        "es": ("Reserva Appartamento Matteo en Trappeto: precios y disponibilidad",
               "Elige las fechas y reserva Appartamento Matteo en Trappeto directamente, sin comisiones. Con la reserva recibes el código de la guía completa."),
        "fr": ("Réserver Appartamento Matteo à Trappeto : prix et disponibilités",
               "Choisissez vos dates et réservez Appartamento Matteo à Trappeto en direct, sans frais. Votre réservation inclut le code du guide complet."),
        "de": ("Appartamento Matteo in Trappeto buchen: Preise und Verfügbarkeit",
               "Wähle deine Daten und buche das Appartamento Matteo in Trappeto direkt, ohne Gebühren. Mit der Buchung erhältst du den Code für den ganzen Guide."),
    },
}
PAGE_TEMPLATES = {
    "place": {"it": "{name} ({town}): orari, prezzi e come arrivare", "en": "{name} ({town}): hours, prices and how to get there",
              "es": "{name} ({town}): horarios, precios y cómo llegar", "fr": "{name} ({town}) : horaires, prix et accès",
              "de": "{name} ({town}): Öffnungszeiten, Preise und Anfahrt"},
    "dish": {"it": "{name}: piatto tipico siciliano ({region})", "en": "{name}: traditional Sicilian dish ({region})",
             "es": "{name}: plato típico siciliano ({region})", "fr": "{name} : plat typique sicilien ({region})",
             "de": "{name}: typisches sizilianisches Gericht ({region})"},
    "beach": {"it": "Spiaggia {name} ({town}): vento, parcheggio e servizi", "en": "{name} beach ({town}): wind, parking and facilities",
              "es": "Playa {name} ({town}): viento, aparcamiento y servicios", "fr": "Plage {name} ({town}) : vent, parking et services",
              "de": "Strand {name} ({town}): Wind, Parken und Service"},
    "404": {"it": "Pagina non trovata · Appartamento Matteo", "en": "Page not found · Appartamento Matteo",
            "es": "Página no encontrada · Appartamento Matteo", "fr": "Page introuvable · Appartamento Matteo",
            "de": "Seite nicht gefunden · Appartamento Matteo"},
}
SHORT = {  # shorter forms, used when the full title would be cut in search results
    "place": {"it": "{name}: orari e come arrivare", "en": "{name}: hours and directions", "es": "{name}: horarios y cómo llegar",
              "fr": "{name} : horaires et accès", "de": "{name}: Öffnungszeiten und Anfahrt"},
    "beach": {"it": "Spiaggia {name}: vento e parcheggio", "en": "{name} beach: wind and parking", "es": "Playa {name}: viento y aparcamiento",
              "fr": "Plage {name} : vent et parking", "de": "Strand {name}: Wind und Parken"},
    "dish": {"it": "{name}: piatto tipico siciliano", "en": "{name}: Sicilian dish", "es": "{name}: plato siciliano",
             "fr": "{name} : plat sicilien", "de": "{name}: sizilianisches Gericht"},
}
TITLE_MAX = 70


def fit(candidates: list) -> str:
    """First candidate short enough for search results, else the shortest one."""
    for c in candidates:
        if len(c) <= TITLE_MAX:
            return c
    return min(candidates, key=len)


def place_title(p: dict, lang: str) -> str:
    name, town = p["name"], p.get("town") or "Sicilia"
    with_town = town.lower() not in name.lower()
    cands = []
    if with_town:
        cands.append(PAGE_TEMPLATES["place"][lang].format(name=name, town=town))
    cands.append(SHORT["place"][lang].format(name=name))
    if with_town:
        cands.append(f"{name} ({town})")
    cands.append(name)
    return fit(cands)


def beach_title(b: dict, lang: str) -> str:
    name, town = re.sub(r"\s*\(.*\)$", "", b["name"]), b.get("location") or "Sicilia"
    cands = []
    if town.lower() not in name.lower():
        cands.append(PAGE_TEMPLATES["beach"][lang].format(name=name, town=town))
    cands += [SHORT["beach"][lang].format(name=name), name]
    return fit(cands)


async def beach_data(db, beach_id: str, lang: str) -> Optional[dict]:
    """A beach of the guide in the given language, with the admin's changes (Italian) and beaches added in the admin."""
    base = BEACHES.get(beach_id)
    o = await db.beach_overrides.find_one({"id": beach_id}, {"_id": 0}) if db is not None else None
    if (o and o.get("hidden")) or (not base and not (o and o.get("custom"))):
        return None
    b = {"id": beach_id, "name": "", "location": "", "prov": "", "lat": None, "lng": None, "tx": {}}
    if base:
        b.update({k: base[k] for k in ("name", "location", "prov", "lat", "lng")})
        b["tx"] = dict(base["text"].get(lang) or base["text"]["it"])
    if o:
        for k in ("name", "location", "prov", "lat", "lng"):
            if o.get(k) not in (None, ""):
                b[k] = o[k]
        for f in ("type", "access", "desc", "seabed", "parking_info", "tips"):
            # an Italian text changed in the admin replaces the built-in one in every language
            if o.get(f) and (not base or o[f] != base["text"]["it"].get(f)):
                b["tx"][f] = o[f]
        b["image"] = o.get("image")
    return b


async def beach_page(db, beach_id: str, lang: str) -> Optional[dict]:
    b = await beach_data(db, beach_id, lang)
    if not b:
        return None
    poi = await db.pois.find_one({"beach_id": beach_id, "beach_role": "both"}, {"_id": 0, "id": 1, "name": 1, "image_url": 1})
    if not b.get("image"):
        any_poi = poi or await db.pois.find_one({"beach_id": beach_id, "image_url": {"$nin": [None, ""]}}, {"_id": 0, "image_url": 1})
        b["image"] = (any_poi or {}).get("image_url")
    return {"kind": "beach", "beach": b, "poi": poi, "title": beach_title(b, lang),
            "desc": cut(b["tx"].get("desc", "")) or T["beaches"][lang][1], "canonical_path": f"beach/{beach_id}"}


def dish_title(d: dict, lang: str) -> str:
    name = d["name"]
    region = re.sub(r"\s*\([A-Z]{2}\)$", "", d.get("region") or "Sicilia")  # "Marsala (TP)" -> "Marsala"
    cands = []
    if region.lower() not in name.lower():
        cands.append(PAGE_TEMPLATES["dish"][lang].format(name=name, region=region))
    cands += [SHORT["dish"][lang].format(name=name), name]
    return fit(cands)


NAV = {  # label of each section in the crawlable footer
    "": {"it": "Home", "en": "Home", "es": "Inicio", "fr": "Accueil", "de": "Start"},
    "services": {"it": "Servizi", "en": "Services", "es": "Servicios", "fr": "Services", "de": "Leistungen"},
    "places": {"it": "Luoghi e attrazioni", "en": "Places and attractions", "es": "Lugares y atracciones", "fr": "Lieux et attractions", "de": "Orte und Sehenswürdigkeiten"},
    "beaches": {"it": "Spiagge", "en": "Beaches", "es": "Playas", "fr": "Plages", "de": "Strände"},
    "food": {"it": "Cucina siciliana", "en": "Sicilian food", "es": "Cocina siciliana", "fr": "Cuisine sicilienne", "de": "Sizilianische Küche"},
    "festivals": {"it": "Sagre e feste", "en": "Festivals", "es": "Fiestas", "fr": "Fêtes", "de": "Feste"},
    "map": {"it": "Itinerari", "en": "Itineraries", "es": "Itinerarios", "fr": "Itinéraires", "de": "Routen"},
    "photos": {"it": "Foto", "en": "Photos", "es": "Fotos", "fr": "Photos", "de": "Fotos"},
    "info": {"it": "Informazioni", "en": "Information", "es": "Información", "fr": "Informations", "de": "Infos"},
    "booking": {"it": "Prenota", "en": "Book", "es": "Reservar", "fr": "Réserver", "de": "Buchen"},
}
LABELS = {
    "hours": {"it": "Orari", "en": "Opening hours", "es": "Horario", "fr": "Horaires", "de": "Öffnungszeiten"},
    "price": {"it": "Prezzo", "en": "Price", "es": "Precio", "fr": "Prix", "de": "Preis"},
    "duration": {"it": "Durata della visita", "en": "Visit length", "es": "Duración", "fr": "Durée", "de": "Dauer"},
    "how_to": {"it": "Come arrivare", "en": "Getting there", "es": "Cómo llegar", "fr": "Accès", "de": "Anreise"},
    "ingredients": {"it": "Ingredienti", "en": "Ingredients", "es": "Ingredientes", "fr": "Ingrédients", "de": "Zutaten"},
    "notfound": {"it": "La pagina che cerchi non esiste.", "en": "The page you are looking for does not exist.",
                 "es": "La página que buscas no existe.", "fr": "La page que vous cherchez n'existe pas.",
                 "de": "Die gesuchte Seite gibt es nicht."},
}
BEACH_LABELS = {
    "type": {"it": "Tipo", "en": "Type", "es": "Tipo", "fr": "Type", "de": "Art"},
    "access": {"it": "Accesso", "en": "Access", "es": "Acceso", "fr": "Accès", "de": "Zugang"},
    "seabed": {"it": "Fondale", "en": "Seabed", "es": "Fondo", "fr": "Fond marin", "de": "Meeresgrund"},
    "parking_info": {"it": "Parcheggio", "en": "Parking", "es": "Aparcamiento", "fr": "Parking", "de": "Parken"},
}
STATIC = list(T.keys())


async def beach_list(db) -> list:
    """Beaches shown in the guide: built-in ones not hidden in the admin, plus beaches added in the admin."""
    overrides = {o["id"]: o async for o in db.beach_overrides.find({}, {"_id": 0})}
    out = [{"id": b["id"], "name": (overrides.get(b["id"]) or {}).get("name") or b["name"],
            "location": (overrides.get(b["id"]) or {}).get("location") or b["location"]}
           for b in GUIDE["beaches"] if not (overrides.get(b["id"]) or {}).get("hidden")]
    out += [{"id": o["id"], "name": o.get("name") or o["id"], "location": o.get("location") or ""}
            for o in overrides.values() if o.get("custom") and not o.get("hidden") and o["id"] not in BEACHES]
    return out
UPDATED = {"it": "Informazioni aggiornate a {date}", "en": "Information updated {date}", "es": "Información actualizada en {date}",
           "fr": "Informations mises à jour en {date}", "de": "Informationen aktualisiert im {date}"}
MONTH_NAMES = {
    "it": ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    "es": ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"],
    "fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"],
    "de": ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"],
}


def updated_label(iso: Optional[str], lang: str) -> Optional[str]:
    m = re.match(r"(\d{4})-(\d{2})", iso or "")
    if not m or not 1 <= int(m.group(2)) <= 12:
        return None
    return f"{MONTH_NAMES[lang][int(m.group(2)) - 1]} {m.group(1)}"
CSS = ("#root>.seo{box-sizing:border-box;overflow:auto;height:100%;"
       "font:16px/1.55 system-ui,-apple-system,'Segoe UI',sans-serif;color:#2C2A28;background:#FAF8F5}"
       "#root>.seo main{box-sizing:border-box;max-width:720px;margin:0 auto;padding:24px 16px}"
       "#root>.seo h1{font:600 26px/1.2 Georgia,serif;margin:0 0 12px}#root>.seo h2{font:600 20px/1.25 Georgia,serif;margin:24px 0 8px}"
       "#root>.seo a{color:#9A4F31}"
       "#root>.seo ul{padding-left:20px}#root>.seo nav{margin-top:24px;font-size:14px}"
       # Home: the same photo the app opens with, so the page shows it from the first moment.
       "#root>.seo .hero{position:relative;height:380px;margin-top:61px;background:#2C2A28;color:#fff}"
       "#root>.seo .hero img{display:block;width:100%;height:100%;object-fit:cover}"
       "#root>.seo .hero div{position:absolute;left:0;right:0;bottom:0;padding:24px 16px 40px;"
       "background:linear-gradient(rgba(44,42,40,.1),rgba(44,42,40,.75))}"
       "#root>.seo .hero h1{font-size:42px;line-height:1.05;color:#fff;margin:0 0 8px}#root>.seo .hero p{margin:0}"
       "@media (min-width:768px){#root>.seo .hero{height:500px}}"
       "@media (prefers-color-scheme:dark){#root>.seo{color:#F3EEE7;background:#1E1C1A}#root>.seo a{color:#D98A63}}"
       # Visitors with JavaScript see a short loading screen instead of this text until the app replaces it;
       # crawlers and link previews still read the text (LOADER_JS reveals it again if the app fails to start).
       ".js #root>.seo:not(.home){visibility:hidden}"
       ".js #root>.seo:not(.home)::before{content:'Appartamento Matteo';visibility:visible;position:fixed;inset:0;z-index:10;"
       "display:flex;align-items:center;justify-content:center;padding-bottom:56px;"
       "font:600 26px/1.2 Georgia,serif;color:#2C2A28;background:#FAF8F5}"
       ".js #root>.seo:not(.home)::after{content:'';visibility:visible;position:fixed;left:50%;top:50%;z-index:11;"
       "width:24px;height:24px;margin:8px 0 0 -15px;border:3px solid #E6DED3;border-top-color:#9A4F31;"
       "border-radius:50%;animation:seo-spin .8s linear infinite}"
       "@keyframes seo-spin{to{transform:rotate(360deg)}}"
       "@media (prefers-reduced-motion:reduce){.js #root>.seo:not(.home)::after{animation-duration:2.4s}}"
       "@media (prefers-color-scheme:dark){.js #root>.seo:not(.home)::before{color:#F3EEE7;background:#1E1C1A}"
       ".js #root>.seo:not(.home)::after{border-color:#3A3633;border-top-color:#D98A63}}")
# Home: static copy of the app's first screen (see home_shell). Light colours only, like the app.
HOME_CSS = (
    "#root>.seo.home{background:#FAF8F5;color:#2C2A28;padding-bottom:64px}"
    "#root>.seo.home{scrollbar-width:none}#root>.seo.home::-webkit-scrollbar{display:none}"
    "body:has(>#root>.seo.home){margin:0}#root>.seo.home{width:100%;flex:1}"
    "#root>.home .hs-nav,#root>.home .hs-tabs{margin-top:0;font-size:inherit}"
    "#root>.seo.home a{color:inherit;text-decoration:none}"
    "#root>.home .i{display:block;flex:none}"
    "#root>.home .hs-top{background:#FAF8F5;border-bottom:1px solid #EDE8E0;padding:8px 16px}"
    "#root>.home .hs-in{display:flex;align-items:center;justify-content:space-between;gap:24px;min-height:44px}"
    "#root>.home .hs-brand{display:flex;flex-direction:column;gap:1px}"
    "#root>.home .kick{color:#9A5238;font-size:12px;line-height:16px;letter-spacing:2px;font-weight:700}"
    "#root>.home .brand{font:24px/1.15 Georgia,serif;color:#2C2A28}"
    "#root>.home .hs-nav{display:none}"
    "#root>.home .hs-right{display:flex;align-items:center;gap:8px}"
    "#root>.home .lang{display:flex;align-items:center;gap:4px;height:40px;padding:0 6px 0 10px;border-radius:999px;"
    "background:#F5F1E9;border:1px solid #E6E2DB;font-size:13px;font-weight:700;letter-spacing:.5px;color:#2C2A28}"
    "#root>.home .lang .i{color:#4A463F}"
    "#root>.home .book{display:none}"
    "#root>.home .hs-hero{position:relative;height:340px;background:#2C2A28;overflow:hidden}"
    "#root>.home .hs-hero img{display:block;width:100%;height:100%;object-fit:cover}"
    "#root>.home .hs-heroTxt{position:absolute;inset:0;display:flex;align-items:flex-end;padding:0 16px 32px;"
    "background:linear-gradient(rgba(44,42,40,.1),rgba(44,42,40,.75))}"
    "#root>.home .hs-col{width:100%}"
    "#root>.home .hs-hero h1{font:42px/44px Georgia,serif;color:#fff;margin:0}"
    "#root>.home .hs-hero p{color:rgba(255,255,255,.9);font-size:14px;margin:8px 0 0}"
    "#root>.home .hs-body{padding:0 16px}"
    "#root>.home .hs-card{background:#fff;border:1px solid #E6E2DB;border-radius:22px;padding:16px;box-shadow:0 4px 12px rgba(44,42,40,.06)}"
    "#root>.home .hs-phoneCard{margin-top:-32px;position:relative}"
    "#root>.home .hs-perksCard,#root>.home .hs-side{display:none}"
    "#root>.home .price{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}"
    "#root>.home .from{display:block;color:#6E6862;font-size:12px;letter-spacing:1px;text-transform:uppercase}"
    "#root>.home .eur{font:30px Georgia,serif}#root>.home .eur small{font:14px system-ui,sans-serif;color:#6E6862}"
    "#root>.home .nofee{display:flex;align-items:center;gap:4px;background:#627260;color:#fff;font-size:12px;font-weight:700;"
    "padding:6px 12px;border-radius:999px}"
    "#root>.home .pt2{font-size:15px;font-weight:700;margin:0 0 8px}"
    "#root>.home .code{display:flex;gap:8px;align-items:center;background:#9E5D45;border-radius:22px;padding:16px;margin-bottom:16px;color:#fff}"
    "#root>.home .ci{width:42px;height:42px;border-radius:21px;background:#fff;color:#9E5D45;display:flex;align-items:center;justify-content:center;flex:none}"
    "#root>.home .code b{display:block;font:17px Georgia,serif}#root>.home .code small{display:block;font-size:13px;line-height:18px;color:rgba(255,255,255,.92);margin-top:2px}"
    "#root>.home .perks{display:flex;flex-direction:column;gap:10px;margin-bottom:16px}"
    "#root>.home .perk{display:flex;align-items:center;gap:8px;padding:2px 0}"
    "#root>.home .pi{width:32px;height:32px;border-radius:16px;background:#FBF1ED;color:#9E5D45;display:flex;align-items:center;justify-content:center;flex:none}"
    "#root>.home .pt{flex:1;color:#4A463F;font-size:14px;line-height:19px}"
    "#root>.home .chev{color:#6E6862}"
    "#root>.home .pill{background:#DCE6D2;color:#4E5E40;font-size:12px;font-weight:700;padding:5px 10px;border-radius:999px;white-space:nowrap}"
    "#root>.home .guide{display:flex;flex-direction:column;gap:10px;padding:8px;border-radius:14px;background:#F5F1E9}"
    "#root>.home .gh{display:flex;align-items:center;gap:6px;color:#627260}#root>.home .gh b{color:#2C2A28;font-size:14px}"
    "#root>.home .cal{border-top:1px solid #E6E2DB;padding-top:16px;margin-bottom:16px}"
    "#root>.home .calbox{height:300px;border-radius:14px;background:#F5F1E9}"
    "#root>.home .cta{display:flex;align-items:center;justify-content:center;gap:8px;height:52px;border-radius:999px;"
    "background:#9E5D45;color:#fff!important;font-weight:700;font-size:16px}"
    "#root>.home .hs-tabs{position:fixed;left:0;right:0;bottom:0;height:64px;display:flex;background:#fff;border-top:1px solid #EDE8E0;z-index:5}"
    "#root>.home .hs-tabs a{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:2px;"
    "color:#6E6862;font-size:12px;font-weight:600}"
    "#root>.home .hs-tabs a.on{color:#9E5D45}"
    "#root>.home main{padding-top:32px}"
    # tablet: navigation bar on top, one wide centred column
    "@media (min-width:768px){"
    "#root>.seo.home{padding-bottom:0}#root>.home .hs-tabs{display:none}"
    "#root>.home .hs-top{background:#fff;padding:12px 24px}#root>.home .hs-in{max-width:1200px;margin:0 auto}"
    "#root>.home .brand{font-size:22px;line-height:26px}"
    "#root>.home .hs-nav{display:flex;flex:1;justify-content:center;gap:4px}"
    "#root>.home .hs-nav a{padding:9px 14px;border-radius:999px;font-size:15px;font-weight:600;color:#4A463F}"
    "#root>.home .hs-nav a.on{background:#FBF1ED;color:#9A5238}"
    "#root>.home .book{display:flex;align-items:center;gap:6px;height:42px;padding:0 18px;border-radius:999px;background:#9E5D45;color:#fff!important;font-weight:700}"
    "#root>.home .book span{display:none}"
    "#root>.home .hs-hero{height:440px}"
    "#root>.home .hs-col,#root>.home .hs-body>.hs-main{max-width:760px;margin:0 auto}"
    "#root>.home .hs-col{padding:0 16px}"
    "#root>.home .hs-hero h1{font-size:52px;line-height:56px}}"
    # computer: hero in the content column, booking card on the right
    "@media (min-width:1100px){"
    "#root>.home .hs-top{padding:12px 32px}#root>.home .book span{display:inline}"
    "#root>.home .hs-heroWrap,#root>.home .hs-body{max-width:1200px;margin:0 auto;padding:0 32px}"
    "#root>.home .hs-heroWrap{margin-top:24px}"
    "#root>.home .hs-hero{height:460px;border-radius:22px}"
    "#root>.home .hs-heroTxt{padding:0 0 48px}#root>.home .hs-col{max-width:none;padding:0 460px 0 40px}"
    "#root>.home .hs-hero h1{font-size:64px;line-height:68px}#root>.home .hs-hero p{font-size:18px;line-height:26px;max-width:620px}"
    "#root>.home .hs-body{display:flex;gap:32px;align-items:flex-start}"
    "#root>.home .hs-body>.hs-main{flex:1;min-width:0;max-width:none;margin:0}"
    "#root>.home .hs-phoneCard{display:none}#root>.home .hs-perksCard{display:block;margin-top:24px}"
    "#root>.home .hs-side{display:block;width:400px;margin-top:-140px;position:relative}"
    "#root>.home .hs-side .hs-card{box-shadow:0 12px 40px rgba(44,42,40,.14)}}"
)
LOADER_JS = ("<script>document.documentElement.classList.add('js');setTimeout(function(){"
             "if(document.querySelector('#root>.seo'))document.documentElement.classList.remove('js')},8000)</script>")

# Set by site_hosting from the exported app: address of the bundled home photo (it has a content hash in its name).
HERO_URL: Optional[str] = None

# Straight-line distances from the apartment (computed from map coordinates).
DISTANCES = [("Aeroporto di Palermo", "Palermo airport", 13), ("Castellammare del Golfo", None, 14), ("Scopello", None, 19),
             ("Monreale", None, 22), ("Segesta", None, 23), ("Palermo", None, 29), ("San Vito Lo Capo", None, 29),
             ("Trapani", None, 44)]

HOME = {
    "it": {"sub": "La tua casa fra il mare e la collina. Un soggiorno autentico nel cuore della costa nord-occidentale siciliana.",
           "apt": "L'appartamento", "apt_txt": "{rooms} camere da letto, {baths} bagno, cucina e soggiorno, per un massimo di {guests} ospiti.",
           "amen": "Servizi", "where": "Dove si trova",
           "where_txt": "Nel borgo marinaro di Trappeto, in provincia di Palermo, sul Golfo di Castellammare: a metà strada tra Palermo e Trapani, vicino alle spiagge e alle riserve della costa.",
           "dist": "Distanze in linea d'aria", "direct": "Prenota direttamente",
           "direct_txt": "Prenotando dal sito ricevi la guida dell'ospite: luoghi da visitare con orari e biglietti, spiagge consigliate in base al vento, sagre e feste, piatti tipici.",
           "airport": "Aeroporto di Palermo"},
    "en": {"sub": "Your home between the sea and the hills. An authentic stay in the heart of north-western Sicily.",
           "apt": "The apartment", "apt_txt": "{rooms} bedrooms, {baths} bathroom, kitchen and living room, for up to {guests} guests.",
           "amen": "Amenities", "where": "Location",
           "where_txt": "In the fishing village of Trappeto, province of Palermo, on the Gulf of Castellammare: halfway between Palermo and Trapani, close to the beaches and nature reserves of the coast.",
           "dist": "Straight-line distances", "direct": "Book direct",
           "direct_txt": "Book on this site and get the guest guide: places to visit with opening hours and tickets, beaches picked by the wind, festivals and typical dishes.",
           "airport": "Palermo airport"},
    "es": {"sub": "Tu hogar entre el mar y las colinas. Una estancia auténtica en el corazón de la costa noroccidental siciliana.",
           "apt": "El apartamento", "apt_txt": "{rooms} dormitorios, {baths} baño, cocina y salón, para un máximo de {guests} huéspedes.",
           "amen": "Servicios", "where": "Ubicación",
           "where_txt": "En el pueblo marinero de Trappeto, provincia de Palermo, en el golfo de Castellammare: a medio camino entre Palermo y Trapani, cerca de las playas y reservas de la costa.",
           "dist": "Distancias en línea recta", "direct": "Reserva directa",
           "direct_txt": "Reservando en este sitio recibes la guía del huésped: lugares con horarios y entradas, playas según el viento, fiestas y platos típicos.",
           "airport": "Aeropuerto de Palermo"},
    "fr": {"sub": "Votre maison entre la mer et les collines. Un séjour authentique au cœur de la côte nord-ouest sicilienne.",
           "apt": "L'appartement", "apt_txt": "{rooms} chambres, {baths} salle de bain, cuisine et séjour, jusqu'à {guests} personnes.",
           "amen": "Équipements", "where": "Emplacement",
           "where_txt": "Dans le village de pêcheurs de Trappeto, province de Palerme, sur le golfe de Castellammare : à mi-chemin entre Palerme et Trapani, près des plages et des réserves de la côte.",
           "dist": "Distances à vol d'oiseau", "direct": "Réservez en direct",
           "direct_txt": "En réservant sur ce site, vous recevez le guide de l'hôte : lieux à visiter avec horaires et billets, plages selon le vent, fêtes et plats typiques.",
           "airport": "Aéroport de Palerme"},
    "de": {"sub": "Ihr Zuhause zwischen Meer und Hügeln. Ein authentischer Aufenthalt im Herzen der nordwestsizilianischen Küste.",
           "apt": "Die Wohnung", "apt_txt": "{rooms} Schlafzimmer, {baths} Bad, Küche und Wohnzimmer, für bis zu {guests} Gäste.",
           "amen": "Ausstattung", "where": "Lage",
           "where_txt": "Im Fischerdorf Trappeto, Provinz Palermo, am Golf von Castellammare: auf halbem Weg zwischen Palermo und Trapani, nahe den Stränden und Naturreservaten der Küste.",
           "dist": "Entfernungen (Luftlinie)", "direct": "Direkt buchen",
           "direct_txt": "Bei einer Buchung über diese Seite erhältst du den Gäste-Guide: Sehenswürdigkeiten mit Öffnungszeiten und Tickets, Strände je nach Wind, Feste und typische Gerichte.",
           "airport": "Flughafen Palermo"},
}


SHELL = json.loads((Path(__file__).parent / "assets" / "home_shell.json").read_text(encoding="utf-8"))
FLAGS = {"it": "🇮🇹", "en": "🇬🇧", "es": "🇪🇸", "fr": "🇫🇷", "de": "🇩🇪"}


def icon(name: str, size: int = 18, cls: str = "") -> str:
    return (f'<svg class="i {cls}" width="{size}" height="{size}" viewBox="0 0 24 24" aria-hidden="true">'
            f'<path d="{SHELL["icons"][name]}" fill="currentColor"/></svg>')


def home_shell(lang: str, price: float, href, alt: str) -> str:
    """Static copy of the top of the home page (header, photo, booking card), drawn by the server so visitors
    see it at once; the app replaces it as soon as it has loaded. Kept in step with app/(guest)/index.tsx."""
    t = SHELL["text"][lang]
    nav = [("", "nav.home", "home-variant"), ("services", "services.tab", "room-service-outline"),
           ("map", "services.itineraries_tab", "map-marker-path"), ("info", None, "information-outline")]
    label = lambda k: "Info" if k is None else t[k]  # noqa: E731
    links = "".join(f'<a class="{"on" if not path else ""}" href="{e(href(path))}">{e(label(k))}</a>' for path, k, _ in nav)
    tabs = "".join(f'<a class="{"on" if not path else ""}" href="{e(href(path))}">{icon(ic, 24)}<span>{e(label(k))}</span></a>'
                   for path, k, ic in nav)
    lang_btn = f'<span class="lang">{FLAGS[lang]} {lang.upper()}{icon("chevron-down", 16)}</span>'
    brand = '<span class="kick">TRAPPETO · SICILIA</span><span class="brand">Appartamento Matteo</span>'
    preview = f'<span class="pill">{e(t["lock.see_preview"])}</span>'
    chev = icon("chevron-right", 20, "chev")
    def perk(ic, key, path=None, locked=False):
        inner = f'<span class="pi">{icon(ic)}</span><span class="pt">{e(t[key])}</span>{preview if locked else chev}'
        return f'<a class="perk" href="{e(href(path))}">{inner}</a>' if path else f'<div class="perk">{inner}</div>'
    guide = (f'<div class="guide"><div class="gh">{icon("compass-outline")}<b>{e(t["home_new.guide_title"])}</b></div>'
             + perk("bank-outline", "home_new.perk_places", "places", True)
             + perk("weather-windy", "home_new.perk_beaches", "beaches", True)
             + perk("calendar-star", "home_new.perk_festivals", "festivals")
             + perk("silverware-fork-knife", "home_new.perk_food", "food", True) + "</div>")
    perks = (f'<p class="pt2">{e(t["home_new.perks_title"])}</p>'
             f'<div class="code"><span class="ci">{icon("key-variant", 22)}</span><span><b>{e(t["lock.home_code_title"])}</b>'
             f'<small>{e(t["lock.home_note"])}</small></span></div>'
             f'<div class="perks">{perk("key-chain-variant", "home_new.perk_keyring")}{guide}'
             f'{perk("map-marker-path", "home_new.perk_itinerary", "map")}</div>')
    price_html = (f'<div class="price"><div><span class="from">{e(t["booking.from"])}</span>'
                  f'<span class="eur">€{price:g}<small> {e(t["booking.per_night"])}</small></span></div>'
                  f'<span class="nofee">{icon("tag-outline", 14)}{e(t["home_new.no_fees_badge"])}</span></div>')
    cal = (f'<div class="cal"><p class="pt2">{e(t["home_new.pick_dates"])}</p><div class="calbox"></div></div>'
           f'<a class="cta" href="{e(href("booking"))}">{icon("calendar-check")}{e(t["home_new.see_availability"])}</a>')
    return (
        f'<header class="hs-top"><div class="hs-in">{brand_link(href, brand)}<nav class="hs-nav">{links}</nav>'
        f'<div class="hs-right">{lang_btn}<a class="book" href="{e(href("booking"))}">{icon("calendar-check")}'
        f'<span>{e(t["nav.book"])}</span></a></div></div></header>'
        f'<div class="hs-heroWrap"><section class="hs-hero"><img src="{e(HERO_URL)}" alt="{e(alt)}" width="968" height="648" fetchpriority="high">'
        f'<div class="hs-heroTxt"><div class="hs-col"><h1>Appartamento Matteo</h1><p>{e(t["hero.subtitle"])}</p></div></div></section></div>'
        f'<div class="hs-body"><div class="hs-main"><div class="hs-card hs-phoneCard">{price_html}{perks}{cal}</div>'
        f'<div class="hs-card hs-perksCard">{perks}</div></div>'
        f'<aside class="hs-side"><div class="hs-card">{price_html}{cal}</div></aside></div>'
        f'<nav class="hs-tabs">{tabs}</nav>')


def brand_link(href, brand: str) -> str:
    return f'<a class="hs-brand" href="{e(href(""))}">{brand}</a>'


async def home_html(db, lang: str, link, href=None) -> tuple[str, str]:
    """(hero, content) of the home page."""
    H = HOME[lang]
    prop = await db.settings.find_one({"_id": "property"}, {"_id": 0}) or {}
    hero = ""
    if HERO_URL and href:
        alt = SHELL["text"][lang]["ui.hero_alt"]
        fees = await db.settings.find_one({"_id": "fees"}, {"_id": 0, "base_price_per_night": 1}) or {}
        hero = home_shell(lang, float(fees.get("base_price_per_night") or 80), href, alt)
    elif HERO_URL:
        alt = {"it": "Il porto e la costa di Trappeto al tramonto", "en": "Trappeto harbour and coastline at sunset",
               "es": "El puerto y la costa de Trappeto al atardecer", "fr": "Le port et la côte de Trappeto au coucher du soleil",
               "de": "Hafen und Küste von Trappeto bei Sonnenuntergang"}[lang]
        hero = (f'<section class="hero"><img src="{e(HERO_URL)}" alt="{e(alt)}" width="968" height="648" fetchpriority="high">'
                f"<div><h1>Appartamento Matteo</h1><p>{e(H['sub'])}</p></div></section>")
    parts = [] if hero else ["<h1>Appartamento Matteo · Trappeto</h1>"]
    parts.append(f"<h2>{e(H['apt'])}</h2>")
    parts.append("<p>" + e(H["apt_txt"].format(rooms=prop.get("rooms") or 2, baths=prop.get("bathrooms") or 1,
                                                guests=prop.get("max_guests") or 5)) + "</p>")
    if lang == "it" and prop.get("description"):
        parts.append(f"<p>{e(prop['description'])}</p>")
    amen = [AMENITIES.get(a, {}).get(lang, a) if lang != "it" else a for a in (prop.get("amenities") or [])]
    if amen:
        parts.append(f"<h2>{e(H['amen'])}</h2><ul>" + "".join(f"<li>{e(a)}</li>" for a in amen) + "</ul>")
    parts.append(f"<h2>{e(H['where'])}</h2><p>{e(H['where_txt'])}</p>")
    parts.append(f"<p>{e(H['dist'])}:</p><ul>" + "".join(
        f"<li>{e(H['airport'] if en else name)}: {km} km</li>" for name, en, km in DISTANCES) + "</ul>")
    parts.append(f"<address>{e(BUSINESS['streetAddress'])}, {e(BUSINESS['postalCode'])} Trappeto (PA), Italia · "
                 f'<a href="tel:{e(BUSINESS["telephone"].replace(" ", ""))}">{e(BUSINESS["telephone"])}</a></address>')
    parts.append(f"<h2>{e(H['direct'])}</h2><p>{e(H['direct_txt'])}</p><p>{link('booking', NAV['booking'][lang])}</p>")
    return hero, "".join(parts)


def e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def cut(s: str, n: int = 158) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def base_url(request: Request) -> str:
    env = (os.environ.get("SITE_URL") or "").strip().rstrip("/")
    if env:
        return env
    proto = request.headers.get("x-forwarded-proto", request.url.scheme or "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    return f"{proto}://{host}"


def pick_lang(request: Request) -> tuple[str, bool]:
    """(language, explicit). Explicit when ?lang= is a supported language."""
    q = (request.query_params.get("lang") or "").lower()[:2]
    if q in LANGS:
        return q, True
    for part in (request.headers.get("accept-language") or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code, False
    return "en", False  # crawlers send no language; their browser renders the app in English


# Short values that also come from other sources (ticket data, admin) without a stored translation.
# Same list as COMMON_VALUES in frontend/src/lib/queries.ts.
COMMON_VALUES = {
    "Gratis": {"en": "Free", "es": "Gratis", "fr": "Gratuit", "de": "Kostenlos"},
    "Sempre accessibile": {"en": "Always open", "es": "Siempre accesible", "fr": "Toujours accessible", "de": "Immer zugänglich"},
    "Orari variabili: controlla prima di andare": {
        "en": "Hours vary: check before you go", "es": "Horario variable: compruébalo antes de ir",
        "fr": "Horaires variables : vérifiez avant d'y aller", "de": "Wechselnde Öffnungszeiten: vorher prüfen"},
}


def poi_text(p: dict, field: str, lang: str) -> str:
    v = p.get(field) or ""
    if lang == "it" or not v:
        return v
    if (p.get("i18n_src") or {}).get(field) == v:
        tr = ((p.get("i18n") or {}).get(lang) or {}).get(field)
        if tr:
            return tr
    return COMMON_VALUES.get(v.strip(), {}).get(lang) or v


def page_url(base: str, path: str, lang: Optional[str]) -> str:
    u = f"{base}/{path}" if path else f"{base}/"
    return f"{u}?lang={lang}" if lang else u


async def resolve(db, path: str, lang: str):
    """Return a page dict or None (404). path has no leading/trailing slash."""
    if path in STATIC:
        title, desc = T[path][lang]
        return {"kind": path or "home", "title": title, "desc": desc}
    m = re.fullmatch(r"place/([A-Za-z0-9-]{8,64})", path)
    if m:
        p = await db.pois.find_one({"id": m.group(1)}, {"_id": 0})
        if not p:
            return None
        if p.get("beach_role") == "beach" and p.get("beach_id"):  # shown only in the Beaches section
            return await beach_page(db, p["beach_id"], lang)
        return {"kind": "place", "poi": p, "title": place_title(p, lang),
                "desc": cut(poi_text(p, "description", lang)) or T["places"][lang][1]}
    m = re.fullmatch(r"beach/([a-z0-9-]{2,64})", path)
    if m:
        return await beach_page(db, m.group(1), lang)
    m = re.fullmatch(r"food/([a-z0-9-]{2,64})", path)
    if m:
        d = DISHES.get(m.group(1))
        o = await db.dish_overrides.find_one({"id": m.group(1)}, {"_id": 0}) if db is not None else None
        if o and o.get("hidden"):
            return None
        if not d and not o:
            return None
        d = dict(d or {"id": m.group(1), "name": "", "region": "", "text": {}})
        tx = dict((d.get("text") or {}).get(lang) or (d.get("text") or {}).get("it") or {})
        if o:  # admin changes are in Italian and replace the built-in text
            d["name"] = o.get("name") or d["name"]
            d["region"] = o.get("region") or d["region"]
            if o.get("description"):
                tx["description"] = o["description"]
            if o.get("ingredients"):
                tx["ingredients"] = o["ingredients"]
        d["tx"] = tx
        return {"kind": "dish", "dish": d,
                "title": dish_title(d, lang),
                "desc": cut(tx.get("description", "")) or T["food"][lang][1]}
    return None


async def body_html(db, page: dict, lang: str, base: str, explicit: bool) -> str:
    L = lang if explicit else None
    hero = ""
    link = lambda p, text: f'<a href="{e(page_url("", p, L) or "/")}">{e(text)}</a>'  # noqa: E731
    parts = []
    kind = page["kind"]
    if kind == "place":
        p = page["poi"]
        parts.append(f"<h1>{e(p['name'])}</h1><p>{e(p.get('town') or '')}</p><p>{e(poi_text(p, 'description', lang))}</p><ul>")
        for f in ("hours", "duration", "price", "how_to"):
            v = poi_text(p, f, lang)
            if v:
                parts.append(f"<li><strong>{e(LABELS[f][lang])}:</strong> {e(v)}</li>")
        parts.append("</ul>")
        if p.get("ticket_url"):
            parts.append(f'<p><a href="{e(p["ticket_url"])}" rel="nofollow">{e(p["ticket_url"])}</a></p>')
        upd = updated_label(p.get("info_updated"), lang)
        if upd:
            parts.append(f"<p><small>{e(UPDATED[lang].format(date=upd))}</small></p>")
        parts.append(f"<p>{link('places', NAV['places'][lang])}</p>")
    elif kind == "beach":
        b = page["beach"]
        parts.append(f"<h1>{e(b['name'])}</h1><p>{e(b.get('location'))}</p><p>{e(b['tx'].get('desc'))}</p><ul>")
        for f in ("type", "access", "seabed", "parking_info"):
            if b["tx"].get(f):
                parts.append(f"<li><strong>{e(BEACH_LABELS[f][lang])}:</strong> {e(b['tx'][f])}</li>")
        parts.append("</ul>")
        if b["tx"].get("tips"):
            parts.append(f"<p>{e(b['tx']['tips'])}</p>")
        if page.get("poi"):
            parts.append(f"<p>{link('place/' + page['poi']['id'], page['poi']['name'])}</p>")
        parts.append(f"<p>{link('beaches', NAV['beaches'][lang])}</p>")
    elif kind == "dish":
        d = page["dish"]
        parts.append(f"<h1>{e(d['name'])}</h1><p>{e(d.get('region'))}</p><p>{e(d['tx'].get('description'))}</p>")
        ing = d["tx"].get("ingredients") or []
        if ing:
            parts.append(f"<h2>{e(LABELS['ingredients'][lang])}</h2><ul>" + "".join(f"<li>{e(i)}</li>" for i in ing) + "</ul>")
        parts.append(f"<p>{link('food', NAV['food'][lang])}</p>")
    elif kind == "404":
        parts.append(f"<h1>{e(page['title'])}</h1><p>{e(LABELS['notfound'][lang])}</p>")
    elif kind == "home":
        hero, content = await home_html(db, lang, link, lambda p: page_url("", p, L) or "/")
        parts.append(content)
    else:
        parts.append(f"<h1>{e(NAV[page.get('path', '')][lang])}</h1><p>{e(page['desc'])}</p>")
        if kind == "places":
            pois = await db.pois.find({"beach_role": {"$ne": "beach"}}, {"_id": 0, "id": 1, "name": 1, "town": 1}).sort("name", 1).to_list(1000)
            parts.append("<ul>" + "".join(f"<li>{link('place/' + p['id'], p['name'])} · {e(p.get('town'))}</li>" for p in pois) + "</ul>")
        elif kind == "food":
            parts.append("<ul>" + "".join(f"<li>{link('food/' + d['id'], d['name'])} · {e(d['region'])}</li>" for d in GUIDE["dishes"]) + "</ul>")
        elif kind == "beaches":
            beaches = [b for b in (await beach_list(db)) if b]
            parts.append("<ul>" + "".join(f"<li>{link('beach/' + b['id'], b['name'])} · {e(b['location'])}</li>" for b in beaches) + "</ul>")
    nav = " · ".join(link(k, NAV[k][lang]) for k in ("", "services", "places", "beaches", "food", "festivals", "map", "photos", "info", "booking"))
    cls = "seo home" if kind == "home" and hero.startswith("<header") else "seo"
    return f'<div class="{cls}">{hero}<main>{"".join(parts)}<nav>{nav}</nav></main></div>'


async def head_html(db, page: dict, path: str, lang: str, explicit: bool, base: str, prebuilt: bool = False) -> str:
    path = page.get("canonical_path") or path  # e.g. an attraction shown only as a beach points to the beach page
    canonical = page_url(base, path, lang if explicit else None)
    tags = [f"<title>{e(page['title'])}</title>",
            f'<meta name="description" content="{e(page["desc"])}">']
    if page["kind"] == "404":
        tags.append('<meta name="robots" content="noindex">')
    else:
        tags.append(f'<link rel="canonical" href="{e(canonical)}">')
        tags += [f'<link rel="alternate" hreflang="{l}" href="{e(page_url(base, path, l))}">' for l in LANGS]
        tags.append(f'<link rel="alternate" hreflang="x-default" href="{e(page_url(base, path, None))}">')
    image = f"{base}/api/og-image.jpg"
    if page["kind"] == "beach" and (page["beach"].get("image") or "").startswith("/api/"):
        image = base + page["beach"]["image"]
    if page["kind"] == "place" and (page["poi"].get("image_url") or "").startswith("/api/"):
        image = base + page["poi"]["image_url"]
    tags += [
        '<meta property="og:type" content="website">',
        '<meta property="og:site_name" content="Appartamento Matteo">',
        f'<meta property="og:title" content="{e(page["title"])}">',
        f'<meta property="og:description" content="{e(page["desc"])}">',
        f'<meta property="og:url" content="{e(canonical)}">',
        f'<meta property="og:image" content="{e(image)}">',
        f'<meta property="og:locale" content="{OG_LOCALE[lang]}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    ld = await json_ld(db, page, lang, base, canonical, image)
    if ld:
        tags.append('<script type="application/ld+json">' + json.dumps(ld, ensure_ascii=False).replace("</", "<\\/") + "</script>")
    if page["kind"] == "home" and HERO_URL:
        tags.append(f'<link rel="preload" as="image" href="{e(HERO_URL)}" fetchpriority="high">')
    if not prebuilt:
        tags.append(f"<style>{CSS}{HOME_CSS if page['kind'] == 'home' else ''}</style>{LOADER_JS}")
    return "".join(tags)


async def json_ld(db, page: dict, lang: str, base: str, url: str, image: str):
    kind = page["kind"]
    if kind == "home":
        prop = await db.settings.find_one({"_id": "property"}, {"_id": 0}) or {}
        amen = [AMENITIES.get(a, {}).get(lang, a) if lang != "it" else a for a in (prop.get("amenities") or [])][:20]
        lodging = {
            "@type": "LodgingBusiness", "@id": f"{base}/#lodging", "name": "Appartamento Matteo",
            "description": page["desc"], "url": url, "image": image, "telephone": BUSINESS["telephone"], "email": BUSINESS["email"],
            "address": {"@type": "PostalAddress", "streetAddress": BUSINESS["streetAddress"], "addressLocality": "Trappeto",
                        "addressRegion": "PA", "postalCode": BUSINESS["postalCode"], "addressCountry": "IT"},
            "geo": {"@type": "GeoCoordinates", "latitude": HOME_GEO[0], "longitude": HOME_GEO[1]},
            "sameAs": BUSINESS["sameAs"],
            "numberOfRooms": prop.get("rooms") or None,
            "amenityFeature": [{"@type": "LocationFeatureSpecification", "name": a, "value": True} for a in amen] or None,
        }
        site = {"@type": "WebSite", "@id": f"{base}/#website", "name": "Appartamento Matteo", "url": f"{base}/",
                "inLanguage": LANGS, "publisher": {"@id": f"{base}/#lodging"}}
        return {"@context": "https://schema.org", "@graph": [site, {k: v for k, v in lodging.items() if v}]}
    if kind == "beach":
        b = page["beach"]
        data = {"@context": "https://schema.org", "@type": "Beach", "name": b["name"], "description": b["tx"].get("desc") or "",
                "url": url, "address": {"@type": "PostalAddress", "addressLocality": b.get("location") or "", "addressCountry": "IT"}}
        if b.get("lat") is not None:
            data["geo"] = {"@type": "GeoCoordinates", "latitude": b["lat"], "longitude": b["lng"]}
        if image and not image.endswith("/api/og-image.jpg"):
            data["image"] = image
        return data
    if kind == "place":
        p = page["poi"]
        data = {"@context": "https://schema.org", "@type": "TouristAttraction", "name": p["name"],
                "description": poi_text(p, "description", lang), "url": url,
                "geo": {"@type": "GeoCoordinates", "latitude": p.get("lat"), "longitude": p.get("lng")},
                "address": {"@type": "PostalAddress", "addressLocality": p.get("town") or "", "addressCountry": "IT"}}
        if (p.get("image_url") or "").startswith("/api/"):
            data["image"] = base + p["image_url"]
        if (p.get("price") or "").strip().lower() in ("gratis", "gratuito", "ingresso libero"):
            data["isAccessibleForFree"] = True
        return data
    return None


# Ownership checks of search engine consoles (Google Search Console, Bing Webmaster Tools).
SITE_VERIFICATION = [
    ("google-site-verification", "TmCzf6b7xIZU_EMjrq5M28WdyPzWSIh7XsNvVPOvMXQ"),
]


def inject(index_html: str, head: str, body: str, lang: str, noindex: bool = False) -> str:
    out = re.sub(r"<title[^>]*>.*?</title>", "", index_html, flags=re.S)
    out = re.sub(r'<html lang="[^"]*"', f'<html lang="{lang}"', out, count=1)
    # The readable content below replaces the default English "enable JavaScript" notice.
    out = re.sub(r"<noscript>.*?</noscript>", "", out, count=1, flags=re.S)
    if noindex:
        head += '<meta name="robots" content="noindex, nofollow">'
    head = "".join(f'<meta name="{n}" content="{e(c)}">' for n, c in SITE_VERIFICATION) + head
    out = out.replace("</head>", head + "</head>", 1)
    out = out.replace('<div id="root"></div>', f'<div id="root">{body}</div>', 1)
    return out


def page_lang(request: Request) -> tuple[str, bool]:
    """Language of the pre-built page to send: the same one the app will choose in the
    browser (?lang=, else the browser's first language, else Italian), so the page the
    server sends and the app agree. No Accept-Language at all (crawlers): English."""
    q = (request.query_params.get("lang") or "").lower()[:2]
    if q in LANGS:
        return q, True
    header = (request.headers.get("accept-language") or "").strip()
    if not header:
        return "en", False
    code = header.split(",")[0].split(";")[0].strip().lower()[:2]
    return (code if code in LANGS else "it"), False


# Pages with an id in the address (place/…, beach/…, food/…): the pre-built page has no data
# (it would only show the app's spinner), so it gets the readable text below instead.
DETAIL_KINDS = {"place", "beach", "dish"}


def replace_root(page_html: str, body: str) -> str:
    start = page_html.find('<div id="root">')
    end = page_html.find("<script", start)
    if start < 0 or end < 0:
        return page_html
    return page_html[:start] + f'<div id="root">{body}</div>' + page_html[end:]


async def render_prebuilt(db, request: Request, path: str, find_page) -> HTMLResponse:
    """Send the page already drawn by the app at build time (web "static" output), with the
    title, description, language links and structured data of seo.py in its head."""
    path = path.strip("/")
    lang, explicit = page_lang(request)
    base = base_url(request)
    headers = {"Cache-Control": "no-cache", "Vary": "Accept-Language"}
    file = find_page(lang, path)
    if path == "admin" or path.startswith("admin/"):
        headers["X-Robots-Tag"] = "noindex, nofollow"
        html_text = (file or find_page(lang, "+not-found")).read_text(encoding="utf-8")
        return HTMLResponse(inject(html_text, "<title>Admin · Appartamento Matteo</title>", "", lang, noindex=True), headers=headers)
    page = await resolve(db, path, lang)
    status = 200
    if page is None or file is None:
        status = 404
        page = {"kind": "404", "title": PAGE_TEMPLATES["404"][lang], "desc": LABELS["notfound"][lang]}
        file = find_page(lang, "+not-found")
    page["path"] = path
    detail = page["kind"] in DETAIL_KINDS
    head = await head_html(db, page, path, lang, explicit, base, prebuilt=not detail)
    html_text = inject(file.read_text(encoding="utf-8"), head, "", lang)
    if detail:
        html_text = replace_root(html_text, await body_html(db, page, lang, base, explicit))
    return HTMLResponse(html_text, status_code=status, headers=headers)


async def render(db, request: Request, path: str, index_html: str) -> HTMLResponse:
    path = path.strip("/")
    lang, explicit = pick_lang(request)
    base = base_url(request)
    headers = {"Cache-Control": "no-cache", "Vary": "Accept-Language"}
    if path == "admin" or path.startswith("admin/"):
        title = "Admin · Appartamento Matteo"
        headers["X-Robots-Tag"] = "noindex, nofollow"
        return HTMLResponse(inject(index_html, f"<title>{title}</title>", "", lang, noindex=True), headers=headers)
    page = await resolve(db, path, lang)
    status = 200
    if page is None:
        status = 404
        page = {"kind": "404", "title": PAGE_TEMPLATES["404"][lang], "desc": LABELS["notfound"][lang]}
    page["path"] = path
    head = await head_html(db, page, path, lang, explicit, base)
    body = await body_html(db, page, lang, base, explicit)
    return HTMLResponse(inject(index_html, head, body, lang), status_code=status, headers=headers)


async def sitemap_xml(db, request: Request) -> Response:
    base = base_url(request)
    paths = [p for p in STATIC]
    pois = await db.pois.find({"beach_role": {"$ne": "beach"}}, {"_id": 0, "id": 1}).to_list(2000)
    paths += [f"place/{p['id']}" for p in pois if p.get("id")]
    paths += [f"beach/{b['id']}" for b in await beach_list(db)]
    hidden = {o["id"] async for o in db.dish_overrides.find({"hidden": True}, {"_id": 0, "id": 1})}
    paths += [f"food/{d}" for d in DISHES if d not in hidden]
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">']
    for path in paths:
        alts = "".join(f'<xhtml:link rel="alternate" hreflang="{l}" href="{e(page_url(base, path, l))}"/>' for l in LANGS)
        alts += f'<xhtml:link rel="alternate" hreflang="x-default" href="{e(page_url(base, path, None))}"/>'
        for l in LANGS:
            out.append(f"<url><loc>{e(page_url(base, path, l))}</loc>{alts}</url>")
    out.append("</urlset>")
    return Response("".join(out), media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


def robots_txt(request: Request) -> Response:
    base = base_url(request)
    body = f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /__accesso\n\nSitemap: {base}/sitemap.xml\n"
    return Response(body, media_type="text/plain")


async def og_image(db) -> Response:
    """First apartment photo as a real image, for link previews (WhatsApp, Facebook) and JSON-LD."""
    doc = await db.photos.find_one({}, {"_id": 0, "data_url": 1}, sort=[("order", 1)])
    data_url = (doc or {}).get("data_url") or ""
    if data_url.startswith("/api/files/"):
        return RedirectResponse(data_url, status_code=302)
    if data_url.startswith("data:") and "," in data_url:
        header, b64 = data_url.split(",", 1)
        mime = header[5:].split(";")[0] or "image/jpeg"
        return Response(base64.b64decode(b64), media_type=mime, headers={"Cache-Control": "public, max-age=86400"})
    logo = Path(__file__).parent / "assets" / "matteo-logo.jpg"
    return Response(logo.read_bytes(), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})



async def llms_txt(db, request: Request) -> Response:
    """Plain-text summary for AI assistants (llmstxt.org): what the place is, prices, contacts, guide pages.
    Built from the live data, so prices and counts stay current."""
    base = base_url(request)
    prop = await db.settings.find_one({"_id": "property"}, {"_id": 0}) or {}
    fees = await db.settings.find_one({"_id": "fees"}, {"_id": 0}) or {}
    n_pois = await db.pois.count_documents({"beach_role": {"$ne": "beach"}})
    eur = lambda v: f"€{float(v):g}"  # noqa: E731
    amen = ", ".join(AMENITIES.get(a, {}).get("en", a) for a in (prop.get("amenities") or []))
    lines = [
        "# Appartamento Matteo",
        "",
        "> Holiday apartment in Trappeto (province of Palermo), on the north-west coast of Sicily, between Palermo and"
        " Trapani. Booked directly on this website, with no booking fees; the booking includes a code that unlocks the"
        " host's guide to sights, beaches, festivals and Sicilian food.",
        "",
        "## Facts",
        f"- Address: {BUSINESS['streetAddress']}, {BUSINESS['postalCode']} Trappeto (PA), Italy",
        f"- Phone and WhatsApp: {BUSINESS['telephone']}",
        f"- Email: {BUSINESS['email']}",
        f"- Guests: up to {prop.get('max_guests') or 5}; bedrooms: {prop.get('rooms') or 2}; bathrooms: {prop.get('bathrooms') or 1}",
        f"- Amenities: {amen}" if amen else "",
        "- Languages of the site: Italian, English, Spanish, French, German (add ?lang=it|en|es|fr|de to any page)",
        "",
        "## Prices (direct booking)",
        f"- From {eur(fees.get('base_price_per_night', 80))} per night for {int(fees.get('base_guests', 2))} guests"
        + (f"; on Booking.com from {eur(fees['base_booking_price_per_night'])}" if fees.get("base_booking_price_per_night") else ""),
        f"- Extra guest: {eur(fees.get('extra_person_per_night', 15))} per night; cleaning: {eur(fees.get('cleaning_fee', 40))} per stay",
        f"- Air conditioning: {eur(fees.get('ac_per_night', 5))} per night; tourist tax: {eur(fees.get('tourist_tax_per_person_per_night', 2))} per person per night",
        "- Prices vary by date: check availability and the exact quote on the booking page.",
        "",
        "## Pages",
        f"- [Home]({base}/?lang=en): the apartment, photos and what is included",
        f"- [Book]({base}/booking?lang=en): availability calendar and price for your dates",
        f"- [Places and attractions]({base}/places?lang=en): {n_pois} sights between Palermo and Trapani with hours, prices,"
        " directions from Trappeto and official ticket links (one page each, listed in the sitemap)",
        f"- [Beaches]({base}/beaches?lang=en): {len(await beach_list(db))} beaches and which ones suit today's wind",
        f"- [Sicilian food]({base}/food?lang=en): {len(GUIDE['dishes'])} traditional dishes of Palermo and Trapani",
        f"- [Festivals]({base}/festivals?lang=en): food fairs, patron-saint feasts and holidays in every town of the two provinces",
        f"- [Itineraries]({base}/map?lang=en): suggested day trips from Trappeto",
        f"- [Information and contact]({base}/info?lang=en)",
        "",
        "## Optional",
        f"- [Sitemap]({base}/sitemap.xml): every page in every language",
        f"- [Booking.com listing]({BUSINESS['sameAs'][0]})",
        "",
    ]
    return Response("\n".join(l for l in lines if l is not None) , media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})
