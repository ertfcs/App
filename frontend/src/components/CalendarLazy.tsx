// The calendar library (with lodash, moment, xdate…) is large. These wrappers
// load it only when a calendar is on screen, so pages appear without waiting
// for it. Same props as the real components.
import React, { Suspense, useEffect, useState, type ComponentProps } from "react";
import { View } from "react-native";
import type * as Range from "./DateRangeCalendar";
import type * as Field from "./DateField";
import type { Calendar as RNCalendar } from "react-native-calendars";

export type { DateRange } from "./DateRangeCalendar";

const load = () => import("./calendarImpl");
const RangeCal = React.lazy(() => load().then((m) => ({ default: m.DateRangeCalendar })));
const RangeHintImpl = React.lazy(() => load().then((m) => ({ default: m.RangeHint })));
const DateFieldImpl = React.lazy(() => load().then((m) => ({ default: m.DateField })));
const CalendarImpl = React.lazy(() => load().then((m) => ({ default: m.Calendar })));

// Pages are also drawn on the server at build time, where lazy parts cannot load:
// show the placeholder there and on the first drawing in the browser, then the calendar.
function useMounted() {
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  return mounted;
}

export function DateRangeCalendar(props: ComponentProps<typeof Range.DateRangeCalendar>) {
  const mounted = useMounted();
  if (!mounted) return <View style={{ minHeight: 400 }} />;
  return (
    <Suspense fallback={<View style={{ minHeight: 400 }} />}>
      <RangeCal {...props} />
    </Suspense>
  );
}

export function RangeHint(props: ComponentProps<typeof Range.RangeHint>) {
  const mounted = useMounted();
  if (!mounted) return null;
  return (
    <Suspense fallback={null}>
      <RangeHintImpl {...props} />
    </Suspense>
  );
}

export function DateField(props: ComponentProps<typeof Field.DateField>) {
  const mounted = useMounted();
  if (!mounted) return <View style={{ minHeight: 48 }} />;
  return (
    <Suspense fallback={<View style={{ minHeight: 48 }} />}>
      <DateFieldImpl {...props} />
    </Suspense>
  );
}

export function Calendar(props: ComponentProps<typeof RNCalendar>) {
  const mounted = useMounted();
  if (!mounted) return <View style={{ minHeight: 360 }} />;
  return (
    <Suspense fallback={<View style={{ minHeight: 360 }} />}>
      <CalendarImpl {...props} />
    </Suspense>
  );
}
