import dayjs from 'dayjs';

import {Theme} from '@mui/material/styles';

import {RowTint} from './AccessRow';

/**
 * A table row's background for a tint, as its `sx` `bgcolor`: the colour an `AccessRow` with
 * the same tint has.
 *
 * @param tint - the row's tint, or null for none
 * @returns a theme callback giving the colour, or null for none
 */
export function tintBackground(tint: RowTint | null) {
  return (theme: Theme) => (tint == null ? null : theme.palette.highlight[tint].main);
}

// The request tables' row colours: approved green, rejected red, anything else plain.
export function requestStatusTint(status: string | null | undefined): RowTint | null {
  return status == 'APPROVED' ? 'success' : status == 'REJECTED' ? 'danger' : null;
}

// The expiring-access tables' row colours: ended red, reviewed and left to end grey,
// ending within a week yellow.
export function expiringTint(
  endedAt: string | null | undefined,
  shouldExpire: boolean | null | undefined,
): RowTint | null {
  const now = dayjs();
  if (dayjs(endedAt).isBefore(now)) return 'danger';
  if (shouldExpire) return 'info';
  if (dayjs(endedAt).isAfter(now) && dayjs(endedAt).isBefore(now.add(7, 'day'))) return 'warning';
  return null;
}
