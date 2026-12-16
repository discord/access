import {describe, expect, it, vi} from 'vitest';
import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';
import {Theme} from '@mui/material/styles';

import {endingPhrase, ExpiringPhrase} from '../Ending';
import {StatusFilterChips} from '../StatusFilter';
import {expiringTint, requestStatusTint, tintBackground} from './tints';

dayjs.extend(RelativeTime);

const inDays = (days: number) => dayjs().add(days, 'day').toISOString();

describe('requestStatusTint', () => {
  it('colours resolved requests and leaves pending ones plain', () => {
    expect(requestStatusTint('APPROVED')).toBe('success');
    expect(requestStatusTint('REJECTED')).toBe('danger');
    expect(requestStatusTint('PENDING')).toBeNull();
  });
});

describe('expiringTint', () => {
  it('marks ended access red, even if it was reviewed', () => {
    expect(expiringTint(inDays(-1), false)).toBe('danger');
    expect(expiringTint(inDays(-1), true)).toBe('danger');
  });

  it('greys out access reviewed and left to end', () => {
    expect(expiringTint(inDays(3), true)).toBe('info');
  });

  it('marks access ending within a week yellow', () => {
    expect(expiringTint(inDays(3), false)).toBe('warning');
    expect(expiringTint(inDays(10), false)).toBeNull();
  });
});

describe('tintBackground', () => {
  it("gives a table row the tint's highlight colour, and none without one", () => {
    const theme = {palette: {highlight: {danger: {main: 'rgb(255, 0, 0)'}}}} as unknown as Theme;
    expect(tintBackground('danger')(theme)).toBe('rgb(255, 0, 0)');
    expect(tintBackground(null)(theme)).toBeNull();
  });
});

describe('endingPhrase', () => {
  it('reads within a sentence', () => {
    expect(endingPhrase(null)).toBe('never ends');
    expect(endingPhrase(inDays(4))).toBe('ends in 4 days');
    expect(endingPhrase(inDays(-2))).toBe('ended 2 days ago');
  });
});

describe('ExpiringPhrase', () => {
  it('keeps the end date of access reviewed and left to end', () => {
    const {container} = render(<ExpiringPhrase endedAt={inDays(4)} reviewed />);
    expect(container).toHaveTextContent(/^ends in 4 days · reviewed, not renewed$/);
  });

  it('says only when access not yet reviewed ends', () => {
    const {container} = render(<ExpiringPhrase endedAt={inDays(4)} reviewed={false} />);
    expect(container).toHaveTextContent(/^ends in 4 days$/);
  });
});

describe('StatusFilterChips', () => {
  it('marks the current status and reports a new pick', async () => {
    const onChange = vi.fn();
    render(<StatusFilterChips value="PENDING" onChange={onChange} />);
    expect(screen.getByRole('button', {name: 'Pending'})).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', {name: 'All'})).toHaveAttribute('aria-pressed', 'false');
    await userEvent.click(screen.getByRole('button', {name: 'Approved'}));
    expect(onChange).toHaveBeenCalledWith('APPROVED');
  });
});
