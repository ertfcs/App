"""Hosting helpers for running the whole app from one server (e.g. on Render).

- Password gate: when SITE_PASSWORD is set, every page and API call needs a cookie
  that is given after typing the password on /__accesso. Used to keep the site
  private while testing; remove SITE_PASSWORD to open it to the public.
- Frontend: when the exported Expo web app exists (FRONTEND_DIST, default
  ../frontend/dist), it is served on the same origin as the API.
"""
import hashlib
import hmac
import html
import os
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

import seo

COOKIE = "am_site"
IMMUTABLE = "public, max-age=31536000, immutable"
LOGIN_PATH = "/__accesso"

LOGIN_PAGE = """<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Appartamento Matteo · Accesso</title>
<style>
  :root { --bg:#FAF8F5; --fg:#2C2A28; --muted:#6B6661; --card:#fff; --line:#E7E0D4; --accent:#B4613F; }
  @media (prefers-color-scheme: dark) { :root { --bg:#1E1C1A; --fg:#F3EEE7; --muted:#B5ADA3; --card:#2A2725; --line:#3A3632; --accent:#D98A63; } }
  * { box-sizing: border-box; }
  body { margin:0; min-height:100vh; display:grid; place-items:center; background:var(--bg); color:var(--fg);
         font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; padding:16px; }
  form { width:100%; max-width:360px; background:var(--card); border:1px solid var(--line); border-radius:16px; padding:28px 24px;
         display:grid; gap:14px; }
  h1 { margin:0; font:600 22px/1.2 Georgia,serif; }
  p { margin:0; color:var(--muted); font-size:14px; }
  label { font-size:13px; font-weight:600; letter-spacing:.02em; }
  input { width:100%; padding:12px 14px; border:1px solid var(--line); border-radius:10px; font:inherit; background:var(--bg); color:var(--fg); }
  input:focus-visible, button:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
  button { padding:12px; border:0; border-radius:10px; background:var(--accent); color:#fff; font:600 16px system-ui,sans-serif; cursor:pointer; }
  .err { color:#C0392B; font-size:14px; }
</style></head><body>
<form method="post" action="__ACTION__">
  <h1>Appartamento Matteo</h1>
  <p>Versione privata di prova. Inserisci la password per entrare.</p>
  __ERROR__
  <label for="pw">Password</label>
  <input id="pw" name="password" type="password" autocomplete="current-password" autofocus required>
  <input type="hidden" name="next" value="__NEXT__">
  <button type="submit">Entra</button>
</form></body></html>"""


def _token(password: str) -> str:
    secret = (os.environ.get("JWT_SECRET") or "site").encode()
    return hmac.new(secret, password.encode(), hashlib.sha256).hexdigest()


def _login_page(next_url: str, error: bool, status: int = 401) -> HTMLResponse:
    page = (LOGIN_PAGE.replace("__ACTION__", LOGIN_PATH)
            .replace("__NEXT__", html.escape(next_url or "/", quote=True))
            .replace("__ERROR__", '<div class="err">Password errata, riprova.</div>' if error else ""))
    return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-store"})


def setup(app: FastAPI, db=None) -> None:
    password = (os.environ.get("SITE_PASSWORD") or "").strip()

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"ok": True}

    if password:
        expected = _token(password)

        @app.middleware("http")
        async def site_gate(request: Request, call_next):
            path = request.url.path
            if path in (LOGIN_PATH, "/healthz"):
                return await call_next(request)
            if hmac.compare_digest(request.cookies.get(COOKIE, ""), expected):
                return await call_next(request)
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Accesso privato: inserisci la password del sito."}, status_code=401)
            nxt = path + (("?" + request.url.query) if request.url.query else "")
            return _login_page(nxt, error=False)

        @app.get(LOGIN_PATH, include_in_schema=False)
        async def login_form(next: str = "/"):
            return _login_page(next, error=False, status=200)

        @app.post(LOGIN_PATH, include_in_schema=False)
        async def login_submit(request: Request):
            form = await request.form()
            nxt = str(form.get("next") or "/")
            if not nxt.startswith("/") or nxt.startswith("//"):
                nxt = "/"
            if not hmac.compare_digest(str(form.get("password") or ""), password):
                return _login_page(nxt, error=True)
            resp = RedirectResponse(nxt, status_code=303)
            resp.set_cookie(COOKIE, expected, max_age=60 * 60 * 24 * 60, httponly=True,
                            secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https",
                            samesite="lax")
            return resp

    dist = Path(os.environ.get("FRONTEND_DIST") or Path(__file__).parent.parent / "frontend" / "dist").resolve()
    if (dist / "_pages" / "phone" / "it" / "index.html").is_file():
        prebuilt_pages(app, db, dist)


TABLET_UA = re.compile(r"iPad|Tablet|Kindle|Silk|PlayBook")
PHONE_UA = re.compile(r"Mobile|iPhone|iPod|Android")
SCREENS = ("phone", "tablet", "desktop")


def screen_of(request: Request) -> str:
    """Which set of pre-built pages to send: 'phone', 'tablet' or 'desktop'. Each page notes the real
    width of the screen in the 'scr' cookie (app/+html.tsx), so from the second page on this is exact;
    on a first visit it is guessed from the browser name. A wrong guess only means the page stays
    hidden until the app has laid it out for the real screen."""
    scr = request.cookies.get("scr")
    if scr in SCREENS:
        return scr
    ua = request.headers.get("user-agent") or ""
    if TABLET_UA.search(ua) or ("Android" in ua and "Mobile" not in ua):
        return "tablet"
    return "phone" if PHONE_UA.search(ua) else "desktop"


