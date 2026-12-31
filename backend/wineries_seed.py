"""Le 15 cantine della brochure «Il vino della Sicilia occidentale» (dati verificati a dicembre 2026).
Caricate all'avvio SOLO se mancano: le modifiche fatte dall'admin restano.
**testo** = grassetto."""

WINERIES = [
 {
  "key": "cusumano",
  "n": 1,
  "name": "Cusumano",
  "place": "Partinico · Tenuta San Carlo",
  "experiences": [
   "«I tesori delle Tenute»: **€40** · 1 h 30 (ore 10:30 e 15:30)",
   "Percorsi più ricchi, con vini di punta e assaggi dello chef: **€70–90** · 2 h"
  ],
  "when": "Enoteca lun–ven 9:30–12:30 e 15:00–18:00",
  "book": "Obbligatoria, online. Gruppi condivisi fino a circa 8 persone",
  "url": "https://visit.cusumano.it/"
 },
 {
  "key": "cassara",
  "n": 2,
  "name": "Vini Cassarà",
  "place": "Alcamo · contrada Fiume, SS 113 km 335",
  "experiences": [
   "Visita della cantina e degustazione dei vini, con il limoncello di casa per finire",
   "In italiano o in inglese: prezzi e orari si concordano su WhatsApp"
  ],
  "when": "",
  "book": "Su WhatsApp al **+39 334 576 6433**, oppure info@vinicassara.it o tel. +39 0924 170 0621",
  "url": "https://www.vini-cassara.com/"
 },
 {
  "key": "disisa",
  "n": 3,
  "name": "Feudo Disisa",
  "place": "Grisì (Monreale) · baglio del Seicento",
  "experiences": [
   "«I Territoriali»: **€24** · 2 h (10:30 o 15:00, min. 2 persone)",
   "«I Tesori»: **€35** · 2 h 30 (min. 4)",
   "«Pranzo Monrealese»: **€45** · 3 h 30 (ore 11:00, min. 8)"
  ],
  "when": "Prezzi IVA inclusa",
  "book": "Su prenotazione, dal sito ufficiale",
  "url": "https://www.feudodisisa.com/en/winetourism/"
 },
 {
  "key": "pianetto",
  "n": 4,
  "name": "Baglio di Pianetto",
  "place": "Santa Cristina Gela · sopra Palermo",
  "experiences": [
   "«In Purezza», 4 vini a scelta: **€35** · «Viafrancia», 3 vini: **€40**",
   "«Da Palermo all’Etna», 5 vini a confronto: **€50**",
   "Piana degli Albanesi e cantina, con pranzo: **€90**"
  ],
  "when": "",
  "book": "Su prenotazione, dal sito ufficiale",
  "url": "https://www.bagliodipianetto.it/visite-e-degustazioni/"
 },
 {
  "key": "duca",
  "n": 5,
  "name": "Duca di Salaparuta",
  "place": "Casteldaccia · a est di Palermo",
  "experiences": [
   "«Duca’s Excellence»: **€60** · 1 h 30 (ore 11:00)",
   "Altre esperienze **da €25 a €180**"
  ],
  "when": "",
  "book": "Obbligatoria, online o visitaduca@duca.it",
  "url": "https://visit.duca.it/"
 },
 {
  "key": "rapitala",
  "n": 6,
  "name": "Tenuta Rapitalà",
  "place": "Camporeale · DOC Alcamo e Monreale",
  "experiences": [
   "«Passeggiata in tenuta», 4 vini: **€25** · 1 h 30 (lun–gio ore 10:00, min. 2)",
   "«Merenda siciliana»: **€40** · 2 h (venerdì, min. 4)",
   "«Dejeuner nel baglio» con pranzo: **€70** · 3 h (mar–sab, min. 8)"
  ],
  "when": "",
  "book": "Solo su prenotazione: rapitala@giv.it",
  "url": "https://www.rapitala.it/it/visite-in-cantina"
 },
 {
  "key": "camporeale",
  "n": 7,
  "name": "Alessandro di Camporeale",
  "place": "Camporeale · contrada Mandranova",
  "experiences": [
   "Wine tour, 5 vini con assaggi: **€20** · 1 h 30",
   "«I territoriali della DOC Monreale»: **€30** · 1 h 30",
   "Pranzo in cantina con i piatti di famiglia: prezzo sul sito"
  ],
  "when": "Bambini fino a 6 anni gratis; per i ragazzi chiedi la tariffa quando prenoti",
  "book": "Almeno 24 ore prima, online. Valida dopo la conferma",
  "url": "https://visit.alessandrodicamporeale.it/it/656dded6b6645c893ca84219?lang=it"
 },
 {
  "key": "firriato",
  "n": 8,
  "name": "Firriato · Baglio Sorìa",
  "place": "Contrada Sorìa (Trapani) · vicino a Paceco",
  "experiences": [
   "«Tramontana», 4 vini e olio extravergine bio: **€30** · 1 h",
   "«Grecale», 4 vini, olio e tagliere di prodotti tipici: **€45** · 1 h 40",
   "«Maestrale», il percorso più completo: **€75** · 2 h"
  ],
  "when": "Pagamento con carta per chi non alloggia nel resort",
  "book": "Obbligatoria, dal sito del Baglio Sorìa",
  "url": "https://bagliosoria.it/visite-e-degustazioni/"
 },
 {
  "key": "fazio",
  "n": 9,
  "name": "Casa Vinicola Fazio",
  "place": "Fulgatore-Torretta (Erice) · DOC Erice",
  "experiences": [
   "«Discover Fazio»: visita guidata e 4 vini, dallo spumante ai rossi: **€25**",
   "In estate «Aperivino» il venerdì alle 18:00: **€50** (min. 4)"
  ],
  "when": "Visite lun–ven alle 11:00 e 15:00, secondo disponibilità · shop lun–ven 9–13 e pomeriggio, sab 9–12",
  "book": "Modulo del sito, enoturismo@faziowines.it o tel. +39 0923 811700",
  "url": "https://www.casavinicolafazio.it/wine-tour/"
 },
 {
  "key": "florio",
  "n": 10,
  "name": "Cantine Florio",
  "place": "Marsala · via Vincenzo Florio 1",
  "experiences": [
   "Tour Marsala Gourmet: **€20** · 1 h 15",
   "Tour Marsala Classic, 3 Marsala: **€35** · 1 h 30",
   "Masterclass sul Marsala Vergine: **€40** · 1 h 45"
  ],
  "when": "Enoteca lun–ven 9–13 e 15:30–18, sab 9–13. Arriva 10 minuti prima del tour",
  "book": "Obbligatoria: online o visitaflorio@cantineflorio.it",
  "url": "https://cantineflorio.it/ospitalita/"
 },
 {
  "key": "donnafugata",
  "n": 11,
  "name": "Donnafugata",
  "place": "Marsala · via Sebastiano Lipari 18",
  "experiences": [
   "Esperienze **da €35 a €65**, dalla degustazione al brunch siciliano",
   "Tour di solito alle 11:00, 13:00 e nel pomeriggio"
  ],
  "when": "Tutto l’anno, lun–sab su prenotazione",
  "book": "Obbligatoria, online. Senza prenotazione solo se c'è posto",
  "url": "https://visit.donnafugata.it/it/cantine/marsala"
 },
 {
  "key": "pellegrino",
  "n": 12,
  "name": "Cantine Pellegrino",
  "place": "Marsala · via del Fante 39",
  "experiences": [
   "Cantine storiche, 1 bianco e 3 Marsala: **€25** · 1 h",
   "Tour completo con Passito di Pantelleria: **€35** · 1 h 45"
  ],
  "when": "Lun–sab, domenica chiusa",
  "book": "Online, dal sito ufficiale, o visite@carlopellegrino.it",
  "url": "https://visit.carlopellegrino.it/it/606d7795211e2a5cb3defbfe?lang=it"
 },
 {
  "key": "caruso",
  "n": 13,
  "name": "Caruso & Minini",
  "place": "Marsala · via Salemi 3",
  "experiences": [
   "Degustazioni di vini e Marsala, anche con prodotti tipici",
   "Da circa **€25–30**, visita di circa 1 h 30 (fonti non ufficiali: chiedi conferma)"
  ],
  "when": "Lun–sab",
  "book": "Su prenotazione: enoturismo@carusoeminini.it o tel. +39 0923 982356",
  "url": "https://carusoeminini.com/"
 },
 {
  "key": "debartoli",
  "n": 14,
  "name": "Marco De Bartoli",
  "place": "Marsala · contrada Fornara Samperi 292",
  "experiences": [
   "Degustazioni **da €25** (3 calici) **a €150** (riserve, min. 4)",
   "Visita guidata di circa 1 h 30"
  ],
  "when": "Solo lun–ven: chiuso nel weekend e nei festivi",
  "book": "Valida solo dopo la email di conferma",
  "url": "https://www.marcodebartoli.com/enoturismo/prenota-marsala/"
 },
 {
  "key": "gorghi",
  "n": 15,
  "name": "Tenuta Gorghi Tondi",
  "place": "Mazara del Vallo · contrada San Nicola",
  "experiences": [
   "«Domenica in cantina»: **€30**, posti limitati, da prenotare e pagare online",
   "«Terra e mare», 5 vini con il gambero rosso di Mazara: lun–ven ore 16:00 e 18:00, sab ore 10:00",
   "Picnic tra le vigne, solo in estate (maggio–settembre)"
  ],
  "when": "",
  "book": "Sul sito, enoturismo@gorghitondi.it o WhatsApp +39 351 093 0988",
  "url": "https://gorghitondi.it/"
 }
]
