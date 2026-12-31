import React, { useEffect } from "react";
import { Stack, router, usePathname } from "expo-router";

import { useAuth } from "@/src/lib/auth";

// Pages the marketing account may open; any other admin page sends it back to its dashboard.
// The server refuses the marketing account on every other admin endpoint as well.
const MARKETING_PAGES = ["/admin", "/admin/login", "/admin/crescita", "/admin/marketing", "/admin/google-business", "/admin/reels"];

export default function AdminLayout() {
  const { role, loading } = useAuth();
  const path = usePathname();

  useEffect(() => {
    if (loading || role !== "marketing") return;
    const clean = (path || "").replace(/\/+$/, "") || "/admin";
    if (!MARKETING_PAGES.includes(clean)) router.replace("/admin");
  }, [role, loading, path]);

  return <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: "#FAF8F5" } }} />;
}
