import axios from "axios";
import { PixelRatio } from "react-native";
import { storage } from "@/src/utils/storage";

const BACKEND_URL = process.env.EXPO_PUBLIC_BACKEND_URL;
export const API_BASE = `${BACKEND_URL}/api`;

export const TOKEN_KEY = "traap_admin_token";

export const api = axios.create({ baseURL: API_BASE, timeout: 60000 });

// Resolve backend-relative media paths (e.g. "/api/files/...") to absolute URLs.
export const mediaUri = (u?: string | null) => (u && u.startsWith("/api/") ? `${BACKEND_URL}${u}` : u || "");

// Widths the server prepares for every photo (IMAGE_WIDTHS in backend/server.py).
const IMAGE_WIDTHS = [320, 480, 640, 800, 1080, 1600];

/** An uploaded photo at the size it fills on screen (cssWidth points × pixel density, so it stays
 *  sharp), as a light WebP copy that the server has ready. Other images are returned unchanged. */
export const imgUri = (u: string | null | undefined, cssWidth: number) => {
  const full = mediaUri(u);
  // Photos at 2 pixels per point look the same as at 3 on a phone or tablet screen, and are much lighter.
  const px = cssWidth * Math.min(PixelRatio.get() || 1, 2);
  return sizedUri(full, IMAGE_WIDTHS.find((w) => w >= px) ?? IMAGE_WIDTHS[IMAGE_WIDTHS.length - 1]);
};

/** Width (points) of the photo on place and beach cards; lists use it to fetch the next photos early. */
export const CARD_PHOTO_WIDTH = 400;

const prefetched = new Set<string>();
/** Web: start downloading photos before their card reaches the screen, so they show at once
 *  when it does (the browser alone waits until the card is visible). */
export function prefetchImages(uris: (string | null | undefined)[]) {
  if (typeof window === "undefined" || typeof window.Image !== "function") return;
  for (const u of uris) {
    if (!u || prefetched.has(u)) continue;
    prefetched.add(u);
    const im = new window.Image();
    im.decoding = "async";
    im.src = u;
  }
}

/** A smaller copy of an uploaded photo (the server resizes it), for thumbnails and previews. */
export const sizedUri = (u: string, width: number) => (u.includes("/api/files/") && !u.includes("?") ? `${u}?w=${width}` : u);

api.interceptors.request.use(async (cfg) => {
  const token = await storage.secureGet<string>(TOKEN_KEY, "");
  if (token) {
    cfg.headers = cfg.headers ?? {};
    cfg.headers.Authorization = `Bearer ${token}`;
  }
  return cfg;
});
