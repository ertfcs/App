import React, { useCallback, useEffect, useRef, useState } from "react";
import { LayoutChangeEvent, Platform, Pressable, Text, View } from "react-native";

import { Header } from "@/src/components/Header";
import { Icon } from "@/src/components/Icon";
import { makeStyles, useTheme } from "@/src/theme";
import { fonts, radius, spacing } from "@/src/lib/typography";
import { storage } from "@/src/utils/storage";

// "Schiva gli scogli": arcade di riflessi. La barchetta si muove in basso,
// gli scogli cadono sempre più veloci, i limoni danno punti bonus.

type Kind = "rock" | "lemon";
type Obj = { id: number; x: number; y: number; vy: number; kind: Kind };
type Phase = "ready" | "playing" | "over";

const BEST_KEY = "game.dodge.best";
const PLAYER_SIZE = 44;
const PLAYER_BOTTOM = 24;
const OBJ_SIZE = 36;
const HIT_RADIUS = (PLAYER_SIZE + OBJ_SIZE) / 2 - 12; // un po' di tolleranza
const KEY_SPEED = 420; // px/s con frecce o pulsanti

export default function GameScreen() {
  const s = useStyles();
  const { colors } = useTheme();

  const [size, setSize] = useState({ w: 0, h: 0 });
  const [phase, setPhase] = useState<Phase>("ready");
  const [best, setBest] = useState(0);
  const [, setFrame] = useState(0); // forza il re-render a ogni frame

  const playerX = useRef(0);
  const objs = useRef<Obj[]>([]);
  const score = useRef(0);
  const lemons = useRef(0);
  const elapsed = useRef(0);
  const spawnIn = useRef(0);
  const nextId = useRef(1);
  const dir = useRef(0); // -1 sinistra, 1 destra (tastiera / pulsanti)
  const raf = useRef<number | null>(null);
  const last = useRef(0);
  const sizeRef = useRef(size);
  sizeRef.current = size;

  useEffect(() => {
    storage.getItem<number>(BEST_KEY, 0).then((v) => setBest(Number(v) || 0));
  }, []);

  const onLayout = (e: LayoutChangeEvent) => {
    const { width, height } = e.nativeEvent.layout;
    setSize({ w: width, h: height });
    if (!playerX.current) playerX.current = width / 2;
  };

  const clampX = (x: number) => {
    const half = PLAYER_SIZE / 2;
    return Math.max(half, Math.min(sizeRef.current.w - half, x));
  };

  const endGame = useCallback(() => {
    if (raf.current != null) cancelAnimationFrame(raf.current);
    raf.current = null;
    dir.current = 0;
    setPhase("over");
    const final = Math.floor(score.current);
    setBest((b) => {
      if (final > b) {
        storage.setItem(BEST_KEY, final);
        return final;
      }
      return b;
    });
  }, []);

  const tick = useCallback(
    (now: number) => {
      const dt = Math.min(0.05, (now - last.current) / 1000);
      last.current = now;
      const { w, h } = sizeRef.current;

      elapsed.current += dt;
      const t = elapsed.current;
      // Difficoltà: velocità e frequenza crescono col tempo.
      const baseSpeed = 180 + t * 9;
      const spawnEvery = Math.max(0.22, 0.85 - t * 0.012);

      if (dir.current) playerX.current = clampX(playerX.current + dir.current * KEY_SPEED * dt);

      spawnIn.current -= dt;
      if (spawnIn.current <= 0) {
        spawnIn.current = spawnEvery;
        const kind: Kind = Math.random() < 0.15 ? "lemon" : "rock";
        objs.current.push({
          id: nextId.current++,
          kind,
          x: OBJ_SIZE / 2 + Math.random() * (w - OBJ_SIZE),
          y: -OBJ_SIZE,
          vy: baseSpeed * (0.8 + Math.random() * 0.5),
        });
      }

      const py = h - PLAYER_BOTTOM - PLAYER_SIZE / 2;
      const px = playerX.current;
      const kept: Obj[] = [];
      for (const o of objs.current) {
        o.y += o.vy * dt;
        const dx = o.x - px;
        const dy = o.y - py;
        if (dx * dx + dy * dy < HIT_RADIUS * HIT_RADIUS) {
          if (o.kind === "rock") {
            endGame();
            setFrame((f) => f + 1);
            return;
          }
          lemons.current += 1;
          score.current += 50;
          continue;
        }
        if (o.y < h + OBJ_SIZE) kept.push(o);
      }
      objs.current = kept;
      score.current += dt * 10;

      setFrame((f) => f + 1);
      raf.current = requestAnimationFrame(tick);
    },
    [endGame],
  );

  const start = () => {
    objs.current = [];
    score.current = 0;
    lemons.current = 0;
    elapsed.current = 0;
    spawnIn.current = 0.6;
    playerX.current = sizeRef.current.w / 2;
    setPhase("playing");
    last.current = performance.now();
    raf.current = requestAnimationFrame(tick);
  };

  useEffect(() => () => {
    if (raf.current != null) cancelAnimationFrame(raf.current);
  }, []);

  // Frecce / A-D da tastiera sul web.
  useEffect(() => {
    if (Platform.OS !== "web" || typeof window === "undefined") return;
    const down = (e: KeyboardEvent) => {
      if (e.key === "ArrowLeft" || e.key === "a") dir.current = -1;
      else if (e.key === "ArrowRight" || e.key === "d") dir.current = 1;
      else return;
      e.preventDefault();
    };
    const up = (e: KeyboardEvent) => {
      if (["ArrowLeft", "ArrowRight", "a", "d"].includes(e.key)) dir.current = 0;
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, []);

  const followTouch = (x: number) => {
    if (phase === "playing") playerX.current = clampX(x);
  };

  const current = Math.floor(score.current);
  const playerLeft = playerX.current - PLAYER_SIZE / 2;

  return (
    <View style={s.screen}>
      <Header title="Schiva gli scogli" kicker="Gioco" showBack showLang={false} />

      <View style={s.hud}>
        <View style={s.stat}>
          <Text style={s.statLabel}>PUNTI</Text>
          <Text style={s.statValue} testID="game-score">{current}</Text>
        </View>
        <View style={s.stat}>
          <Text style={s.statLabel}>LIMONI</Text>
          <Text style={s.statValue}>🍋 {lemons.current}</Text>
        </View>
        <View style={s.stat}>
          <Text style={s.statLabel}>RECORD</Text>
          <Text style={s.statValue} testID="game-best">{best}</Text>
        </View>
      </View>

      <View style={s.field} onLayout={onLayout} testID="game-field">
        {objs.current.map((o) => (
          <Text
            key={o.id}
            style={[s.obj, { left: o.x - OBJ_SIZE / 2, top: o.y - OBJ_SIZE / 2 }]}
          >
            {o.kind === "rock" ? "🪨" : "🍋"}
          </Text>
        ))}

        {size.w > 0 ? (
          <Text style={[s.player, { left: playerLeft, bottom: PLAYER_BOTTOM }]}>⛵</Text>
        ) : null}

        {/* Area touch: trascina il dito per muovere la barca. */}
        <View
          style={s.touch}
          onStartShouldSetResponder={() => phase === "playing"}
          onMoveShouldSetResponder={() => phase === "playing"}
          onResponderGrant={(e) => followTouch(e.nativeEvent.locationX)}
          onResponderMove={(e) => followTouch(e.nativeEvent.locationX)}
        />

        {phase !== "playing" ? (
          <View style={s.overlay}>
            <View style={s.card}>
              {phase === "ready" ? (
                <>
                  <Text style={s.cardEmoji}>⛵</Text>
                  <Text style={s.cardTitle}>Schiva gli scogli</Text>
                  <Text style={s.cardText}>
                    Trascina il dito (o usa le frecce) per guidare la barca.{"\n"}
                    Evita 🪨 e prendi 🍋 per +50 punti.
                  </Text>
                </>
              ) : (
                <>
                  <Text style={s.cardEmoji}>💥</Text>
                  <Text style={s.cardTitle}>Naufragio!</Text>
                  <Text style={s.cardText}>
                    Punteggio: {current}
                    {current >= best && current > 0 ? "  🏆 Nuovo record!" : `\nRecord: ${best}`}
                  </Text>
                </>
              )}
              <Pressable testID="game-start" style={s.cta} onPress={start}>
                <Icon name={phase === "ready" ? "play" : "restart"} size={22} color={colors.onBrandPrimary} />
                <Text style={s.ctaTxt}>{phase === "ready" ? "Gioca" : "Riprova"}</Text>
              </Pressable>
            </View>
          </View>
        ) : null}
      </View>

      <View style={s.controls}>
        {(["-1", "1"] as const).map((d) => (
          <Pressable
            key={d}
            testID={d === "-1" ? "game-left" : "game-right"}
            style={({ pressed }) => [s.ctrlBtn, pressed && { backgroundColor: colors.borderStrong }]}
            onPressIn={() => (dir.current = Number(d))}
            onPressOut={() => (dir.current = 0)}
          >
            <Icon name={d === "-1" ? "chevron-left" : "chevron-right"} size={34} color={colors.onSurface} />
          </Pressable>
        ))}
      </View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.surface },
  hud: { flexDirection: "row", gap: spacing.sm, paddingHorizontal: spacing.md, paddingBottom: spacing.sm },
  stat: {
    flex: 1,
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: c.border,
    paddingVertical: spacing.sm,
    alignItems: "center",
  },
  statLabel: { color: c.muted, fontSize: 11, fontFamily: fonts.body, fontWeight: "700", letterSpacing: 1 },
  statValue: { color: c.onSurface, fontSize: 20, fontFamily: fonts.heading, marginTop: 2 },
  field: {
    flex: 1,
    marginHorizontal: spacing.md,
    borderRadius: radius.lg,
    backgroundColor: c.sea,
    overflow: "hidden",
  },
  obj: { position: "absolute", width: OBJ_SIZE, height: OBJ_SIZE, fontSize: 30, lineHeight: OBJ_SIZE, textAlign: "center" },
  player: {
    position: "absolute",
    width: PLAYER_SIZE,
    height: PLAYER_SIZE,
    fontSize: 38,
    lineHeight: PLAYER_SIZE,
    textAlign: "center",
  },
  touch: { position: "absolute", left: 0, top: 0, right: 0, bottom: 0 },
  overlay: {
    position: "absolute",
    left: 0,
    top: 0,
    right: 0,
    bottom: 0,
    alignItems: "center",
    justifyContent: "center",
    padding: spacing.lg,
  },
  card: {
    backgroundColor: c.surfaceSecondary,
    borderRadius: radius.lg,
    padding: spacing.lg,
    alignItems: "center",
    gap: spacing.sm,
    maxWidth: 340,
    width: "100%",
  },
  cardEmoji: { fontSize: 44 },
  cardTitle: { color: c.onSurface, fontSize: 24, fontFamily: fonts.heading },
  cardText: { color: c.onSurfaceSecondary, fontSize: 14, fontFamily: fonts.body, textAlign: "center", lineHeight: 20 },
  cta: {
    marginTop: spacing.sm,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    backgroundColor: c.brandPrimary,
    borderRadius: radius.pill,
    paddingVertical: 12,
    paddingHorizontal: spacing.lg,
  },
  ctaTxt: { color: c.onBrandPrimary, fontSize: 16, fontFamily: fonts.body, fontWeight: "700" },
  controls: {
    flexDirection: "row",
    justifyContent: "space-between",
    padding: spacing.md,
    paddingBottom: spacing.lg,
  },
  ctrlBtn: {
    width: 88,
    height: 64,
    borderRadius: radius.lg,
    backgroundColor: c.surfaceTertiary,
    borderWidth: 1,
    borderColor: c.border,
    alignItems: "center",
    justifyContent: "center",
  },
}));
