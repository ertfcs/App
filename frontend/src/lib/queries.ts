import { useQuery } from "@tanstack/react-query";
import { api, mediaUri } from "./api";
import { useAuth } from "./auth";

export type Property = {
  name: string;
  location: string;
  rooms: number;
  bathrooms: number;
  kitchen: number;
  living_room: number;
  max_guests: number;
  description: string;
  amenities: string[];
};

export type Photo = { id: string; data_url: string; filename?: string; order?: number };

export type Availability = {
  blocked_dates: string[];
  /** Days outside the open period: selectable, price on request. */
  request_dates?: string[];
  min_nights?: number;
  prices: Record<string, number>;
  booking_prices: Record<string, number>;
  base_price: number;
  base_booking_price: number;
  booking_url: string;
};

export type Poi = {
  id: string;
  name: string;
  category: "art" | "beach" | "nature";
  lat: number;
  lng: number;
  description?: string;
  town?: string;
  province?: string;
  price?: string;
  hours?: string;
  duration?: string;
  best_time?: "" | "morning" | "afternoon" | "evening"; // best time of day for the visit (smart itinerary)
  discount?: string;
  notes?: string;
  ticket_url?: string;
  maps_url?: string;
  image_url?: string;
  how_to?: string;
  maps_query?: string;
  must_see?: boolean;
  tourism?: TourismLevel | ""; // admin only: the server sends it only to a logged-in host
  to_verify?: string[];
  i18n?: Record<string, Record<string, string>>;
  i18n_src?: Record<string, string>;
  image_credit?: string; // shown on the photo, e.g. Wikimedia author and licence
  info_updated?: string; // YYYY-MM-DD: when hours, prices and directions were last updated
  // Link with the Beaches section: "both" = attraction that is also a beach, "beach" = shown only among the beaches
  beach_role?: "attraction" | "both" | "beach";
  beach_id?: string;
};

export type TourismLevel = "high" | "medium" | "low";
/** How touristy a place is: seen only by the logged-in host (labels in Italian, like the rest of the admin). */
export const TOURISM: Record<TourismLevel, { label: string; color: string }> = {
  high: { label: "Molto turistico", color: "#8A5A00" },
  medium: { label: "Turistico", color: "#2B6A5B" },
  low: { label: "Poco turistico", color: "#56646B" },
};

/** False for an attraction the host chose to show only in the Beaches section. */
export const isAttraction = (p: Poi) => p.beach_role !== "beach";

/** Text of a field in the current language. Falls back to the Italian text when there is no translation,
 * or when the Italian text was changed after it was translated (e.g. edited in the admin). */
export function poiText(poi: Poi, field: keyof Poi & string, lang: string): string | undefined {
  const it = poi[field] as string | undefined;
  const code = (lang || "it").slice(0, 2);
  if (code === "it" || !it) return it;
  const tr = poi.i18n?.[code]?.[field];
  if (tr && poi.i18n_src?.[field] === it) return tr;
  return COMMON_VALUES[it.trim()]?.[code] ?? it;
}

// Short values that also come from other sources (ticket data, admin) without a stored translation.
const COMMON_VALUES: Record<string, Record<string, string>> = {
  Gratis: { en: "Free", es: "Gratis", fr: "Gratuit", de: "Kostenlos" },
  "Sempre accessibile": { en: "Always open", es: "Siempre accesible", fr: "Toujours accessible", de: "Immer zugänglich" },
  "Orari variabili: controlla prima di andare": {
    en: "Hours vary: check before you go",
    es: "Horario variable: compruébalo antes de ir",
    fr: "Horaires variables : vérifiez avant d'y aller",
    de: "Wechselnde Öffnungszeiten: vorher prüfen",
  },
};

export type Faq = { id: string; category: string; question: string; answer: string };

export type Itinerary = {
  id: string;
  slug?: string;
  title?: string;
  days?: number;
  summary?: string;
  description?: string;
  cover_image?: string;
};

/** Description and amenities come back translated in `lang` when a ready translation exists. */
export const useProperty = (lang = "it") =>
  useQuery({
    queryKey: ["property", lang],
    queryFn: async () => (await api.get<Property>("/property", { params: { lang } })).data,
  });

/** "novembre 2026" / "November 2026": month and year the attraction's information was last updated. */
export function infoUpdatedLabel(poi: Poi, lang: string): string | null {
  if (!poi.info_updated) return null;
  const d = new Date(poi.info_updated + "T12:00:00");
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleDateString((lang || "it").slice(0, 2), { month: "long", year: "numeric" });
}

/** Photos come as /api/files/... addresses (older ones as data URLs); make them loadable on every platform. */
export const withPhotoUris = (list: Photo[]) => list.map((p) => ({ ...p, data_url: mediaUri(p.data_url) }));

export const usePhotos = () =>
  useQuery({
    queryKey: ["photos"],
    queryFn: async () => (await api.get<Photo[]>("/photos")).data,
    select: withPhotoUris,
  });

export const useGalleryPhotos = () =>
  useQuery({
    queryKey: ["gallery-photos"],
    queryFn: async () => (await api.get<Photo[]>("/gallery-photos")).data,
    select: withPhotoUris,
  });

/** All photos for guests: the house first, then the gallery. */
export const useAllPhotos = () => {
  const house = usePhotos();
  const gallery = useGalleryPhotos();
  const data = [...(house.data ?? []), ...(gallery.data ?? [])];
  return { data, houseCount: house.data?.length ?? 0, isLoading: house.isLoading };
};

export const useAvailability = () =>
  useQuery({
    queryKey: ["availability"],
    queryFn: async () => (await api.get<Availability>("/availability")).data,
  });

export const usePois = () => {
  // the list differs for the logged-in host (admin-only fields), so it is cached per login state
  const { token } = useAuth();
  return useQuery({
    queryKey: ["pois", !!token],
    queryFn: async () => (await api.get<Poi[]>("/pois")).data,
  });
};

export const useFaqs = (lang: string) =>
  useQuery({
    queryKey: ["faqs", lang],
    queryFn: async () => (await api.get<{ faqs: Faq[] }>(`/faqs?lang=${lang}`)).data.faqs,
  });

export type Brochure = { slug: string; title: string; pages: number; visibility: "public" | "code_only" | "hidden" };
export const useBrochures = () =>
  useQuery({
    queryKey: ["brochures"],
    queryFn: async () => (await api.get<{ brochures: Brochure[] }>("/brochures")).data.brochures,
  });

export const useItineraries = (lang: string) =>
  useQuery({
    queryKey: ["itineraries", lang],
    queryFn: async () =>
      (await api.get<{ itineraries: Itinerary[] }>(`/itineraries?lang=${lang}`)).data.itineraries,
  });
