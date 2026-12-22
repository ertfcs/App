"""Usato dal notebook per telefono.

python cli.py <link o file> <cartella>   crea i sottotitoli e anteprima.mp4, da vedere nella pagina
python cli.py --salva <cartella>         crea sottotitolato.mp4 a qualità piena
"""
import re
import shutil
import sys
from pathlib import Path

import core


def main(source: str, folder: Path) -> int:
    last = None

    def update(phase, progress):
        nonlocal last
        step = (phase, int(progress * 10))
        if step != last:
            last = step
            print(f"{phase}… {step[1] * 10}%", flush=True)

    try:
        if not re.match(r"https?://", source):
            original = Path(source)
            folder.mkdir(parents=True, exist_ok=True)
            source = folder / ("video" + original.suffix.lower())
            shutil.copy(original, source)
        result = core.process(source, folder, update)
        print("Scrivo i sottotitoli sul video…", flush=True)
        core.burn(folder, result["video"], light=True)
    except Exception as e:
        print("ERRORE:", re.sub(r"\x1b\[[0-9;]*m|^ERROR: ", "", str(e)), flush=True)
        return 1
    print("Fatto!", flush=True)
    return 0


def save(folder: Path) -> int:
    video = next(p for p in folder.glob("video.*") if p.suffix != ".srt")
    try:
        core.burn(folder, video.name)
    except Exception as e:
        print("ERRORE:", e, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1] == "--salva":
        sys.exit(save(Path(sys.argv[2])))
    sys.exit(main(sys.argv[1], Path(sys.argv[2])))
