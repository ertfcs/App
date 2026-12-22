# Sottotitoli in italiano

Incolli il link di un video e ottieni i sottotitoli in italiano: sul video, come file `.srt`
o impressi in un nuovo MP4. Gira tutto sul tuo computer, senza chiavi o abbonamenti.

## Dal telefono, senza installare nulla

Apri [il notebook su Google Colab](https://colab.research.google.com/github/ertfcs/App/blob/ccr-eaff56d6-l44ot8/sottotitoli/telefono.ipynb),
accedi con un account Google e premi ▶. In questo caso il video viene elaborato sui computer di Google.

## Installazione sul computer

Servono Python 3.10 o successivo, [ffmpeg](https://ffmpeg.org/download.html) e, per YouTube,
[Node.js 22+](https://nodejs.org) o [Deno](https://deno.com).

macOS / Linux:

    cd sottotitoli
    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python app.py

Windows:

    cd sottotitoli
    py -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\python app.py

Poi apri <http://localhost:8765>. Al primo video si scaricano i modelli (circa 2 GB, una volta sola).

## Come funziona

1. `yt-dlp` scarica il video (massimo 720p quando il sito offre la scelta).
2. Se il video ha sottotitoli scritti da persone si usano quelli, altrimenti Whisper trascrive l'audio.
3. NLLB traduce frase per frase, sul tuo computer.

I risultati restano nella cartella `lavori/`: cancellala quando vuoi liberare spazio.

## Opzioni (variabili d'ambiente)

| Variabile | Predefinito | A cosa serve |
|---|---|---|
| `WHISPER_MODEL` | `small` | `medium` o `large-v3` sono più precisi ma più lenti |
| `TRANSLATE_MODEL` | `OpenNMT/nllb-200-distilled-1.3B-ct2-int8` | `JustFrederik/nllb-200-distilled-600M-ct2-int8` è più leggero |
| `COOKIES_BROWSER` | nessuno | es. `firefox`: usa il tuo accesso se il sito chiede di autenticarti |

Se un sito smette di funzionare, di solito basta aggiornare: `pip install -U "yt-dlp[default]"`.

## Limiti

- I video protetti da DRM (Netflix, Prime Video, Disney+…) non si possono scaricare.
- Usa l'app solo con video che hai il diritto di scaricare, nel rispetto delle regole del sito.
- Il modello di traduzione NLLB ha licenza CC BY-NC: solo uso non commerciale.
