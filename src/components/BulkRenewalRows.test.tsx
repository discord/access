import * as React from 'react';
import {describe, expect, it} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {FormProvider, useForm} from 'react-hook-form';
import {ThemeProvider, createTheme} from '@mui/material/styles';
import dayjs, {Dayjs} from 'dayjs';

import {
  BulkRenewalRows,
  Renew,
  RenewalDetails,
  renewalRowName,
  renewalStatusTint,
  useRenewalDetails,
} from './BulkRenewalRows';

// Rows read `palette.highlight.*`, which the app's theme adds.
const base = createTheme();
const theme = createTheme(base, {
  palette: {
    highlight: {
      success: base.palette.augmentColor({color: {main: 'rgb(0, 255, 0)'}, name: 'success'}),
      warning: base.palette.augmentColor({color: {main: 'rgb(255, 255, 0)'}, name: 'warning'}),
      danger: base.palette.augmentColor({color: {main: 'rgb(255, 0, 0)'}, name: 'danger'}),
      info: base.palette.augmentColor({color: {main: 'rgb(204, 204, 204)'}, name: 'info'}),
    },
  },
});

function Rows() {
  const [values, setValues] = React.useState<Record<number, Renew>>({});
  return (
    <ThemeProvider theme={theme}>
      <BulkRenewalRows
        items={[
          {
            id: 1,
            name: 'Amanda in Vault-Readers',
            primary: 'Amanda',
            lines: ['Vault-Readers', 'ends in 4 days'],
            tint: 'warning',
          },
          {
            id: 2,
            name: 'Gregory in Vault-Readers',
            primary: 'Gregory',
            lines: ['Vault-Readers'],
            tint: null,
            disabled: true,
          },
        ]}
        value={(id) => values[id] ?? ''}
        onChange={(id, value) => setValues((current) => ({...current, [id]: (value ?? '') as Renew}))}
      />
    </ThemeProvider>
  );
}

function Details({
  reason = '',
  reasonRequired = false,
  until = 'two_weeks',
  customUntil = null,
}: {
  reason?: string;
  reasonRequired?: boolean;
  until?: string;
  customUntil?: Dayjs | null;
}) {
  const methods = useForm({defaultValues: {reason, customUntil}});
  const [open, setOpen] = React.useState(false);
  return (
    <FormProvider {...methods}>
      <RenewalDetails
        until={until}
        duration="Two Weeks"
        reasonRequired={reasonRequired}
        open={open}
        onToggle={() => setOpen((o) => !o)}>
        <input aria-label="Why?" {...methods.register('reason')} />
      </RenewalDetails>
    </FormProvider>
  );
}

describe('renewalStatusTint', () => {
  it('tints rows like the grid, whether or not the row is selected', () => {
    expect(renewalStatusTint('Expired')).toBe('danger');
    expect(renewalStatusTint('Selected-Soon')).toBe('warning');
    expect(renewalStatusTint('Should-Expire')).toBe('info');
    expect(renewalStatusTint('Selected-Later')).toBeNull();
  });
});

describe('BulkRenewalRows', () => {
  it('records Yes or No per row and clears the answer when pressed again', async () => {
    render(<Rows />);
    const row = within(screen.getByRole('group', {name: 'Renew Amanda in Vault-Readers?'}));
    await userEvent.click(row.getByRole('button', {name: 'yes'}));
    expect(row.getByRole('button', {name: 'yes'})).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(row.getByRole('button', {name: 'no'}));
    expect(row.getByRole('button', {name: 'yes'})).toHaveAttribute('aria-pressed', 'false');
    expect(row.getByRole('button', {name: 'no'})).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(row.getByRole('button', {name: 'no'}));
    expect(row.getByRole('button', {name: 'no'})).toHaveAttribute('aria-pressed', 'false');
  });

  it('keeps rows the person may not renew from being answered', () => {
    render(<Rows />);
    const row = within(screen.getByRole('group', {name: 'Renew Gregory in Vault-Readers?'}));
    expect(row.getByRole('button', {name: 'yes'})).toBeDisabled();
    expect(row.getByRole('button', {name: 'no'})).toBeDisabled();
  });
});

describe('RenewalDetails', () => {
  it('sums up the duration and reason, and opens to the fields', async () => {
    render(<Details reason="Quarterly review" />);
    const summary = screen.getByRole('button', {name: /Renew for two weeks/});
    expect(summary).toHaveTextContent('“Quarterly review”');
    expect(summary).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(summary);
    expect(summary).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('textbox', {name: 'Why?'})).toBeVisible();
  });

  it('says when a reason is required and none is given', () => {
    render(<Details reasonRequired until="indefinite" />);
    expect(screen.getByRole('button', {name: /Renew indefinitely/})).toHaveTextContent('Reason required');
  });

  it('names the date picked for a custom end, and asks for one until then', () => {
    const {rerender} = render(<Details until="custom" />);
    expect(screen.getByRole('button', {name: /Renew until a date you pick/})).toBeInTheDocument();
    rerender(<Details key="picked" until="custom" customUntil={dayjs('2027-01-15')} />);
    expect(screen.getByRole('button', {name: /Renew until Jan 15, 2027/})).toBeInTheDocument();
  });
});

describe('renewalRowName', () => {
  it('names whose access, which side and which group', () => {
    expect(renewalRowName('Dana Reyes', 'Member', 'Zendesk-Admin')).toBe("Dana Reyes's membership of Zendesk-Admin");
    expect(renewalRowName('Role-SRE', 'Owner', 'Vault-Readers')).toBe("Role-SRE's ownership of Vault-Readers");
  });
});

function DetailsState({reasonRequired}: {reasonRequired: boolean}) {
  const details = useRenewalDetails(reasonRequired);
  return (
    <button type="button" aria-expanded={details.open} onClick={details.toggle}>
      Details
    </button>
  );
}

describe('useRenewalDetails', () => {
  it('stays closed until a reason is known to be required, then opens', () => {
    const {rerender} = render(<DetailsState reasonRequired={false} />);
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'false');
    rerender(<DetailsState reasonRequired />);
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'true');
  });

  it('stays closed once the person closes it, as later lookups find a reason required again', async () => {
    const {rerender} = render(<DetailsState reasonRequired />);
    await userEvent.click(screen.getByRole('button'));
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'false');
    // A row from another group starts a lookup, which then answers that a reason is required.
    rerender(<DetailsState reasonRequired={false} />);
    rerender(<DetailsState reasonRequired />);
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'false');
  });
});
