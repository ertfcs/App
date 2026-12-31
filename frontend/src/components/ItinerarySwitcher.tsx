import React, { useState } from "react";
import { View, Text, Pressable, Modal, ScrollView } from "react-native";
import { useTranslation } from "react-i18next";

import { Field, Button, useToast } from "@/src/components/ui";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { useItinerary, MAX_ITINERARIES } from "@/src/lib/itinerary";
import { useGuestAccess } from "@/src/lib/guestAccess";

type Ask = { kind: "new" | "copy" | "rename"; name: string } | null;

/** "My itineraries": the guest's itineraries as chips, plus new / rename / duplicate / delete for the open one. */
export function ItinerarySwitcher() {
  const { t } = useTranslation();
  const s = useStyles();
  const { colors } = useTheme();
  const toast = useToast();
  const it = useItinerary();
  const { unlocked } = useGuestAccess();
  const [ask, setAsk] = useState<Ask>(null);
  const [confirmDel, setConfirmDel] = useState(false);

  const nameOf = (id: string) => {
    const k = it.itineraries.findIndex((x) => x.id === id);
    return it.itineraries[k]?.name || t("itins.default", { n: k + 1 });
  };
  const full = it.itineraries.length >= MAX_ITINERARIES;
  const single = it.itineraries.length === 1;
  const activeName = nameOf(it.activeId);

  const confirm = () => {
    if (!ask) return;
    const name = ask.name.trim();
    let ok = true;
    if (ask.kind === "new") ok = it.create(name);
    else if (ask.kind === "copy") ok = it.duplicate(it.activeId, name);
    else it.rename(it.activeId, name);
    if (!ok) toast.show(t("itins.full", { n: MAX_ITINERARIES }), "error");
    setAsk(null);
  };

  return (
    <View style={{ gap: spacing.sm }} testID="itins">
      <View style={s.head}>
        <Icon name="playlist-check" size={18} color={colors.brandPrimary} />
        <Text style={s.title}>{t("itins.title")}</Text>
        <Text style={s.count}>
          {it.itineraries.length}/{MAX_ITINERARIES}
        </Text>
      </View>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8 }}>
        {it.itineraries.map((x) => {
          const on = x.id === it.activeId;
          return (
            <Pressable
              key={x.id}
              testID={`itin-${x.id}`}
              onPress={() => it.select(x.id)}
              style={[s.chip, on && s.chipOn]}
              accessibilityRole="button"
              accessibilityState={{ selected: on }}
            >
              <Text style={[s.chipTxt, on && { color: colors.onBrandPrimary }]} numberOfLines={1}>
                {nameOf(x.id)} · {x.count}
              </Text>
            </Pressable>
          );
        })}
        <Pressable
          testID="itin-new"
          onPress={() => (full ? toast.show(t("itins.full", { n: MAX_ITINERARIES }), "error") : setAsk({ kind: "new", name: "" }))}
          style={[s.chip, s.chipNew, full && { opacity: 0.45 }]}
          accessibilityRole="button"
        >
          <Icon name="plus" size={16} color={colors.brandText} />
          <Text style={[s.chipTxt, { color: colors.brandText }]}>{t("itins.new")}</Text>
        </Pressable>
      </ScrollView>
      <View style={s.actions}>
        <Action testID="itin-rename" icon="pencil-outline" label={t("itins.rename")} onPress={() => setAsk({ kind: "rename", name: it.itineraries.find((x) => x.id === it.activeId)?.name || "" })} />
        <Action
          testID="itin-copy"
          icon="content-copy"
          label={t("itins.duplicate")}
          onPress={() => (full ? toast.show(t("itins.full", { n: MAX_ITINERARIES }), "error") : setAsk({ kind: "copy", name: t("itins.copy_of", { name: activeName }) }))}
        />
        <Action testID="itin-delete" icon={single ? "broom" : "trash-can-outline"} label={single ? t("map_page.clear") : t("itins.delete")} onPress={() => setConfirmDel(true)} danger />
      </View>

      {unlocked ? (
        <Text style={s.note} testID="itin-saved-note">
          {t("itins.saved_note")}
        </Text>
      ) : null}

      <Modal visible={!!ask} transparent animationType="fade" onRequestClose={() => setAsk(null)}>
        <Pressable style={s.backdrop} onPress={() => setAsk(null)}>
          <Pressable style={s.box} onPress={(e) => e.stopPropagation()}>
            <Text style={s.boxTitle}>{ask?.kind === "rename" ? t("itins.rename") : ask?.kind === "copy" ? t("itins.duplicate") : t("itins.new_title")}</Text>
            <Field
              value={ask?.name ?? ""}
              onChangeText={(v) => setAsk((a) => (a ? { ...a, name: v.slice(0, 40) } : a))}
              placeholder={t("itins.name_ph")}
              testID="itin-name"
            />
            <View style={{ flexDirection: "row", gap: spacing.sm }}>
              <View style={{ flex: 1 }}>
                <Button label={t("plan.cancel")} variant="outline" onPress={() => setAsk(null)} />
              </View>
              <View style={{ flex: 1 }}>
                <Button testID="itin-ok" label={t("itins.ok")} onPress={confirm} />
              </View>
            </View>
          </Pressable>
        </Pressable>
      </Modal>

      <Modal visible={confirmDel} transparent animationType="fade" onRequestClose={() => setConfirmDel(false)}>
        <Pressable style={s.backdrop} onPress={() => setConfirmDel(false)}>
          <Pressable style={s.box} onPress={(e) => e.stopPropagation()}>
            <Text style={s.boxTitle}>{single ? t("itins.clear_q", { name: activeName }) : t("itins.delete_q", { name: activeName })}</Text>
            <View style={{ flexDirection: "row", gap: spacing.sm }}>
              <View style={{ flex: 1 }}>
                <Button label={t("plan.cancel")} variant="outline" onPress={() => setConfirmDel(false)} />
              </View>
              <View style={{ flex: 1 }}>
                <Button
                  testID="itin-del-ok"
                  label={single ? t("map_page.clear") : t("itins.delete")}
                  onPress={() => {
                    if (single) it.clear();
                    else it.removeItinerary(it.activeId);
                    setConfirmDel(false);
                  }}
                />
              </View>
            </View>
          </Pressable>
        </Pressable>
      </Modal>
    </View>
  );
}

