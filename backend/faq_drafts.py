"""FAQ drafts prepared for the host (December 2026): the questions guests ask most, answered with the
data already on the site. They are saved as drafts (not published): the host reads, edits, publishes or
deletes them in Admin → FAQ. Answers marked "DA COMPLETARE" need a fact only the host knows.
Inserted once; a question already present with an answer is never touched."""

from datetime import datetime, timezone
import uuid

META_ID = "faq_drafts_2026_12"
TODO = "⚠️ DA COMPLETARE: "

# Question texts equal to the old empty stubs (carmelo_content.FAQ_SEED_STUBS) fill those stubs instead of
# adding a copy.
FAQ_DRAFTS = [
    # Prenotazione e prezzi
    ("pratico", 100, "Come si prenota sul sito?",
     "Nella pagina Prenota scegli le date di arrivo e partenza e il numero di ospiti: vedi subito il prezzo. "
     "Premi \"Invia richiesta\": si apre WhatsApp con il messaggio già scritto per l'host, che ti risponde e conferma la prenotazione."),
    ("pratico", 99, "Quanto costa una notte?",
     "Da aprile a ottobre 2027 il prezzo va da 58 € a 110 € a notte per 2 ospiti, secondo il periodo "
     "(più alto ad agosto). Ogni ospite in più costa 15 € a notte. Il prezzo esatto per le tue date compare nella pagina Prenota."),
    ("pratico", 98, "Conviene prenotare sul sito invece che su Booking?",
     "Sì: prenotando direttamente sul sito paghi 10 € in meno a notte rispetto a Booking.com, e parli direttamente con l'host."),
    ("pratico", 97, "C'è un soggiorno minimo?",
     "Sì, il soggiorno minimo è di 6 notti."),
    ("pratico", 96, "Si può prenotare fuori da aprile–ottobre?",
     "Sì. Per le date fuori da aprile–ottobre il prezzo non è pubblicato: scegli le date nella pagina Prenota e "
     "invia la richiesta: l'host ti risponderà con il prezzo. Il soggiorno minimo resta di 6 notti."),
    ("pratico", 95, "Bisogna pagare la tassa di soggiorno? Quanto?",
     "Sì: 1 € a persona a notte, per un massimo di 6 notti, da pagare in contanti all'arrivo. Non è compresa nel prezzo della prenotazione."),
    ("pratico", 94, "Ci sono costi di pulizia?",
     "No, la pulizia finale non si paga."),
    ("pratico", 93, "Quali metodi di pagamento sono accettati?",
     TODO + "scrivi come si paga il soggiorno (bonifico, contanti, carta, acconto?). "
     "All'arrivo si pagano in contanti la tassa di soggiorno e, se usata, l'aria condizionata (5 € a notte)."),
    ("pratico", 92, "Quali sono le politiche di cancellazione?",
     TODO + "scrivi fino a quando si può cancellare gratis e cosa succede dopo."),
    # Arrivo
    ("arrivo", 100, "A che ora è il check-in e a che ora il check-out?",
     TODO + "scrivi gli orari di arrivo e di partenza (es. check-in dalle 15:00, check-out entro le 10:00)."),
    ("arrivo", 99, "Qual è l'indirizzo esatto dell'appartamento?",
     "Via Gioacchino Rossini 40, 90040 Trappeto (PA), Sicilia."),
    ("arrivo", 98, "C'è la possibilità di parcheggio? È custodito?",
     "Puoi parcheggiare sulle strisce bianche di fronte all'appartamento. " + TODO + "scrivi se è sempre facile trovare posto."),
    # La casa
    ("casa", 100, "Quante persone può ospitare l'appartamento?",
     "Fino a 5 persone."),
    ("casa", 99, "Quante camere da letto e bagni ci sono?",
     "2 camere da letto e 1 bagno, più cucina e soggiorno."),
    ("casa", 98, "Cosa c'è nell'appartamento?",
     "Wi-Fi gratuito, cucina attrezzata, TV, lavatrice e aria condizionata (a pagamento). In soggiorno ci sono anche dei giochi "
     "per le serate. Per la sicurezza ci sono un estintore e un rilevatore di fumo e gas."),
    ("casa", 97, "C'è l'aria condizionata in tutte le stanze?",
     "L'aria condizionata c'è ed è a pagamento: 5 € a notte, in contanti all'arrivo, solo se decidi di usarla. "
     + TODO + "indica in quali stanze si trova."),
    ("casa", 96, "Lenzuola e asciugamani sono inclusi?",
     TODO + "scrivi se lenzuola e asciugamani sono inclusi (anche teli mare?)."),
    ("casa", 95, "C'è un kit di benvenuto (caffè, tè, prodotti tipici)?",
     "Sì: nel frigo trovi acqua, succo e vino, e ci sono le cialde per il caffè e qualcosa per la colazione del primo giorno."),
    ("casa", 94, "Sono ammessi animali domestici?",
     TODO + "scrivi se gli animali sono ammessi e a quali condizioni."),
    ("casa", 93, "Si può fumare nell'appartamento o in terrazza?",
     "In casa è vietato fumare. " + TODO + "scrivi se si può fumare in terrazza."),
    ("casa", 92, "Ci sono regole della casa?",
     "Sì: in casa non si fuma, non sono ammesse feste e possono pernottare solo gli ospiti della prenotazione."),
    # Spiaggia e dintorni
    ("spiaggia", 100, "Quanto dista la spiaggia dall'appartamento?",
     "L'appartamento è a pochi passi dal mare. " + TODO + "aggiungi la distanza a piedi (minuti o metri)."),
    ("spiaggia", 99, "Quali altre spiagge belle ci sono nei dintorni?",
     "Nella pagina Spiagge trovi 47 spiagge tra Palermo e Trapani, da Mondello a San Vito Lo Capo e Favignana. "
     "Con il codice della prenotazione, ogni giorno il sito ti consiglia quali scegliere in base al vento e al mare."),
    # Guida per gli ospiti
    ("servizi", 100, "Cosa ricevo dopo la prenotazione?",
     "Un codice personale che sblocca la guida del sito: luoghi da visitare con orari e biglietti, spiagge consigliate "
     "in base al vento, cucina siciliana, sagre e il tuo itinerario in PDF. Il codice vale fino al giorno della partenza."),
    ("servizi", 99, "Il WiFi è incluso? Qual è la velocità?",
     "Sì, il Wi-Fi è gratuito. Nome della rete e password li trovi nel manuale della casa, con il codice della prenotazione. "
     + TODO + "aggiungi la velocità, se la conosci."),
    # Emergenze
    ("emergenze", 100, "Chi posso contattare in caso di guasti o problemi?",
     "Scrivi o chiama l'host su WhatsApp al +39 388 161 1514."),
]


