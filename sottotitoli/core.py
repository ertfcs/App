"""Da un link a un video con sottotitoli italiani: download, trascrizione, traduzione."""
import os
import re
import subprocess
import textwrap
import threading
from dataclasses import dataclass
from pathlib import Path

import yt_dlp

MODEL = os.environ.get("WHISPER_MODEL", "small")
TRANSLATE_MODEL = os.environ.get("TRANSLATE_MODEL", "OpenNMT/nllb-200-distilled-1.3B-ct2-int8")
COOKIES_BROWSER = os.environ.get("COOKIES_BROWSER")  # es. "chrome" o "firefox"
LINE_CHARS = 42
MIN_SECONDS = 1.0


@dataclass
class Cue:
    start: float
    end: float
    text: str


# ---------- formati ----------

def timestamp(seconds: float, sep: str = ",") -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}{sep}{ms % 1000:03}"


def to_srt(cues: list[Cue]) -> str:
    return "\n".join(
        f"{i}\n{timestamp(c.start)} --> {timestamp(c.end)}\n{c.text}\n" for i, c in enumerate(cues, 1)
    )


def to_vtt(cues: list[Cue]) -> str:
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return "WEBVTT\n\n" + "\n".join(
        f"{timestamp(c.start, '.')} --> {timestamp(c.end, '.')}\n{esc(c.text)}\n" for c in cues
    )


TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_srt(text: str) -> list[Cue]:
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").lstrip("\ufeff")):
        m = TIME_RE.search(block)
        if not m:
            continue
        h1, m1, s1, f1, h2, m2, s2, f2 = map(int, m.groups())
        body = re.sub(r"<[^>]+>|\{\\[^}]*\}", "", block[m.end():])
        body = " ".join(body.split())
        if body:
            cues.append(Cue(h1 * 3600 + m1 * 60 + s1 + f1 / 1000, h2 * 3600 + m2 * 60 + s2 + f2 / 1000, body))
    return cues


def _split(text: str) -> list[str]:
    """Divide in blocchi di due righe, di lunghezza simile: niente parole isolate in coda."""
    lines = textwrap.wrap(text, LINE_CHARS)
    if len(lines) <= 2:
        return ["\n".join(lines)]
    for width in range(len(text) // ((len(lines) + 1) // 2), 2 * LINE_CHARS + 1):
        parts = [textwrap.wrap(p, LINE_CHARS) for p in textwrap.wrap(text, width)]
        if len(parts) <= (len(lines) + 1) // 2 and all(len(p) <= 2 for p in parts):
            return ["\n".join(p) for p in parts]
    return ["\n".join(lines[i:i + 2]) for i in range(0, len(lines), 2)]


def layout(cues: list[Cue]) -> list[Cue]:
    """Unisce i sottotitoli troppo brevi e divide i lunghi, in proporzione al testo."""
    merged = []
    for c in cues:
        last = merged[-1] if merged else None
        if (last and min(last.end - last.start, c.end - c.start) < MIN_SECONDS
                and c.start - last.end < 0.3
                and len(textwrap.wrap(f"{last.text} {c.text}", LINE_CHARS)) <= 2):
            merged[-1] = Cue(last.start, c.end, f"{last.text} {c.text}")
        else:
            merged.append(c)
    out = []
    for c in merged:
        parts = _split(c.text)
        total = sum(map(len, parts))
        start = c.start
        for p in parts:
            end = start + (c.end - c.start) * len(p) / total
            out.append(Cue(start, end, p))
            start = end
    return out


# ---------- download ----------

def _ydl(folder: Path, **extra) -> yt_dlp.YoutubeDL:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "playlist_items": "1",
        "outtmpl": str(folder / "video.%(ext)s"),
        "format": "bv*[height<=720][vcodec^=avc1]+ba[ext=m4a]/b[height<=720][ext=mp4]"
                  "/bv*[height<=720]+ba/b[height<=720]/b/bv*+ba",
        "merge_output_format": "mp4",
        "js_runtimes": {"deno": {}, "node": {}},
        **extra,
    }
    if COOKIES_BROWSER:
        opts["cookiesfrombrowser"] = (COOKIES_BROWSER,)
    return yt_dlp.YoutubeDL(opts)


