import React, { useMemo } from "react";
import { View, Platform } from "react-native";
import QRCode from "qrcode";

/** A QR code drawn with plain views (works on the website and in the app, no extra native module). */
export function QrCode({ value, size = 200 }: { value: string; size?: number }) {
  const rows = useMemo(() => {
    const m = QRCode.create(value, { errorCorrectionLevel: "M" }).modules;
    const out: { y: number; x: number; w: number }[][] = [];
    for (let y = 0; y < m.size; y++) {
      const runs: { y: number; x: number; w: number }[] = [];
      let x = 0;
      while (x < m.size) {
        if (m.get(y, x)) {
          let w = 1;
          while (x + w < m.size && m.get(y, x + w)) w++;
          runs.push({ y, x, w });
          x += w;
        } else x++;
      }
      out.push(runs);
    }
    return { n: m.size, out };
  }, [value]);
  const quiet = 4;
  const cell = size / (rows.n + quiet * 2);
  return (
    <View style={{ width: size, height: size, backgroundColor: "#fff", position: "relative" }} accessibilityLabel="QR code" accessibilityRole="image">
      {rows.out.flat().map((r, i) => (
        <View key={i} style={{ position: "absolute", left: (r.x + quiet) * cell, top: (r.y + quiet) * cell, width: r.w * cell + 0.5, height: cell + 0.5, backgroundColor: "#000" }} />
      ))}
    </View>
  );
}

/** Website only: saves the QR code as a PNG file. */
export async function downloadQrPng(value: string, filename: string) {
  if (Platform.OS !== "web" || typeof document === "undefined") return false;
  const url = await QRCode.toDataURL(value, { errorCorrectionLevel: "M", width: 1024, margin: 4 });
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  return true;
}
