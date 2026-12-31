import { Tabs } from "expo-router";
import { Platform } from "react-native";
import type { BottomTabBarButtonProps } from "expo-router/build/react-navigation/bottom-tabs";
import { PlatformPressable } from "expo-router/build/react-navigation/elements";
import { useTranslation } from "react-i18next";
import { useTheme } from "@/src/theme";
import { fonts } from "@/src/lib/typography";
import { Icon, IconName } from "@/src/components/Icon";
import { useLayout } from "@/src/lib/layout";

export default function GuestLayout() {
  const { colors } = useTheme();
  const { t } = useTranslation();
  // Tablets and computers use the navigation bar at the top (in Header) instead of the bottom tabs.
  const { wide } = useLayout();

  const makeIcon = (name: IconName) => {
    const TabBarIcon = ({ color, size }: { color: string; size: number }) => (
      <Icon name={name} size={size ?? 24} color={color} />
    );
    return TabBarIcon;
  };

  // Web: each tab is a real link, so it works even in the first seconds, while the
  // page sent by the server is shown and the app is still loading.
  const link = (href: string) =>
    Platform.OS === "web"
      ? { tabBarButton: (props: BottomTabBarButtonProps) => <PlatformPressable {...props} href={href} /> }
      : {};

  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.brandPrimary,
        tabBarInactiveTintColor: colors.muted,
        tabBarStyle: {
          backgroundColor: colors.surfaceSecondary,
          borderTopColor: colors.divider,
          ...(Platform.OS === "web" ? { height: 64 } : {}),
          ...(wide ? { display: "none" as const } : {}),
        },
        tabBarItemStyle: { alignSelf: "center" },
        tabBarLabelStyle: { fontFamily: fonts.body, fontSize: 12, fontWeight: "600" },
      }}
    >
      <Tabs.Screen
        name="index"
        options={{ ...link("/"), title: t("nav.home"), tabBarIcon: makeIcon("home-variant") }}
      />
      <Tabs.Screen
        name="services"
        options={{ ...link("/services"), title: t("services.tab"), tabBarIcon: makeIcon("room-service-outline") }}
      />
      <Tabs.Screen
        name="map"
        options={{ ...link("/map"), title: t("services.itineraries_tab"), tabBarIcon: makeIcon("map-marker-path") }}
      />
      <Tabs.Screen
        name="info"
        options={{ ...link("/info"), title: "Info", tabBarIcon: makeIcon("information-outline") }}
      />
    </Tabs>
  );
}
