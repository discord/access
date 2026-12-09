import dayjs from 'dayjs';

export type UntilOption = {id: string; label: string};

export function untilOptions(labels: Record<string, string>): UntilOption[] {
  return Object.entries(labels).map(([id, label]) => ({id, label}));
}

// The labels for fixed durations, without "Indefinite" or "Custom".
export function numericUntilLabels(labels: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(labels).filter(([key]) => !isNaN(Number(key))));
}

// The fixed durations no longer than `timeLimit` seconds, plus "Custom", and
// the longest of those durations.
export function untilOptionsWithin(
  labels: Record<string, string>,
  timeLimit: number,
): [longest: string | undefined, options: UntilOption[]] {
  const numeric = numericUntilLabels(labels);
  const within = Object.fromEntries(
    Object.keys(numeric)
      .filter((key) => Number(key) <= timeLimit)
      .map((key) => [key, numeric[key]]),
  );
  return [Object.keys(within).at(-1), untilOptions({...within, custom: 'Custom'})];
}

// The request's duration in seconds, rounded to absorb the partial seconds
// between creating the request and stamping its end.
export function requestedDuration(createdAt?: string | null, endingAt?: string | null): number | null {
  return endingAt == null ? null : Math.round(dayjs(endingAt).diff(dayjs(createdAt), 'second') / 100) * 100;
}

// Which duration option a request asked for: one of `labels`' ids,
// "indefinite", or "custom" when it matches none of them.
export function requestedUntilId(
  labels: Record<string, string>,
  createdAt?: string | null,
  endingAt?: string | null,
): string {
  const duration = requestedDuration(createdAt, endingAt);
  return duration == null ? 'indefinite' : duration in labels ? duration.toString() : 'custom';
}