async def apply_faq_drafts(db) -> int:
    """Once: add the drafts (unpublished). Returns how many FAQs were added or filled."""
    if await db.app_meta.find_one({"_id": META_ID}):
        return 0
    now = datetime.now(timezone.utc).isoformat()
    n = 0
    for cat, prio, q, a in FAQ_DRAFTS:
        old = await db.carmelo_faqs.find_one({"question_it": q})
        if old:
            if (old.get("answer_it") or "").strip() or old.get("published"):
                continue  # the host's own answer: never touched
            await db.carmelo_faqs.update_one({"_id": old["_id"]}, {"$set": {
                "answer_it": a, "category": cat, "priority": prio, "draft_by": "claude", "updated_at": now}})
        else:
            await db.carmelo_faqs.insert_one({
                "id": str(uuid.uuid4()), "category": cat, "question_it": q, "answer_it": a, "keywords": [],
                "priority": prio, "published": False, "translations": {}, "asked_count": 0, "draft_by": "claude",
                "created_at": now, "updated_at": now})
        n += 1
    await db.app_meta.update_one({"_id": META_ID}, {"$set": {"done": True, "count": n, "at": now}}, upsert=True)
    return n


# Second pass (same month): fixes to the first texts. A draft is changed only while its answer is still
# exactly the first text, so whatever the host already edited stays as it is.
META_FIX = "faq_drafts_2026_12_fix1"
FIXES = {
    "Cosa c'è nell'appartamento?": (
        "Wi-Fi gratuito, aria condizionata, cucina attrezzata, TV, lavatrice e terrazza. In soggiorno ci sono anche dei giochi da tavolo.",
        None),
    "Si può prenotare fuori da aprile–ottobre?": (
        "Sì. Per le date fuori da aprile–ottobre il prezzo non è pubblicato: scegli le date nella pagina Prenota e "
        "invia la richiesta, l'host ti risponde con il prezzo. Il soggiorno minimo resta di 6 notti.", None),
    "Quali altre spiagge belle ci sono nei dintorni?": (
        "Nella pagina Spiagge trovi 47 spiagge tra Palermo e Trapani, da Mondello a San Vito Lo Capo e Favignana. "
        "Ogni giorno il sito consiglia quali scegliere in base al vento e al mare del giorno.", None),
}
RENAMED = {"Il WiFi è incluso? Qual è la velocità?": "Il Wi-Fi è incluso? Qual è la velocità?",
           "Il WiFi è incluso?": "Il Wi-Fi è incluso?"}


