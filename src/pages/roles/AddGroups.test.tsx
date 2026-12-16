import {describe, it, expect, vi, beforeEach} from 'vitest';
import {act, render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import {GroupDetail, OktaUserDetail} from '../../api/apiSchemas';

let phone = true;
vi.mock('@mui/material/useMediaQuery', () => ({default: () => phone}));

const navigate = vi.fn();
vi.mock('react-router-dom', async (importOriginal) => ({
  ...(await importOriginal<typeof import('react-router-dom')>()),
  useNavigate: () => navigate,
}));

// A role owner who isn't an Access admin, so the dialog explains which groups it can add.
vi.mock('../../authorization', () => ({isAccessAdmin: () => false, isGroupOwner: () => true}));

const PAYMENTS = {
  id: 'group-1',
  name: 'Payments-Oncall',
  type: 'okta_group',
  is_managed: true,
  active_group_tags: [
    {active_tag: {id: 'tag-1', name: 'SOX', enabled: true, constraints: {member_time_limit: 30 * 86400}}},
  ],
};
const USER = {
  id: 'user-1',
  active_group_memberships: [],
  active_group_ownerships: [{active_group: PAYMENTS}],
} as unknown as OktaUserDetail;
const ROLE = {id: 'role-1', name: 'Role-Payments', type: 'role_group'} as GroupDetail;

vi.mock('../../authentication', () => ({useCurrentUser: () => USER}));

// The add is held until the test settles it.
type Settle = (data: unknown, error: {status: number; payload: string} | null) => void;
const server = vi.hoisted(() => ({settle: null as Settle | null}));

vi.mock('../../api/apiComponents', () => ({
  useGroups: () => ({data: {items: [PAYMENTS], total: 1}, isLoading: false}),
  useRoleMembersByIdPut: ({onSettled}: {onSettled: Settle}) => ({
    mutate: () => {
      server.settle = onSettled;
    },
  }),
}));

import AddGroups from './AddGroups';

// Opens the dialog and picks Payments-Oncall, whose tag limits membership to 30 days.
async function openAndPickPayments(owner = false) {
  render(<AddGroups currentUser={USER} group={ROLE} owner={owner} />);
  await userEvent.click(screen.getByRole('button', {name: owner ? 'Add Owner Groups' : 'Add Groups'}));
  await userEvent.type(screen.getByRole('combobox', {name: /^Search for/}), 'Pay');
  await userEvent.click(await screen.findByRole('option', {name: /Payments-Oncall/}));
}

// Presses the dialog's submit button and fails the add it sends.
async function failAdd(button: string) {
  await userEvent.click(screen.getByRole('button', {name: button}));
  await vi.waitFor(() => expect(server.settle).not.toBeNull());
  act(() => server.settle!(undefined, {status: 404, payload: 'Group not found'}));
}

// The failed add's message; the info notice is an alert too.
function failure() {
  return screen.getByText('Group not found').closest('[role="alert"]')!;
}

// Where an element sits in the document, to compare the order of the dialog's parts.
function position(element: Element) {
  return Array.from(document.querySelectorAll('*')).indexOf(element);
}

// Expects the elements to sit in the document in the order given.
function expectInOrder(...elements: Element[]) {
  const order = elements.map(position);
  expect(order).toEqual([...order].sort((a, b) => a - b));
}

beforeEach(() => {
  phone = true;
  navigate.mockReset();
  server.settle = null;
});

describe('AddGroups dialog on phones', () => {
  it.each([
    [false, 'Add 1 member group'],
    [true, 'Add 1 owner group'],
  ])('names how the role is added on its Add button (owner: %s)', async (owner, label) => {
    await openAndPickPayments(owner);
    expect(screen.getByRole('button', {name: label})).toHaveAttribute('type', 'submit');
  });

  it('keeps its close button out of the title that names it', async () => {
    render(<AddGroups currentUser={USER} group={ROLE} />);
    await userEvent.click(screen.getByRole('button', {name: 'Add Groups'}));
    const dialog = screen.getByRole('dialog', {name: 'Add Member Groups'});
    const title = document.getElementById(dialog.getAttribute('aria-labelledby')!);
    expect(title).toHaveTextContent('Add Member Groups');
    expect(title).not.toContainElement(within(dialog).getByRole('button', {name: 'Close'}));
  });

  it('keeps its notices below the search and the picked rows', async () => {
    await openAndPickPayments();
    expectInOrder(
      screen.getByRole('combobox', {name: /^Search for/}),
      screen.getByRole('list', {name: 'Member Groups to add'}),
      screen.getByText(/^You can only add groups that you own/),
      screen.getByText('Membership to one or more selected groups is limited to 30 days.'),
      screen.getAllByText('For how long?')[0],
    );
  });

  it('shows a failed add over the buttons, outside the scrolling content', async () => {
    await openAndPickPayments();
    await failAdd('Add 1 member group');
    expect(failure().closest('.MuiDialogContent-root')).toBeNull();
    expectInOrder(
      screen.getByRole('textbox', {name: /^Why\?/}),
      failure(),
      screen.getByRole('button', {name: 'Cancel'}),
    );
    expect(screen.getByRole('button', {name: 'Add 1 member group'})).toBeEnabled();
    expect(navigate).not.toHaveBeenCalled();
  });
});

describe('AddGroups dialog on wide screens', () => {
  it('keeps its notices and a failed add above the fields', async () => {
    phone = false;
    await openAndPickPayments();
    await failAdd('Add');
    expectInOrder(
      screen.getByText(/^You can only add groups that you own/),
      screen.getByText('Membership to one or more selected groups is limited to 30 days.'),
      failure(),
      screen.getAllByText('For how long?')[0],
      screen.getByRole('combobox', {name: /^Search for/}),
    );
  });
});
