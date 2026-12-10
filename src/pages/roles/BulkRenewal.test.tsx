import {beforeEach, describe, expect, it, vi} from 'vitest';
import {render, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import {ThemeProvider, createTheme} from '@mui/material/styles';
import dayjs from 'dayjs';
import RelativeTime from 'dayjs/plugin/relativeTime';

import {RoleGroupMapDetail} from '../../api/apiSchemas';

// The rows render relative end dates; the app extends dayjs where it first needs this.
dayjs.extend(RelativeTime);

// The rows read `palette.highlight.*`, which the app's theme adds.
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

// Laid out for a narrow screen throughout.
vi.mock('@mui/material/useMediaQuery', () => ({default: () => true}));

vi.mock('react-router-dom', () => ({useNavigate: () => vi.fn()}));

const mutate = vi.fn();
vi.mock('../../api/apiComponents', () => ({useRoleMembersByIdPut: () => ({mutate})}));

// The person reviewing is a member of Role-SRE, and an Access admin when a test says so.
const reviewer = vi.hoisted(() => ({admin: false}));
vi.mock('../../authorization', () => ({isAccessAdmin: () => reviewer.admin}));
vi.mock('../../authentication', () => ({
  useCurrentUser: () => ({
    id: 'user-reviewer',
    active_group_memberships: [{active_group: {id: 'role-sre', name: 'Role-SRE', type: 'role_group'}}],
  }),
}));

// Every group here keeps a member of a role from adding the role as a member, and needs no reason.
vi.mock('../../constraints', () => ({
  timeLimitLabel: (seconds: number) => `${seconds / 86400} days`,
  useConstraintsForGroups: () => ({
    pending: false,
    error: null,
    blocked: false,
    timeLimit: () => null,
    isReasonRequired: () => false,
    isSelfAddDisallowed: () => false,
    forGroup: () => ({
      timeLimit: () => null,
      isReasonRequired: () => false,
      isSelfAddDisallowed: (isOwner: boolean) => !isOwner,
    }),
  }),
}));

import BulkRenewal from './BulkRenewal';

const ROW = {
  id: 7,
  is_owner: false,
  should_expire: false,
  created_at: '2026-06-01T00:00:00Z',
  ended_at: dayjs().add(10, 'day').toISOString(),
  role_group: {id: 'role-sre', name: 'Role-SRE', type: 'role_group'},
  group: {id: 'group-vault', name: 'Vault-Readers', type: 'okta_group'},
} as unknown as RoleGroupMapDetail;

beforeEach(() => {
  reviewer.admin = false;
  mutate.mockReset();
});

async function openDialog() {
  render(
    <ThemeProvider theme={theme}>
      <BulkRenewal rows={[ROW]} />
    </ThemeProvider>,
  );
  await userEvent.click(await screen.findByRole('button', {name: 'Bulk Review'}));
}

const renewRow = () => screen.getByRole('group', {name: "Renew Role-SRE's membership of Vault-Readers?"});

describe('the role Bulk Renewal on a narrow screen', () => {
  it("keeps a member of the role from answering for a group that won't let them add the role", async () => {
    await openDialog();
    expect(within(renewRow()).getByRole('button', {name: 'yes'})).toBeDisabled();
    expect(within(renewRow()).getByRole('button', {name: 'no'})).toBeDisabled();
    expect(screen.getByText(/some roles may not be renewed since you are both a member of the role/)).toBeVisible();
  });

  it('makes an admin in the role confirm the override, with the warning just above Submit', async () => {
    reviewer.admin = true;
    await openDialog();
    await userEvent.click(within(renewRow()).getByRole('button', {name: 'yes'}));
    await userEvent.click(screen.getByRole('button', {name: 'Submit'}));

    const warning = await screen.findByRole('alert');
    expect(warning).toHaveTextContent(
      "you would normally be blocked from renewing Role-SRE's membership to Vault-Readers",
    );
    // Outside the rows, which scroll, and before the footer, so it shows wherever the rows are.
    expect(warning.closest('.MuiDialogContent-root')).toBeNull();
    const submit = screen.getByRole('button', {name: 'Submit'});
    expect(warning.compareDocumentPosition(submit) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(mutate).not.toHaveBeenCalled();

    await userEvent.click(submit);
    await waitFor(() => expect(mutate).toHaveBeenCalledTimes(1));
    expect(mutate).toHaveBeenCalledWith({
      body: {
        groups_to_add: ['group-vault'],
        groups_should_expire: [],
        groups_to_remove: [],
        owner_groups_to_add: [],
        owner_groups_should_expire: [],
        owner_groups_to_remove: [],
        groups_added_ending_at: expect.any(String) as string,
        created_reason: '',
      },
      pathParams: {roleId: 'role-sre'},
    });
  });
});