function Action({ icon, label, onPress, danger, testID }: { icon: any; label: string; onPress: () => void; danger?: boolean; testID: string }) {
  const s = useStyles();
  const { colors } = useTheme();
  return (
    <Pressable testID={testID} onPress={onPress} style={s.action} accessibilityRole="button" hitSlop={4}>
      <Icon name={icon} size={16} color={danger ? colors.error : colors.brandText} />
      <Text style={[s.actionTxt, danger && { color: colors.error }]}>{label}</Text>
    </Pressable>
  );
}

const useStyles = makeStyles((c) => ({
  head: { flexDirection: "row", alignItems: "center", gap: 8 },
  title: { flex: 1, color: c.onSurface, fontSize: 16, fontFamily: fonts.heading },
  count: { color: c.muted, fontSize: 12.5, fontFamily: fonts.body },
  chip: { flexDirection: "row", alignItems: "center", gap: 4, maxWidth: 220, paddingHorizontal: 14, paddingVertical: 9, borderRadius: radius.pill, borderWidth: 1, borderColor: c.border, backgroundColor: c.surfaceSecondary },
  chipOn: { backgroundColor: c.brandPrimary, borderColor: c.brandPrimary },
  chipNew: { borderStyle: "dashed", borderColor: c.brandPrimary, backgroundColor: "transparent" },
  chipTxt: { color: c.onSurface, fontSize: 14, fontWeight: "600", fontFamily: fonts.body },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md },
  action: { flexDirection: "row", alignItems: "center", gap: 4, paddingVertical: 4 },
  actionTxt: { color: c.brandText, fontSize: 13.5, fontWeight: "600", fontFamily: fonts.body },
  note: { color: c.muted, fontSize: 12.5, lineHeight: 17, fontFamily: fonts.body },
  backdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.45)", justifyContent: "center", padding: spacing.lg },
  box: { backgroundColor: c.surface, borderRadius: radius.lg, padding: spacing.lg, gap: spacing.md, maxWidth: 480, width: "100%", alignSelf: "center" },
  boxTitle: { color: c.onSurface, fontSize: 18, fontFamily: fonts.heading },
}));
