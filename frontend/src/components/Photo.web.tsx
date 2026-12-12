import { createElement } from "react";
import { View } from "react-native";
import { Asset } from "expo-asset";
import type { PhotoProps } from "./Photo";

/**
 * A photo on the website: a plain browser <img>. The browser starts downloading it as soon as the
 * page arrives (even before the app has started), shows it the moment it is there (no fade, no
 * JavaScript in between) and skips photos far below the screen until they get close.
 */
export function Photo({ source, style, contentFit = "cover", accessibilityLabel, priority, position = "center" }: PhotoProps) {
  const src = typeof source === "number" ? Asset.fromModule(source).uri : source.uri;
  const high = priority === "high";
  return (
    <View style={[{ overflow: "hidden" }, style as object]}>
      {createElement("img", {
        src,
        alt: accessibilityLabel ?? "",
        loading: high ? "eager" : "lazy",
        decoding: "async",
        fetchpriority: high ? "high" : undefined,
        draggable: false,
        style: { width: "100%", height: "100%", objectFit: contentFit, objectPosition: `center ${position}`, display: "block" },
      })}
    </View>
  );
}
