import { useCallback, useRef } from "react";
import type { ViewToken } from "react-native";
import { prefetchImages } from "@/src/lib/api";

const AHEAD = 12;

/** For a FlatList: when cards come on screen, download the photos of the next few cards. */
export function usePrefetchAhead(photoUris: (string | null | undefined)[]) {
  const uris = useRef(photoUris);
  uris.current = photoUris;
  const onViewableItemsChanged = useCallback(({ viewableItems }: { viewableItems: ViewToken[] }) => {
    const last = Math.max(-1, ...viewableItems.map((v) => v.index ?? -1));
    prefetchImages(uris.current.slice(last + 1, last + 1 + AHEAD));
  }, []);
  return { onViewableItemsChanged, viewabilityConfig: VIEWABILITY };
}

const VIEWABILITY = { itemVisiblePercentThreshold: 1 };
