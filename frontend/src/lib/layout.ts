import { useEffect, useState } from "react";
import { Platform, useWindowDimensions, ViewStyle } from "react-native";

// Screen classes: phone (< 768 px), tablet (768–1099 px), desktop (>= 1100 px).
// Phones keep the app layout; tablets and computers get a wider, website-style layout.
export const TABLET_MIN = 768;
export const DESKTOP_MIN = 1100;
export const CONTENT_MAX = 1200;

// Web pages are drawn in advance on the server for a phone screen of this size. The first
// drawing in the browser must use the same size (otherwise React throws the page away and
// draws it again); right after, the real screen size is used.
const SERVER_SCREEN = { width: 390, height: 844 };
let hydrated = Platform.OS !== "web";

/** Screen size, like useWindowDimensions, safe for the pages drawn in advance on the web. */
export function useScreenSize(): { width: number; height: number } {
  const real = useWindowDimensions();
  const [ready, setReady] = useState(hydrated);
  useEffect(() => {
    hydrated = true;
    setReady(true);
  }, []);
  return ready ? real : SERVER_SCREEN;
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