def find_prebuilt(pages: Path):
    """(screen, language, URL path) -> pre-built HTML file (scripts/build-web.sh), or None.
    'place/abc' -> place/[id].html, 'food' -> food/index.html, '' -> index.html."""
    cache: dict[tuple[str, str, str], Path | None] = {}

    def lookup(root: Path, parts: list[str]) -> Path | None:
        if not parts:
            f = root / "index.html"
            return f if f.is_file() else None
        head, rest = parts[0], parts[1:]
        if not rest and (root / f"{head}.html").is_file():
            return root / f"{head}.html"
        if (root / head).is_dir() and (found := lookup(root / head, rest)):
            return found
        for dyn in sorted(root.glob("[[]*[]]*")):  # [id].html or [id]/
            if dyn.is_file() and not rest and dyn.suffix == ".html":
                return dyn
            if dyn.is_dir() and (found := lookup(dyn, rest)):
                return found
        return None

    def find(screen: str, lang: str, path: str) -> Path | None:
        key = (screen, lang, path)
        if key not in cache:
            root = pages / screen if (pages / screen).is_dir() else pages / "phone"
            parts = [p for p in path.split("/") if p]
            if any(p.startswith((".", "_", "[", "(")) for p in parts):
                cache[key] = None
            elif parts == ["+not-found"]:
                f = root / lang / "+not-found.html"
                cache[key] = f if f.is_file() else root / "it" / "+not-found.html"
            else:
                cache[key] = lookup(root / lang, parts) or (lookup(root / "it", parts) if lang != "it" else None)
            if len(cache) > 5000:
                cache.clear()
        return cache[key]

    return find


# Keeps the guest's house manual (/manual) usable without internet: the page, its scripts and photos are
# saved on the phone while it is open, and shown from there when the network is missing.
# Only requests made for the manual are touched; the rest of the site works as before.
MANUAL_SW = """
const CACHE = "manual-v1";
const isManual = (u) => { try { return new URL(u).pathname.startsWith("/manual"); } catch (e) { return false; } };
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const r = e.request;
  if (r.method !== "GET" || new URL(r.url).origin !== self.location.origin) return;
  const url = new URL(r.url);
  const forManual = r.mode === "navigate" ? url.pathname.startsWith("/manual") : isManual(r.referrer);
  if (!forManual || url.pathname.startsWith("/api/") && !url.pathname.startsWith("/api/files/")) return;
  const immutable = url.pathname.startsWith("/_expo/static/") || url.pathname.startsWith("/assets/");
  e.respondWith(caches.open(CACHE).then(async (c) => {
    if (immutable) {
      const hit = await c.match(r);
      if (hit) return hit;
    }
    try {
      const res = await fetch(r);
      if (res.ok) c.put(r.mode === "navigate" ? "/manual" : r, res.clone());
      return res;
    } catch (err) {
      const hit = await c.match(r.mode === "navigate" ? "/manual" : r);
      if (hit) return hit;
      throw err;
    }
  }));
});
"""


def prebuilt_pages(app: FastAPI, db, dist: Path) -> None:
    """Serve the web app built with pages already drawn (web "static" output), one set per screen
    (phone, tablet, desktop) and language."""
    find = find_prebuilt(dist / "_pages")
    hero = sorted(dist.glob("assets/**/hero-trappeto.*.jpg"))
    if hero:
        seo.HERO_URL = "/" + hero[0].relative_to(dist).as_posix()
    font = sorted(dist.glob("assets/**/MaterialDesignIcons*.ttf"))
    # The icon font, declared in the page itself so icons show with the first drawing.
    font_head = b""
    if font:
        url = "/" + font[0].relative_to(dist).as_posix()
        font_head = (f'<link rel="preload" href="{url}" as="font" type="font/ttf" crossorigin>'
                     f'<style>@font-face{{font-family:"MaterialDesignIcons";src:url("{url}") format("truetype");font-display:block}}</style>').encode()

    @app.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
    async def sitemap(request: Request):
        return await seo.sitemap_xml(db, request)

    @app.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms(request: Request):
        return await seo.llms_txt(db, request)

    @app.api_route("/manual-sw.js", methods=["GET", "HEAD"], include_in_schema=False)
    async def manual_sw():
        return Response(MANUAL_SW, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def robots(request: Request):
        return seo.robots_txt(request)

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def frontend(path: str, request: Request):
        if path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        f = (dist / path).resolve()
        if path and not path.startswith("_pages") and f.is_file() and dist in f.parents:
            # Scripts and images have a content hash in their name: a new build gets new names,
            # so browsers can keep them for a year without asking again.
            hashed = path.startswith(("_expo/static/", "assets/"))
            return FileResponse(f, headers={"Cache-Control": IMMUTABLE if hashed else "public, max-age=3600"})
        screen = screen_of(request)
        find_page = lambda lang, p: find(screen, lang, p)  # noqa: E731
        if db is None:
            lang, _ = seo.page_lang(request)
            page = find_page(lang, path.strip("/")) or find_page(lang, "+not-found")
            return HTMLResponse(page.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})
        resp = await seo.render_prebuilt(db, request, path, find_page)
        resp.headers["Vary"] = "Accept-Language, User-Agent, Cookie"
        if font_head:
            resp.body = resp.body.replace(b"</head>", font_head + b"</head>", 1)
            resp.headers["content-length"] = str(len(resp.body))
        return resp
