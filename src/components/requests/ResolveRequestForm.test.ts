import dayjs from 'dayjs';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';

import {resolveRequestBody} from './ResolveRequestForm';

describe('resolveRequestBody', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-03-01T12:00:00Z'));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('sends no end date for indefinite access', () => {
    expect(resolveRequestBody({until: 'indefinite', reason: 'On call'}, true)).toEqual({
      approved: true,
      reason: 'On call',
    });
  });

  it('counts a preset duration from now', () => {
    expect(resolveRequestBody({until: String(30 * 86400), reason: 'Quarter'}, true)).toEqual({
      approved: true,
      reason: 'Quarter',
      ending_at: '2026-03-31T12:00:00.000Z',
    });
  });

  it('sends the picked date for a custom duration', () => {
    const customUntil = dayjs('2026-04-15T09:30:00Z') as unknown as string;
    expect(resolveRequestBody({until: 'custom', customUntil}, true)).toEqual({
      approved: true,
      reason: '',
      ending_at: '2026-04-15T09:30:00.000Z',
    });
  });

  it('sends a rejection with its reason', () => {
    expect(resolveRequestBody({until: 'indefinite', reason: 'Use the viewer group'}, false)).toEqual({
      approved: false,
      reason: 'Use the viewer group',
    });
  });
});
