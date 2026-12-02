import { Redirect, useLocalSearchParams } from "expo-router";

// Keep the address parameters (e.g. ?lang=de) when opening the home tab.
export default function Index() {
  const params = useLocalSearchParams<{ lang?: string }>();
  return <Redirect href={params.lang ? { pathname: "/(guest)", params: { lang: params.lang } } : "/(guest)"} />;
}
