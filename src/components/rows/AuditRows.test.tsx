import {describe, expect, it, vi} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import dayjs from 'dayjs';

import {AuditDetails, AuditSort, auditDate, auditSpan, auditTint, hasEnded} from './AuditRows';

describe('audit row helpers', () => {
  it('tints like the audit tables: green while access lasts, red once ended', () => {
    expect(auditTint(null)).toBe('success');
    expect(auditTint(dayjs().add(1, 'day').toISOString())).toBe('success');
    expect(auditTint(dayjs().subtract(1, 'day').toISOString())).toBe('danger');
    expect(hasEnded(null)).toBe(false);
    expect(hasEnded(dayjs().subtract(1, 'minute').toISOString())).toBe(true);
  });

  it('spans from the start to the end, or to no end', () => {
    const start = dayjs().subtract(2, 'month').toISOString();
    expect(auditSpan(start, null)).toBe('2 months ago → no end');
    expect(auditSpan(start, dayjs().add(21, 'day').toISOString())).toBe('2 months ago → in 21 days');
  });

  it('writes dates out in full with how far away they are', () => {
    expect(auditDate(null)).toBe('Never');
    expect(auditDate('2026-09-18T12:00:00Z')).toMatch(/^Sep 18, 2026 \(.+\)$/);
  });

  it('lays details out as a description list', () => {
    render(
      <AuditDetails
        details={[
          ['Added by', 'Priya Natarajan'],
          ['Justification', 'On call'],
        ]}
      />,
    );
    const terms = screen.getAllByRole('term').map((term) => term.textContent);
    expect(terms).toEqual(['Added by', 'Justification']);
    expect(screen.getAllByRole('definition')[1]).toHaveTextContent('On call');
  });
});

describe('AuditSort', () => {
  it('sorts by the order picked from the menu', async () => {
    const onChange = vi.fn();
    render(<AuditSort orderBy="created_at" orderDirection="desc" nameLabel="Email" onChange={onChange} />);
    await userEvent.click(screen.getByRole('combobox', {name: 'Sort'}));
    await userEvent.click(within(screen.getByRole('listbox')).getByRole('option', {name: 'Email A–Z'}));
    expect(onChange).toHaveBeenCalledWith('moniker', 'asc');
  });
});
