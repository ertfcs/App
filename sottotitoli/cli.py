"""python cli.py <link o file> <cartella>: crea video sottotitolato e .srt nella cartella."""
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
        core.burn(folder, result["video"])
    except Exception as e:
        print("ERRORE:", re.sub(r"\x1b\[[0-9;]*m|^ERROR: ", "", str(e)), flush=True)
        return 1
    print("Fatto!", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], Path(sys.argv[2])))
