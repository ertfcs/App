"""A small map of one itinerary day for the PDF: OpenStreetMap tiles, the stops numbered in order
and joined by a line, coloured by time of day.

Tiles come from tile.openstreetmap.org (free, attribution required, light use): they are kept in
memory so the same area is not downloaded twice. If the tiles cannot be had, the stops and the
line are drawn on a plain background, so the PDF never fails because of the map.
"""
import asyncio
import io
import logging
import math
import os
from collections import OrderedDict
from typing import Optional

import httpx
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

TILE_URL = os.environ.get("MAP_TILE_URL") or "https://tile.openstreetmap.org/{z}/{x}/{y}.png"  # override only for local previews
HEADERS = {"User-Agent": "AppartamentoMatteoGuide/1.0 (itinerary PDF map)"}
W, H = 560, 400            # map size in tile pixels (labels stay readable once printed ~10 cm wide)
SCALE = 2                  # markers and line drawn at twice the size, for a sharp print
PAD = 46                   # room around the outer stops
SLOT_COLORS = {"m": (184, 100, 14), "p": (166, 99, 74), "s": (90, 88, 166), None: (166, 99, 74)}
LINE = (60, 52, 46)
_cache: "OrderedDict[tuple, Image.Image]" = OrderedDict()
_CACHE_MAX = 400


def _font(size: int):
    try:
        import reportlab
        return ImageFont.truetype(os.path.join(os.path.dirname(reportlab.__file__), "fonts", "VeraBd.ttf"), size)
    except Exception:
        return ImageFont.load_default()


def _px(lat: float, lng: float, z: int) -> tuple:
    """World pixel position of a point at zoom z (Web Mercator, 256 px tiles)."""
    n = 256 * 2 ** z
    x = (lng + 180) / 360 * n
    s = math.sin(math.radians(max(-85, min(85, lat))))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def _zoom(points: list) -> int:
    for z in range(16, 5, -1):
        xs, ys = zip(*[_px(la, ln, z) for la, ln in points])
        if max(xs) - min(xs) <= W - 2 * PAD and max(ys) - min(ys) <= H - 2 * PAD:
            return z
    return 6


async def _tile(client: httpx.AsyncClient, z: int, x: int, y: int) -> Optional[Image.Image]:
    key = (z, x, y)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    try:
        r = await client.get(TILE_URL.format(z=z, x=x % (2 ** z), y=y))
        r.raise_for_status()
        im = Image.open(io.BytesIO(r.content)).convert("RGB")
    except Exception as e:
        logger.info("Map tile %s not loaded: %s", key, e)
        return None
    _cache[key] = im
    if len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return im


async def day_map(stops: list, home: Optional[tuple] = None, client: Optional[httpx.AsyncClient] = None) -> Optional[bytes]:
    """stops: [(lat, lng, number, slot)] in visiting order. home is shown only when it is near the stops.
    Returns PNG bytes, or None when there is nothing to draw."""
    stops = [s for s in stops if isinstance(s[0], (int, float)) and isinstance(s[1], (int, float))]
    if not stops:
        return None
    pts = [(s[0], s[1]) for s in stops]
    show_home = bool(home) and min(math.dist(home, p) for p in pts) < 0.12  # about 10 km
    if show_home:
        pts.append(home)
    z = _zoom(pts)
    xs, ys = zip(*[_px(la, ln, z) for la, ln in pts])
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    # between two zoom levels: enlarge a smaller area so the stops fill the map (labels grow a little)
    bw, bh = max(max(xs) - min(xs), 1), max(max(ys) - min(ys), 1)
    f = max(1.0, min((W - 2 * PAD) / bw, (H - 2 * PAD) / bh, 1.8))
    cw, ch = W / f, H / f
    left, top = cx - cw / 2, cy - ch / 2

    base = Image.new("RGB", (int(math.ceil(cw)), int(math.ceil(ch))), (236, 232, 224))
    tiles_ok = 0
    own = client is None
    client = client or httpx.AsyncClient(timeout=8, headers=HEADERS)
    try:
        wanted = [(tx, ty) for tx in range(int(left // 256), int((left + cw) // 256) + 1)
                  for ty in range(int(top // 256), int((top + ch) // 256) + 1)]
        got = await asyncio.gather(*[_tile(client, z, tx, ty) for tx, ty in wanted])
        for (tx, ty), im in zip(wanted, got):
            if im is not None:
                base.paste(im, (int(tx * 256 - left), int(ty * 256 - top)))
                tiles_ok += 1
    finally:
        if own:
            await client.aclose()

    img = base.resize((W * SCALE, H * SCALE), Image.LANCZOS).convert("RGBA")
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    k = SCALE * W / cw
    at = lambda la, ln: ((_px(la, ln, z)[0] - left) * k, (_px(la, ln, z)[1] - top) * k)  # noqa: E731

    route = ([at(*home)] if show_home else []) + [at(s[0], s[1]) for s in stops]
    if len(route) > 1:
        d.line(route, fill=(*LINE, 255), width=12, joint="curve")
        d.line(route, fill=(255, 255, 255, 235), width=5, joint="curve")
    if show_home:
        hx, hy = at(*home)
        d.rounded_rectangle([hx - 30, hy - 30, hx + 30, hy + 30], radius=10, fill=(44, 42, 40, 255), outline=(255, 255, 255, 255), width=5)
        d.polygon([(hx - 17, hy + 1), (hx, hy - 16), (hx + 17, hy + 1)], fill=(255, 255, 255, 255))
        d.rectangle([hx - 11, hy + 1, hx + 11, hy + 15], fill=(255, 255, 255, 255))
    font = _font(34)
    # later stops first, so the first ones stay on top where markers overlap
    for la, ln, num, slot in reversed(stops):
        x, y = at(la, ln)
        r = 33
        d.ellipse([x - r + 2, y - r + 5, x + r + 2, y + r + 5], fill=(0, 0, 0, 70))
        d.ellipse([x - r, y - r, x + r, y + r], fill=(*SLOT_COLORS.get(slot, SLOT_COLORS[None]), 255), outline=(255, 255, 255, 255), width=6)
        d.text((x, y), str(num), font=font, fill=(255, 255, 255, 255), anchor="mm")
    if tiles_ok:
        fa = _font(20)
        txt = "© OpenStreetMap"
        tw = d.textlength(txt, font=fa)
        d.rectangle([img.width - tw - 20, img.height - 34, img.width, img.height], fill=(255, 255, 255, 215))
        d.text((img.width - tw - 10, img.height - 17), txt, font=fa, fill=(60, 60, 60, 255), anchor="lm")
    out = Image.alpha_composite(img, over).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=84, optimize=True)
    return buf.getvalue()