def pick_subtitle(info: dict) -> str | None:
    """Solo sottotitoli scritti da persone: italiano, poi lingua originale, inglese, qualsiasi."""
    langs = [k for k in (info.get("subtitles") or {}) if k != "live_chat"]
    for want in ("it", info.get("language"), "en"):
        for lang in langs:
            if want and lang.split("-")[0].lower() == want.split("-")[0].lower():
                return lang
    return langs[0] if langs else None


def download(url: str, folder: Path, progress) -> tuple[Path, dict]:
    def hook(d):
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if d["status"] == "downloading" and total:
            progress(min(1.0, d.get("downloaded_bytes", 0) / total))

    with _ydl(folder, progress_hooks=[hook]) as ydl:
        info = ydl.extract_info(url, download=True)
    if "entries" in info:
        info = next((e for e in info["entries"] if e), None)
    if not info or not info.get("requested_downloads"):
        raise RuntimeError("A questo link non ho trovato nessun video.")
    return Path(info["requested_downloads"][0]["filepath"]), info


def existing_subtitles(url: str, folder: Path, lang: str) -> list[Cue]:
    with _ydl(
        folder, skip_download=True, writesubtitles=True, subtitleslangs=[re.escape(lang)],
        subtitlesformat="vtt/srt/best",
        postprocessors=[{"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"}],
    ) as ydl:
        ydl.extract_info(url, download=True)
    found = next(folder.glob("video.*.srt"), None)
    return parse_srt(found.read_text("utf-8", "replace")) if found else []


# ---------- trascrizione ----------

_model = None
_model_lock = threading.Lock()


def load_audio(video: Path):
    """Audio mono a 16 kHz via ffmpeg (il lettore interno di faster-whisper non regge PyAV recente)."""
    import numpy as np
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(video),
         "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
        capture_output=True,
    )
    if r.returncode or not r.stdout:
        raise RuntimeError("Il video non contiene una traccia audio leggibile.")
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768


def transcribe(video: Path, progress) -> tuple[list[Cue], str]:
    global _model
    audio = load_audio(video)
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel
            _model = WhisperModel(MODEL, device="auto", compute_type="int8")
    segments, info = _model.transcribe(audio, vad_filter=True)
    cues = []
    for s in segments:
        if s.text.strip():
            cues.append(Cue(s.start, s.end, s.text.strip()))
        if info.duration:
            progress(min(1.0, s.end / info.duration))
    return cues, info.language


# ---------- traduzione ----------

