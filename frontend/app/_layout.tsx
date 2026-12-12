import { QueryClientProvider } from "@tanstack/react-query";
import { Stack } from "expo-router";
import { useEffect } from "react";
import { LogBox, View } from "react-native";
import { GestureHandlerRootView } from "react-native-gesture-handler";
import { KeyboardProvider } from "react-native-keyboard-controller";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { StatusBar } from "expo-status-bar";

import { ErrorBoundary } from "@/src/components/error-boundary";
import { queryClient } from "@/src/query-client";
import { AuthProvider } from "@/src/lib/auth";
import { FavoritesProvider } from "@/src/lib/favorites";
import { ItineraryProvider } from "@/src/lib/itinerary";
import { GuestAccessProvider } from "@/src/lib/guestAccess";
import { ToastProvider } from "@/src/components/ui";
import { useTrackVisit } from "@/src/lib/visits";
import "@/src/i18n";
import "@/src/lib/iconFont";

LogBox.ignoreAllLogs(true);

export default function RootLayout() {
  useTrackVisit();
  // Web: the pages arrive already drawn by the server for a phone screen; on large
  // screens they stay hidden until the app has laid them out for that width (see +html).
  useEffect(() => {
    if (typeof document === "undefined") return;
    // Two frames later: after the pages have switched to the real screen width (useScreenSize).
    requestAnimationFrame(() => requestAnimationFrame(() => document.documentElement.classList.add("app-ready")));
  }, []);
  return (
    <ErrorBoundary>
      <GestureHandlerRootView style={{ flex: 1 }}>
        <SafeAreaProvider>
          <KeyboardProvider>
            <QueryClientProvider client={queryClient}>
              <AuthProvider>
                <FavoritesProvider>
                  <GuestAccessProvider>
<ItineraryProvider>
                    <ToastProvider>
                      <View style={{ flex: 1, backgroundColor: "#FAF8F5" }}>
                        <StatusBar style="dark" />
                        <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: "#FAF8F5" } }} />
                      </View>
                    </ToastProvider>
                  </ItineraryProvider>
</GuestAccessProvider>
                </FavoritesProvider>
              </AuthProvider>
            </QueryClientProvider>
          </KeyboardProvider>
        </SafeAreaProvider>
      </GestureHandlerRootView>
    </ErrorBoundary>
  );
}
