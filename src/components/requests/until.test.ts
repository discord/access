import {describe, expect, it} from 'vitest';

import {requestedUntilId, untilOptionsWithin} from './until';

const LABELS = {
  '43200': '12 Hours',
  '1209600': 'Two Weeks',
  '7776000': '90 Days',
  indefinite: 'Indefinite',
  custom: 'Custom',
};

describe('untilOptionsWithin', () => {
  it('keeps the durations within the limit, plus Custom', () => {
    expect(untilOptionsWithin(LABELS, 1209600)).toEqual([
      '1209600',
      [
        {id: '43200', label: '12 Hours'},
        {id: '1209600', label: 'Two Weeks'},
        {id: 'custom', label: 'Custom'},
      ],
    ]);
  });

  it('offers only Custom when every duration is over the limit', () => {
    expect(untilOptionsWithin(LABELS, 60)).toEqual([undefined, [{id: 'custom', label: 'Custom'}]]);
  });
});

describe('requestedUntilId', () => {
  const created = '2026-01-01T00:00:00Z';

  it('is indefinite without an end', () => {
    expect(requestedUntilId(LABELS, created, null)).toBe('indefinite');
  });

  it('matches a listed duration despite a few seconds of drift', () => {
    expect(requestedUntilId(LABELS, created, '2026-01-15T00:00:03Z')).toBe('1209600');
  });

  it('is custom for an unlisted duration', () => {
    expect(requestedUntilId(LABELS, created, '2026-01-04T00:00:00Z')).toBe('custom');
  });
});
