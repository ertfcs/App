import { useSyncExternalStore } from "react";
import { Dimensions, ViewStyle } from "react-native";

// Screen classes: phone (< 768 px), tablet (768–1099 px), desktop (>= 1100 px).
// Phones keep the app layout; tablets and computers get a wider, website-style layout.
export const TABLET_MIN = 768;
export const DESKTOP_MIN = 1100;
export const CONTENT_MAX = 1200;

// Web pages are drawn in advance, for a phone, a tablet and a computer screen of these
// sizes (scripts/build-web.sh); the server sends each screen its own. The first drawing in the
// browser must use the same size as the page received (otherwise React throws the page away and
// draws it again); right after, the real screen size is used.
const PREBUILT_SCREENS = {
  phone: { width: 390, height: 844 },
  tablet: { width: 820, height: 1180 },
  desktop: { width: 1280, height: 800 },
};
function prebuiltScreen(): { width: number; height: number } {
  const kind: string | undefined =
    typeof document === "undefined"
      ? typeof process !== "undefined" && process.env?.STATIC_SCREEN
      : document.documentElement.dataset.screen;
  return kind === "tablet" || kind === "desktop" ? PREBUILT_SCREENS[kind] : PREBUILT_SCREENS.phone;
}
const SERVER_SCREEN = prebuiltScreen();

let current: { width: number; height: number } | undefined;
function realScreen() {
  if (!current) {
    const { width, height } = Dimensions.get("window");
    current = { width, height };
  }
  return current;
}
function onScreenChange(changed: () => void) {
  const sub = Dimensions.addEventListener("change", ({ window }) => {
    current = { width: window.width, height: window.height };
    changed();
  });
  return () => sub.remove();
}

/**
 * Screen size, like useWindowDimensions, safe for the pages drawn in advance on the web: while
 * React takes over a page part drawn in advance (also parts it takes over later than the rest),
 * it uses the size that part was drawn for, then redraws it for the real screen.
 */
export function useScreenSize(): { width: number; height: number } {
  return useSyncExternalStore(onScreenChange, realScreen, () => SERVER_SCREEN);
}

export function useLayout() {
  const { width } = useScreenSize();
  const isDesktop = width >= DESKTOP_MIN;
  const isTablet = width >= TABLET_MIN && !isDesktop;
  const wide = width >= TABLET_MIN;
  // Centered content column with side margins on wide screens.
  const content: ViewStyle = wide ? { width: "100%", maxWidth: CONTENT_MAX, alignSelf: "center", paddingHorizontal: isDesktop ? 32 : 24 } : {};
  return { width, isPhone: !wide, isTablet, isDesktop, wide, content };
}

const noSubscribe = () => () => {};
/**
 * False while the page drawn in advance is being taken over (hydration), true afterwards. Use it for parts
 * that depend on data the pre-drawn page could not have, so the first client render matches that page.
 */
export function useHydrated() {
  return useSyncExternalStore(noSubscribe, () => true, () => false);
}
