import {describe, it, expect, vi, beforeEach} from 'vitest';
import {act, render, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import {ThemeProvider, createTheme} from '@mui/material/styles';
import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {OktaUserGroupMemberDetail} from '../../api/apiSchemas';

// The dialog renders relative timestamps; the app extends dayjs where it first
// needs this, which this module graph does not reach.
dayjs.extend(RelativeTime);

// The row grid reads `palette.highlight.*`, which the app's theme adds. Only
// the key names matter here, not the app's colours, so this supplies the shape
// rather than mirroring `App.tsx` -- a section the grid starts reading that is
// missing here fails loudly instead of silently rendering differently.
const base = createTheme();
const theme = createTheme(base, {
  palette: {
    highlight: {
      success: base.palette.augmentColor({color: {main: '#00ff00'}, name: 'success'}),
      warning: base.palette.augmentColor({color: {main: '#ffff00'}, name: 'warning'}),
      danger: base.palette.augmentColor({color: {main: '#ff0000'}, name: 'danger'}),
      info: base.palette.augmentColor({color: {main: '#cccccc'}, name: 'info'}),
    },
  },
});

// What the stand-in reader reports, so a test can walk the states a selection
// change moves through: in flight, then resolved.
let reported: {blocked: boolean; timeLimit: number | null; reasonRequired?: boolean} = {
  blocked: false,
  timeLimit: null,
};

// Whether the dialog is laid out for a narrow screen.
let narrow = false;
vi.mock('@mui/material/useMediaQuery', () => ({default: () => narrow}));

const mutate = vi.fn();
// The dialog's `onSettled`, so a test can answer a renewal the way the API would.
let settle: (data: unknown, error: unknown) => void = () => {};

vi.mock('react-router-dom', () => ({useNavigate: () => vi.fn()}));

vi.mock('../../constraints', () => ({
  timeLimitLabel: (seconds: number) => `${seconds / 86400} days`,
  useConstraintsForGroups: () => ({
    pending: reported.blocked,
    error: null,
    blocked: reported.blocked,
    timeLimit: () => reported.timeLimit,
    isReasonRequired: () => reported.reasonRequired ?? false,
    isSelfAddDisallowed: () => false,
    forGroup: () => ({timeLimit: () => null, isReasonRequired: () => false, isSelfAddDisallowed: () => false}),
  }),
}));

vi.mock('../../api/apiComponents', () => ({
  useGroupMembersByIdPut: (options: {onSettled: typeof settle}) => {
    settle = options.onSettled;
    return {mutate};
  },
}));

import BulkRenewal from './BulkRenewal';

const ROW = {
  id: 'membership-000000001',
  is_owner: false,
  active_user: {id: 'user-000000000001', email: 'dana@example.com', display_name: 'Dana Reyes'},
  user: {id: 'user-000000000001', email: 'dana@example.com', display_name: 'Dana Reyes'},
  active_group: {id: 'group-00000000001', name: 'Zendesk-Admin', type: 'okta_group'},
  group: {id: 'group-00000000001', name: 'Zendesk-Admin', type: 'okta_group'},
  ended_at: '2026-12-01T00:00:00Z',
} as unknown as OktaUserGroupMemberDetail;

beforeEach(() => {
  reported = {blocked: false, timeLimit: null};
  narrow = false;
  mutate.mockReset();
});

async function openDialog() {
  const view = render(
    <ThemeProvider theme={theme}>
      <BulkRenewal rows={[ROW]} />
    </ThemeProvider>,
  );
  await userEvent.click(await screen.findByRole('button', {name: 'Bulk Review'}));
  return view;
}

// The duration control's label is not associated with its input, and the row
// grid contributes a combobox of its own, so it is reached through the form
// control the label sits in.
const durationSelect = (): HTMLElement => {
  const label = Array.from(document.querySelectorAll('label')).find((l) => l.textContent === 'For how long?');
  const control = label?.closest('.MuiFormControl-root')?.querySelector('[role="combobox"]');
  if (!control) throw new Error('duration select not found');
  return control as HTMLElement;
};

const durationOptions = async () => {
  await userEvent.click(durationSelect());
  const options = screen.getAllByRole('option').map((o) => o.textContent);
  await userEvent.keyboard('{Escape}');
  return options;
};

// The narrowed duration list has to widen again when the selection stops being
// constrained. Both states report a null limit -- in flight it is null because
// the reader fails closed, and afterwards because nothing constrains the rows --
// so the limit alone cannot distinguish them.
describe('a selection that stops being constrained', () => {
  it('offers the full duration list again', async () => {
    reported = {blocked: false, timeLimit: 86400};
    const {rerender} = await openDialog();
    expect(await durationOptions()).not.toContain('Indefinite');

    // The new selection's answer is in flight: still narrowed, since widening
    // on an unknown answer would make a forbidden duration briefly clickable.
    reported = {blocked: true, timeLimit: null};
    rerender(
      <ThemeProvider theme={theme}>
        <BulkRenewal rows={[ROW]} />
      </ThemeProvider>,
    );
    expect(await durationOptions()).not.toContain('Indefinite');

    // Answered, and nothing constrains these rows.
    reported = {blocked: false, timeLimit: null};
    rerender(
      <ThemeProvider theme={theme}>
        <BulkRenewal rows={[ROW]} />
      </ThemeProvider>,
    );
    await waitFor(async () => expect(await durationOptions()).toContain('Indefinite'));
  });
});

describe('on a narrow screen', () => {
  it('shows each row with its own Yes and No, and holds the constraints the grid does', async () => {
    narrow = true;
    reported = {blocked: false, timeLimit: 30 * 86400, reasonRequired: true};
    await openDialog();

    expect(screen.queryByRole('grid')).not.toBeInTheDocument();
    expect(screen.getByText('Access to one or more selected groups is limited to 30 days.')).toBeInTheDocument();
    const details = screen.getByRole('button', {name: /Reason required/});
    expect(details).toHaveAttribute('aria-expanded', 'true');
    expect(await durationOptions()).not.toContain('Indefinite');

    const rows = within(screen.getByRole('list', {name: 'access to review'}));
    await userEvent.click(rows.getByRole('button', {name: 'yes'}));
    expect(screen.getByText('Selected for renewal: 1')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', {name: 'Submit'}));
    expect(mutate).not.toHaveBeenCalled();

    await userEvent.type(screen.getByRole('textbox', {name: /Why\?/}), 'Still on call');
    await userEvent.click(screen.getByRole('button', {name: 'Submit'}));
    await waitFor(() => expect(mutate).toHaveBeenCalledTimes(1));
    expect(mutate).toHaveBeenCalledWith({
      body: {
        members_to_add: ['user-000000000001'],
        members_should_expire: [],
        members_to_remove: [],
        owners_to_add: [],
        owners_should_expire: [],
        owners_to_remove: [],
        users_added_ending_at: expect.any(String) as string,
        created_reason: 'Still on call',
      },
      pathParams: {groupId: 'group-00000000001'},
    });
  });

  it("labels each row's Yes and No with whose access it is and to what", async () => {
    narrow = true;
    await openDialog();
    expect(screen.getByRole('group', {name: "Renew Dana Reyes's membership of Zendesk-Admin?"})).toBeInTheDocument();
  });

  it('keeps the details folded while a lookup is in flight, though the reason fails closed until it answers', async () => {
    narrow = true;
    reported = {blocked: true, timeLimit: null, reasonRequired: true};
    const {rerender} = await openDialog();
    const details = screen.getByRole('button', {name: /^Renew/});
    expect(details).toHaveAttribute('aria-expanded', 'false');
    expect(details).toHaveTextContent('No reason given');

    // Answered: these rows need no reason.
    reported = {blocked: false, timeLimit: null, reasonRequired: false};
    rerender(
      <ThemeProvider theme={theme}>
        <BulkRenewal rows={[ROW]} />
      </ThemeProvider>,
    );
    expect(screen.getByRole('button', {name: /^Renew/})).toHaveAttribute('aria-expanded', 'false');
  });

  it('says why a renewal failed just above Submit, outside the rows that scroll', async () => {
    narrow = true;
    await openDialog();
    await userEvent.click(screen.getByRole('button', {name: 'yes'}));
    await userEvent.click(screen.getByRole('button', {name: 'Submit'}));
    await waitFor(() => expect(mutate).toHaveBeenCalledTimes(1));
    act(() => settle(undefined, {status: 'unknown', payload: 'Okta is unavailable'}));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Okta is unavailable');
    expect(alert.closest('.MuiDialogContent-root')).toBeNull();
    const submit = screen.getByRole('button', {name: 'Submit'});
    expect(alert.compareDocumentPosition(submit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
