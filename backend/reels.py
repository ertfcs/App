"""Reel: the marketing area's library of short videos for Instagram and TikTok.

Each reel has a title, the caption and hashtags ready to copy, the channels, a planned date and a status
(da fare → pronto → in Buffer → pubblicato). The video itself is kept in MongoDB (GridFS), so it survives
every new deploy on Render. Videos should be compressed before upload (about 5–8 MB).

To keep the database (shared with photos and bookings) from filling up:
- one upload is at most 30 MB, and all reel videos together at most 150 MB (TOTAL_CAP);
- when a reel is marked «pubblicato» its video is deleted (it is already on Instagram/TikTok); the title,
  caption, hashtags and date stay as history.

Open to the admin and to the marketing account (dependency passed in by server.py).
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Callable, List, Optional

from bson import ObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from motor.motor_asyncio import AsyncIOMotorGridFSBucket
from pydantic import BaseModel, Field

MAX_BYTES = 30 * 1024 * 1024
TOTAL_CAP = 150 * 1024 * 1024
STATUSES = ["da_fare", "pronto", "in_buffer", "pubblicato"]
CHANNELS = ["instagram", "tiktok"]


class ReelUpdate(BaseModel):
    title: Optional[str] = Field(None, max_length=120)
    caption: Optional[str] = Field(None, max_length=2200)
    hashtags: Optional[str] = Field(None, max_length=500)
    channels: Optional[List[str]] = None
    status: Optional[str] = None
    planned_date: Optional[str] = Field(None, max_length=10)  # YYYY-MM-DD or ""
    notes: Optional[str] = Field(None, max_length=1000)


def _clean_channels(ch: Optional[List[str]]) -> List[str]:
    return [c for c in (ch or []) if c in CHANNELS]


def _check(status: Optional[str], planned: Optional[str]):
    if status is not None and status not in STATUSES:
        raise HTTPException(status_code=400, detail="Stato non valido")
    if planned and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", planned):
        raise HTTPException(status_code=400, detail="Data non valida (AAAA-MM-GG)")


def build_router(db, get_user: Callable) -> APIRouter:
    r = APIRouter()
    _bucket = {}

    def bucket() -> AsyncIOMotorGridFSBucket:
        # created on first use, so importing the app never needs a live database
        if "b" not in _bucket:
            _bucket["b"] = AsyncIOMotorGridFSBucket(db, bucket_name="reel_videos")
        return _bucket["b"]

    def _out(doc: dict) -> dict:
        out = {k: v for k, v in doc.items() if k not in ("_id", "file_id")}
        out["has_video"] = bool(doc.get("file_id"))
        return out

    async def _videos_bytes() -> int:
        total = 0
        async for f in db["reel_videos.files"].find({}, {"length": 1}):
            total += int(f.get("length", 0))
        return total

    async def _drop_video(doc: dict):
        if doc.get("file_id"):
            try:
                await bucket().delete(ObjectId(doc["file_id"]))
            except Exception:
                pass

    @r.get("/admin/reels")
    async def list_reels(_: str = Depends(get_user)):
        items = await db.reels.find({}, {"_id": 0}).sort([("planned_date", 1), ("created_at", -1)]).to_list(500)
        return [_out(i) for i in items]

    @r.get("/admin/reels/storage")
    async def storage(_: str = Depends(get_user)):
        try:
            st = await db.command("dbStats")
            used = int(st.get("storageSize", 0)) + int(st.get("indexSize", 0))
        except Exception:
            used = None
        return {"db_bytes": used, "videos_bytes": await _videos_bytes(), "max_upload_bytes": MAX_BYTES,
                "cap_bytes": TOTAL_CAP}

    @r.post("/admin/reels")
    async def create_reel(
        file: UploadFile = File(...),
        title: str = Form(..., max_length=120),
        caption: str = Form("", max_length=2200),
        hashtags: str = Form("", max_length=500),
        channels: str = Form("instagram,tiktok"),
        status: str = Form("pronto"),
        planned_date: str = Form(""),
        _: str = Depends(get_user),
    ):
        _check(status, planned_date)
        if (file.content_type or "") not in ("video/mp4", "video/quicktime"):
            raise HTTPException(status_code=400, detail="Carica un video MP4 o MOV")
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(status_code=413, detail="Video troppo grande: comprimilo sotto i 30 MB")
        if await _videos_bytes() + len(data) > TOTAL_CAP:
            raise HTTPException(status_code=413, detail=(
                "Spazio per i reel pieno (150 MB): segna come «Pubblicato» o elimina i reel già usati, "
                "poi riprova."))
        if status == "pubblicato":
            raise HTTPException(status_code=400, detail="Un reel nuovo non può essere già «Pubblicato»")
        file_id = await bucket().upload_from_stream(
            file.filename or "reel.mp4", data, metadata={"content_type": file.content_type})
        rid = str(uuid.uuid4())
        doc = {
            "id": rid,
            "title": title.strip(),
            "caption": caption.strip(),
            "hashtags": hashtags.strip(),
            "channels": _clean_channels(channels.split(",")),
            "status": status,
            "planned_date": planned_date,
            "notes": "",
            "file_id": str(file_id),
            "size": len(data),
            "content_type": file.content_type,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.reels.insert_one(dict(doc))
        return _out(doc)

    @r.put("/admin/reels/{rid}")
    async def update_reel(rid: str, body: ReelUpdate, _: str = Depends(get_user)):
        _check(body.status, body.planned_date)
        upd = body.model_dump(exclude_none=True)
        if "channels" in upd:
            upd["channels"] = _clean_channels(upd["channels"])
        if not upd:
            raise HTTPException(status_code=400, detail="Niente da salvare")
        doc = await db.reels.find_one({"id": rid}, {"_id": 0})
        if not doc:
            raise HTTPException(status_code=404, detail="Reel non trovato")
        if upd.get("status") == "pubblicato" and doc.get("file_id"):
            # already on Instagram/TikTok: free the space, keep the text as history
            await _drop_video(doc)
            upd.update({"file_id": None, "size": 0,
                        "video_removed_at": datetime.now(timezone.utc).isoformat()})
        res = await db.reels.find_one_and_update({"id": rid}, {"$set": upd}, projection={"_id": 0},
                                                 return_document=True)
        return _out(res)

    @r.delete("/admin/reels/{rid}")
    async def delete_reel(rid: str, _: str = Depends(get_user)):
        doc = await db.reels.find_one({"id": rid})
        if not doc:
            raise HTTPException(status_code=404, detail="Reel non trovato")
        await _drop_video(doc)
        await db.reels.delete_one({"id": rid})
        return {"ok": True}

    @r.get("/admin/reels/{rid}/video")
    async def video(rid: str, request: Request, _: str = Depends(get_user)):
        """Streams the video with Range support (Safari and iOS need it to play a <video>).
        The token may come as ?token= so the player and the download link work."""
        doc = await db.reels.find_one({"id": rid})
        if not doc:
            raise HTTPException(status_code=404, detail="Reel non trovato")
        if not doc.get("file_id"):
            raise HTTPException(status_code=404, detail="Video eliminato dopo la pubblicazione")
        grid_out = await bucket().open_download_stream(ObjectId(doc["file_id"]))
        size = grid_out.length
        ctype = doc.get("content_type") or "video/mp4"
        start, end = 0, size - 1
        rng = request.headers.get("range") or request.headers.get("Range")
        status_code = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    raise HTTPException(status_code=416, detail="Intervallo non valido")
                status_code = 206
        length = end - start + 1
        grid_out.seek(start)

        async def body():
            left = length
            while left > 0:
                chunk = await grid_out.read(min(256 * 1024, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", doc.get("title") or "reel")[:60] or "reel"
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": f'inline; filename="{safe}.mp4"',
        }
        if status_code == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return StreamingResponse(body(), status_code=status_code, media_type=ctype, headers=headers)

    return r
