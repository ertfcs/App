import React from "react";
import { Pressable, Text } from "react-native";
import { useTranslation } from "react-i18next";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius } from "@/src/lib/typography";

// "Show all details" switch for the compact cards of the long guest lists.
export function DetailsToggle({ open, onToggle, testID }: { open: boolean; onToggle: () => void; testID?: string }) {
  const { t } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  return (
    <Pressable
      testID={testID}
      onPress={onToggle}
      accessibilityRole="button"
      accessibilityState={{ expanded: open }}
      style={({ pressed }) => [s.btn, pressed && { opacity: 0.8 }]}
    >
      <Text style={s.txt}>{open ? t("ui.card.less") : t("ui.card.more")}</Text>
      <Icon name={open ? "chevron-up" : "chevron-down"} size={18} color={colors.brandText} />
    </Pressable>
  );
}

const useStyles = makeStyles((c) => ({
  btn: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: 8, paddingHorizontal: 10, borderRadius: radius.md, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceTertiary },
  txt: { color: c.brandText, fontSize: 14, fontWeight: "700", fontFamily: fonts.body },
}));
