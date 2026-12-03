import { useWindowDimensions, ViewStyle } from "react-native";

// Screen classes: phone (< 768 px), tablet (768–1099 px), desktop (>= 1100 px).
// Phones keep the app layout; tablets and computers get a wider, website-style layout.
export const TABLET_MIN = 768;
export const DESKTOP_MIN = 1100;
export const CONTENT_MAX = 1200;

export function useLayout() {
  const { width } = useWindowDimensions();
  const isDesktop = width >= DESKTOP_MIN;
  const isTablet = width >= TABLET_MIN && !isDesktop;
  const wide = width >= TABLET_MIN;
  // Centered content column with side margins on wide screens.
  const content: ViewStyle = wide ? { width: "100%", maxWidth: CONTENT_MAX, alignSelf: "center", paddingHorizontal: isDesktop ? 32 : 24 } : {};
  return { width, isPhone: !wide, isTablet, isDesktop, wide, content };
}