# codice lingua di Whisper/yt-dlp -> codice NLLB
NLLB = {
    "af": "afr_Latn", "am": "amh_Ethi", "ar": "arb_Arab", "az": "azj_Latn", "be": "bel_Cyrl",
    "bg": "bul_Cyrl", "bn": "ben_Beng", "bs": "bos_Latn", "ca": "cat_Latn", "cs": "ces_Latn",
    "cy": "cym_Latn", "da": "dan_Latn", "de": "deu_Latn", "el": "ell_Grek", "en": "eng_Latn",
    "es": "spa_Latn", "et": "est_Latn", "eu": "eus_Latn", "fa": "pes_Arab", "fi": "fin_Latn",
    "fr": "fra_Latn", "gl": "glg_Latn", "gu": "guj_Gujr", "he": "heb_Hebr", "hi": "hin_Deva",
    "hr": "hrv_Latn", "hu": "hun_Latn", "hy": "hye_Armn", "id": "ind_Latn", "is": "isl_Latn",
    "ja": "jpn_Jpan", "ka": "kat_Geor", "kk": "kaz_Cyrl", "km": "khm_Khmr", "kn": "kan_Knda",
    "ko": "kor_Hang", "lo": "lao_Laoo", "lt": "lit_Latn", "lv": "lvs_Latn", "mk": "mkd_Cyrl",
    "ml": "mal_Mlym", "mn": "khk_Cyrl", "mr": "mar_Deva", "ms": "zsm_Latn", "mt": "mlt_Latn",
    "my": "mya_Mymr", "ne": "npi_Deva", "nl": "nld_Latn", "no": "nob_Latn", "nb": "nob_Latn",
    "nn": "nno_Latn", "pa": "pan_Guru", "pl": "pol_Latn", "ps": "pbt_Arab", "pt": "por_Latn",
    "ro": "ron_Latn", "ru": "rus_Cyrl", "si": "sin_Sinh", "sk": "slk_Latn", "sl": "slv_Latn",
    "so": "som_Latn", "sq": "als_Latn", "sr": "srp_Cyrl", "sv": "swe_Latn", "sw": "swh_Latn",
    "ta": "tam_Taml", "te": "tel_Telu", "th": "tha_Thai", "tl": "tgl_Latn", "tr": "tur_Latn",
    "uk": "ukr_Cyrl", "ur": "urd_Arab", "uz": "uzn_Latn", "vi": "vie_Latn", "yue": "yue_Hant",
    "zh": "zho_Hans",
}
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|(?<=[。！？])")
MAX_SENTENCE = 300
MAX_GAP = 1.5

_translator = None
_translator_lock = threading.Lock()


def _nllb(texts: list[str], lang: str) -> list[str]:
    global _translator
    source = NLLB.get(lang.split("-")[0].lower())
    if not source:
        raise RuntimeError(f"Non so ancora tradurre da questa lingua: {lang}")
    with _translator_lock:
        if _translator is None:
            import ctranslate2
            from huggingface_hub import snapshot_download
            from tokenizers import Tokenizer
            path = snapshot_download(TRANSLATE_MODEL, allow_patterns=["*.json", "*.txt", "model.bin"])
            _translator = (ctranslate2.Translator(path, device="auto", compute_type="int8"),
                           Tokenizer.from_file(str(Path(path) / "tokenizer.json")))
    model, tok = _translator
    batch = [[source, *tok.encode(t, add_special_tokens=False).tokens, "</s>"] for t in texts]
    results = model.translate_batch(
        batch, target_prefix=[["ita_Latn"]] * len(batch), beam_size=4,
        no_repeat_ngram_size=4, max_batch_size=1024, batch_type="tokens",
    )
    return [tok.decode([tok.token_to_id(t) for t in r.hypotheses[0][1:]]).strip() for r in results]


def sentences(cues: list[Cue]) -> list[Cue]:
    """Ricompone frasi intere: tradotte a pezzi verrebbero male."""
    out, open_ = [], False
    for c in cues:
        start = c.start
        for piece in filter(None, SENTENCE_END.split(c.text)):
            end = start + (c.end - c.start) * len(piece) / max(1, len(c.text))
            last = out[-1] if out else None
            if open_ and start - last.end < MAX_GAP and len(last.text) + len(piece) < MAX_SENTENCE:
                last.text += " " + piece
                last.end = end
            else:
                out.append(Cue(start, end, piece))
            open_ = piece[-1] not in ".!?…。！？"
            start = end
        out[-1].end = c.end
    return out


ACCENTS = re.compile(r"\b(\w*che|\w{2,}ta|cosi|si|piu|puo|gia|sara|e)'(?=[\s,.;:!?]|$)", re.I)


def fix_accents(text: str) -> str:
    """Il modello a volte scrive finche', si', citta' al posto delle lettere accentate."""
    def fix(m):
        w = m[1]
        accent = "é" if w.lower().endswith("che") else dict(a="à", e="è", i="ì", o="ò", u="ù")[w[-1].lower()]
        return w[:-1] + (accent.upper() if w[-1].isupper() else accent)
    return ACCENTS.sub(fix, text)


