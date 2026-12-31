// Web stand-in for react-native-keyboard-controller (see metro.config.js): the
// browser handles the on-screen keyboard itself.
import type { PropsWithChildren } from "react";
import { ScrollView, type ScrollViewProps } from "react-native";
export const KeyboardProvider = ({ children }: PropsWithChildren) => <>{children}</>;
export const KeyboardAwareScrollView = ({ bottomOffset: _b, ...props }: ScrollViewProps & { bottomOffset?: number }) => (
  <ScrollView keyboardShouldPersistTaps="handled" {...props} />
);
