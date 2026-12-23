import {afterEach, describe, expect, it} from 'vitest';

import accessConfig, {defaultRequestAccessTime, TWO_WEEKS_ACCESS_TIME} from './accessConfig';

const BUILT = {...accessConfig};

afterEach(() => {
  Object.assign(accessConfig, BUILT);
});

describe('defaultRequestAccessTime', () => {
  it('returns the configured ownership or membership default', () => {
    accessConfig.ACCESS_TIME_LABELS = {'86400': '1 Day', indefinite: 'Indefinite'};
    accessConfig.DEFAULT_ACCESS_TIME = '86400';
    accessConfig.DEFAULT_OWNERSHIP_ACCESS_TIME = 'indefinite';
    expect(defaultRequestAccessTime(false)).toBe('86400');
    expect(defaultRequestAccessTime(true)).toBe('indefinite');
  });

  it('returns two weeks when the offered lengths lack the configured default', () => {
    accessConfig.DEFAULT_ACCESS_TIME = '86400';
    accessConfig.DEFAULT_OWNERSHIP_ACCESS_TIME = '86400';
    const offered = {[TWO_WEEKS_ACCESS_TIME]: 'Two Weeks', indefinite: 'Indefinite'};
    expect(defaultRequestAccessTime(false, offered)).toBe(TWO_WEEKS_ACCESS_TIME);
    expect(defaultRequestAccessTime(true, offered)).toBe(TWO_WEEKS_ACCESS_TIME);
  });
});
