import { Image } from "expo-image";
import type { StyleProp, ImageStyle } from "react-native";

export type PhotoProps = {
  source: { uri: string } | number;
  style?: StyleProp<ImageStyle>;
  contentFit?: "cover" | "contain";
  accessibilityLabel?: string;
  priority?: "high" | "normal" | "low";
};

/** A photo. On phones and tablets (apps) it is drawn by expo-image; see Photo.web.tsx for the website. */
export function Photo({ source, style, contentFit = "cover", accessibilityLabel, priority }: PhotoProps) {
  return <Image source={source} style={style} contentFit={contentFit} accessibilityLabel={accessibilityLabel} priority={priority} transition={200} />;
}
