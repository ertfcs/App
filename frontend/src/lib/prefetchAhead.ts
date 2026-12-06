import { useCallback, useRef } from "react";
import type { ViewToken } from "react-native";
import { prefetchImages } from "@/src/lib/api";

const AHEAD = 6;
// Wait a little before downloading the next photos, so the photos already on screen download first.
const DELAY_MS = 800;

/** For a FlatList: when cards come on screen, download the photos of the next few cards. */
export function usePrefetchAhead(photoUris: (string | null | undefined)[]) {
  const uris = useRef(photoUris);
  uris.current = photoUris;
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const onViewableItemsChanged = useCallback(({ viewableItems }: { viewableItems: ViewToken[] }) => {
    const last = Math.max(-1, ...viewableItems.map((v) => v.index ?? -1));
    clearTimeout(timer.current);
    timer.current = setTimeout(() => prefetchImages(uris.current.slice(last + 1, last + 1 + AHEAD)), DELAY_MS);
  }, []);
  return { onViewableItemsChanged, viewabilityConfig: VIEWABILITY };
}

const VIEWABILITY = { itemVisiblePercentThreshold: 1 };