async def apply_faq_fixes(db) -> int:
    if await db.app_meta.find_one({"_id": META_FIX}):
        return 0
    new = {q: a for _c, _p, q, a in FAQ_DRAFTS}
    now = datetime.now(timezone.utc).isoformat()
    n = 0
    for q, (old, _) in FIXES.items():
        res = await db.carmelo_faqs.update_one({"question_it": q, "answer_it": old},
                                               {"$set": {"answer_it": new[q], "translations": {}, "updated_at": now}})
        n += res.modified_count
    for old_q, new_q in RENAMED.items():
        res = await db.carmelo_faqs.update_one({"question_it": old_q}, {"$set": {"question_it": new_q, "updated_at": now}})
        n += res.modified_count
    await db.app_meta.update_one({"_id": META_FIX}, {"$set": {"done": True, "count": n, "at": now}}, upsert=True)
    return n


# Third pass: spelling and punctuation in the answers the host wrote and published (asked by the host).
# Each one changes only while the text is still exactly as the host left it.
META_HOST_FIX = "faq_host_typos_2026_12"
HOST_FIXES = [  # (question, answer as written, new question or None, corrected answer)
    ('A che ora è il check-in e a che ora il check-out?',
     'Check-in dalle 15:00, check-out entro le 10:00',
     None,
     'Check-in dalle 15:00, check-out entro le 10:00.'),
    ('Chi posso contattare in caso di guasti o problemi?',
     'su WhatsApp il +39 388 161 1514.',
     None,
     "Scrivi o chiama l'host su WhatsApp al +39 388 161 1514."),
    ('Conviene prenotare sul sito invece che su Booking?',
     "Sì: prenotando direttamente sul sito paghi meno ispetto a Booking.com e parli direttamente con l'host, oltre a beneficiare di tutti i servizi presenti sul sito : itinerari,guida gastronomica locale,informazioni su spiaggie e attrazioni.",
     None,
     "Sì: prenotando direttamente sul sito paghi meno rispetto a Booking.com e parli direttamente con l'host. In più hai tutti i servizi del sito: itinerari, guida gastronomica locale, informazioni su spiagge e attrazioni."),
    ("C'è l'aria condizionata in tutte le stanze?",
     "L'aria condizionata c'è  in cucina e in salotto ed è a pagamento: 5 € a notte, in contanti all'arrivo, solo se decidi di usarla.",
     None,
     "L'aria condizionata c'è in cucina e in soggiorno ed è a pagamento: 5 € a notte, in contanti all'arrivo, solo se decidi di usarla."),
    ('Lenzuola e asciugamani sono inclusi?',
     'Si, lenzuola e asciugamani sono inclusi e anche i teli mare.',
     None,
     'Sì, lenzuola e asciugamani sono inclusi, e anche i teli mare.'),
    ('Sono ammessi animali domestici?',
     'Si, ma solo di piccola taglia',
     None,
     'Sì, ma solo di piccola taglia.'),
    ("Si può fumare nell'appartamento o in terrazza?",
     'In casa è vietato fumare. La casa non é dorata di terrazza in quanto si trova al primo piano',
     "Si può fumare nell'appartamento?",
     "In casa è vietato fumare. L'appartamento non ha la terrazza perché si trova al primo piano."),
    ('Quali metodi di pagamento sono accettati?',
     "Caparra tramite bonifico per bloccare la prenotazione . All'arrivo salda il resto della prenotazione la tassa di soggiorno e, se usata, l'aria condizionata (5 € a notte).",
     None,
     "Per bloccare la prenotazione si versa una caparra con bonifico. All'arrivo si salda il resto, insieme alla tassa di soggiorno e, se usata, all'aria condizionata (5 € a notte)."),
]


async def apply_host_fixes(db) -> int:
    if await db.app_meta.find_one({"_id": META_HOST_FIX}):
        return 0
    now = datetime.now(timezone.utc).isoformat()
    n = 0
    for q, old, new_q, new_a in HOST_FIXES:
        upd = {"answer_it": new_a, "translations": {}, "updated_at": now}
        if new_q:
            upd["question_it"] = new_q
        res = await db.carmelo_faqs.update_one({"question_it": q, "answer_it": old}, {"$set": upd})
        n += res.modified_count
    await db.app_meta.update_one({"_id": META_HOST_FIX}, {"$set": {"done": True, "count": n, "at": now}}, upsert=True)
    return n
