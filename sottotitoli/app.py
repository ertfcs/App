"""Avvio: python app.py  ->  http://localhost:8765"""
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel

import core

HERE = Path(__file__).parent
WORK = HERE / "lavori"
PORT = 8765

app = FastAPI()
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
jobs: dict[str, dict] = {}
pool = ThreadPoolExecutor(max_workers=1)  # un video alla volta: la trascrizione usa tutta la CPU
burn_lock = threading.Lock()


class NewJob(BaseModel):
    url: str


def run(job_id: str, url: str):
    job = jobs[job_id]

    def update(phase, progress):
        job.update(phase=phase, progress=progress)

    try:
        result = core.process(url, WORK / job_id, update)
        job.update(result, status="done", progress=1)
    except Exception as e:
        message = re.sub(r"\x1b\[[0-9;]*m|^ERROR: ", "", str(e))
        job.update(status="error", error=message)


@app.post("/api/jobs")
def create(body: NewJob):
    url = body.url.strip()
    if not re.match(r"https?://\S+$", url):
        raise HTTPException(400, "Incolla un link che inizi con http:// o https://")
    job_id = uuid.uuid4().hex
    jobs[job_id] = {"id": job_id, "status": "working", "phase": "In coda", "progress": 0}
    pool.submit(run, job_id, url)
    return jobs[job_id]


@app.get("/api/jobs/{job_id}")
def status(job_id: str):
    if job_id not in jobs:
        raise HTTPException(404, "Lavoro non trovato")
    return jobs[job_id]


@app.get("/api/jobs/{job_id}/{what}")
def result(job_id: str, what: str):
    job = status(job_id)
    if job["status"] != "done":
        raise HTTPException(409, "Il video non è ancora pronto")
    folder = WORK / job_id
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", job["title"])[:100]
    if what == "video":
        return FileResponse(folder / job["video"])
    if what == "vtt":
        return FileResponse(folder / "italiano.vtt", media_type="text/vtt")
    if what == "srt":
        return FileResponse(folder / "italiano.srt", filename=f"{name}.it.srt")
    if what == "burned":
        try:
            with burn_lock:
                path = core.burn(folder, job["video"])
        except RuntimeError as e:
            raise HTTPException(500, f"Creazione del video non riuscita: {e}")
        return FileResponse(path, filename=f"{name}.it.mp4")
    raise HTTPException(404)


@app.get("/")
def home():
    return FileResponse(HERE / "static" / "index.html")


if __name__ == "__main__":
    import uvicorn
    print(f"Apri http://localhost:{PORT}")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
