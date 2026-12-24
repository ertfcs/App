// Web stand-in for react-native-reanimated (see metro.config.js).
// The site only uses entering/exiting fades; on the web they are skipped so
// pages show at once and the ~250 KB animation library is not downloaded.
import { FlatList, Image, ScrollView, Text, View } from "react-native";

type Anim = { [k: string]: (...args: unknown[]) => Anim };
const anim: Anim = new Proxy({} as Anim, { get: () => () => anim });

export const FadeIn = anim;
export const FadeInDown = anim;
export const FadeInUp = anim;
export const FadeOut = anim;
export const FadeOutUp = anim;
export const FadeOutDown = anim;
export const Layout = anim;
export const LinearTransition = anim;

const createAnimatedComponent = <T,>(c: T) => c;
const Animated = { View, Text, ScrollView, Image, FlatList, createAnimatedComponent };
export default Animated;
