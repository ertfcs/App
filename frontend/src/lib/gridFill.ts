/**
 * Items for a FlatList with several columns, plus empty slots that complete the last row: with flex: 1 a card
 * left alone on the last row would otherwise stretch across the whole row.
 */
export function fillRows<T>(items: T[], cols: number): (T | null)[] {
  const missing = cols > 1 ? (cols - (items.length % cols)) % cols : 0;
  return missing ? [...items, ...Array<null>(missing).fill(null)] : items;
}
