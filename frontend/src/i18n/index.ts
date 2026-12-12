import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import * as Localization from "expo-localization";

import it from "./locales/it.json";
import en from "./locales/en.json";
import es from "./locales/es.json";
import fr from "./locales/fr.json";
import de from "./locales/de.json";

export const SUPPORTED_LANGUAGES = [
  { code: "it", label: "Italiano", flag: "🇮🇹" },
  { code: "en", label: "English", flag: "🇬🇧" },
  { code: "es", label: "Español", flag: "🇪🇸" },
  { code: "fr", label: "Français", flag: "🇫🇷" },
  { code: "de", label: "Deutsch", flag: "🇩🇪" },
];

const SUPPORTED = ["it", "en", "es", "fr", "de"];

// On the web a link can ask for a language with ?lang=xx (used by Google for the language versions).
function urlLanguage(): string | null {
  try {
    if (typeof window === "undefined" || !window.location) return null;
    const code = new URLSearchParams(window.location.search).get("lang")?.slice(0, 2).toLowerCase();
    return code && SUPPORTED.includes(code) ? code : null;
  } catch {
    return null;
  }
}

function deviceLanguage(): string {
  try {
    const locales = Localization.getLocales();
    const code = locales?.[0]?.languageCode ?? "it";
    return SUPPORTED.includes(code) ? code : "it";
  } catch {
    return "it";
  }
}

// Pages pre-built on the server (web "static" output) are made once per language:
// the build passes the language in STATIC_LANG (see scripts/build-web.sh).
function staticLanguage(): string {
  const code = (typeof process !== "undefined" && process.env?.STATIC_LANG) || "it";
  return SUPPORTED.includes(code) ? code : "it";
}

if (!i18n.isInitialized) {
  i18n.use(initReactI18next).init({
    resources: {
      it: { translation: it },
      en: { translation: en },
      es: { translation: es },
      fr: { translation: fr },
      de: { translation: de },
    },
    lng: typeof window === "undefined" ? staticLanguage() : urlLanguage() ?? deviceLanguage(),
    fallbackLng: "it",
    supportedLngs: SUPPORTED,
    interpolation: { escapeValue: false },
    compatibilityJSON: "v4",
  });
}

// Web: keep <html lang> and the ?lang= of the address in step with the chosen language,
// so a copied or shared link opens in the same language.
if (typeof document !== "undefined") {
  const sync = (lng: string) => {
    try {
      document.documentElement.lang = lng;
      const url = new URL(window.location.href);
      if (url.searchParams.get("lang") !== lng && (url.searchParams.has("lang") || lng !== deviceLanguage())) {
        url.searchParams.set("lang", lng);
        window.history.replaceState(window.history.state, "", url.toString());
      }
    } catch {
      // address bar not available (e.g. inside a preview frame)
    }
  };
  sync(i18n.language);
  i18n.on("languageChanged", sync);
}

export default i18n;