def translate(cues: list[Cue], lang: str, progress, engine=_nllb) -> list[Cue]:
    cues, out = sentences(cues), []
    for i in range(0, len(cues), 16):
        part = cues[i:i + 16]
        out += [Cue(c.start, c.end, fix_accents(t) or c.text) for c, t in zip(part, engine([c.text for c in part], lang))]
        progress(len(out) / len(cues))
    return out


# ---------- tutto insieme ----------

def process(source_video: str | Path, folder: Path, update) -> dict:
    """source_video: un link (str) o un file già dentro folder (Path).

    update(fase, avanzamento 0-1) viene chiamata man mano.
    """
    folder.mkdir(parents=True, exist_ok=True)
    if isinstance(source_video, Path):
        video, info = source_video, {"title": source_video.stem}
    else:
        update("Scarico il video", 0)
        video, info = download(source_video, folder, lambda p: update("Scarico il video", p))

    cues, lang, source = [], None, "trascrizione"
    sub_lang = pick_subtitle(info)
    if sub_lang:
        update("Leggo i sottotitoli esistenti", 0)
        try:
            cues, lang, source = existing_subtitles(source_video, folder, sub_lang), sub_lang, "sottotitoli del video"
        except Exception as e:  # non bloccante: si passa alla trascrizione
            print(f"Sottotitoli {sub_lang} non scaricati: {e}")
    if not cues:
        source = "trascrizione"
        update("Ascolto e trascrivo", 0)
        cues, lang = transcribe(video, lambda p: update("Ascolto e trascrivo", p))
    if not cues:
        raise RuntimeError("In questo video non ho riconosciuto nessun parlato.")
    (folder / "originale.srt").write_text(to_srt(cues), "utf-8")

    if lang.split("-")[0].lower() != "it":
        update("Traduco in italiano", 0)
        cues = translate(cues, lang, lambda p: update("Traduco in italiano", p))
    cues = layout(cues)
    (folder / "italiano.srt").write_text(to_srt(cues), "utf-8")
    (folder / "italiano.vtt").write_text(to_vtt(cues), "utf-8")
    return {"title": info.get("title") or "Video", "language": lang, "source": source, "video": video.name}


PAGE_BYTES = 45_000_000
# lato corto al massimo 480 pixel, dimensioni pari
PAGE_SCALE = ("scale=w='if(gt(iw,ih),-2,trunc(min(480,iw)/2)*2)'"
              ":h='if(gt(iw,ih),trunc(min(480,ih)/2)*2,-2)'")


def _duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return max(1.0, float(r.stdout))
    except ValueError:
        return 600.0


def burn(folder: Path, video: str, light: bool = False) -> Path:
    """Imprime i sottotitoli. light: versione piccola, da mostrare dentro una pagina."""
    out = folder / ("anteprima.mp4" if light else "sottotitolato.mp4")
    if not out.exists():
        tmp = out.with_suffix(".tmp.mp4")
        filters, quality, audio = "subtitles=italiano.srt", ["-crf", "22"], []
        if light:
            kbps = int(PAGE_BYTES * 8 / 1000 / _duration(folder / video)) - 64
            kbps = max(200, min(1200, kbps))
            filters = f"{PAGE_SCALE},{filters}"
            quality = ["-crf", "25", "-maxrate", f"{kbps}k", "-bufsize", f"{2 * kbps}k"]
            audio = ["-b:a", "64k"]
        r = subprocess.run(
            ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", video, "-vf", filters,
             "-c:v", "libx264", "-preset", "veryfast", *quality, "-pix_fmt", "yuv420p",
             "-c:a", "aac", *audio, "-movflags", "+faststart", tmp.name],
            cwd=folder, capture_output=True, text=True,
        )
        if r.returncode:
            raise RuntimeError(r.stderr[-500:])
        tmp.replace(out)
    return out
