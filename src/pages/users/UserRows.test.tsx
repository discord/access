import {describe, expect, it, vi} from 'vitest';
import {render, screen, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {MemoryRouter} from 'react-router-dom';

const server = vi.hoisted(() => ({removeMembers: vi.fn()}));
vi.mock('../../api/apiComponents', () => ({useGroupMembersByIdPut: () => ({mutateAsync: server.removeMembers})}));
// Someone who manages every group, viewing another user's page.
vi.mock('../../authentication', () => ({useCurrentUser: () => ({id: 'manager'})}));
vi.mock('../../authorization', () => ({canManageGroup: () => true, isGroupOwner: () => false}));

import {OktaUserDetail, OktaUserGroupMemberDetail} from '../../api/apiSchemas';
import {UserGroupRows, UserProfileCard, userGroupEntries} from './UserRows';

const USER = {
  id: 'u1',
  email: 'Priya.Natarajan@example.com',
  first_name: 'Priya',
  last_name: 'Natarajan',
  profile: {
    Title: 'Staff Security Engineer',
    Department: 'Security',
    Pronouns: 'she/her',
    'Name Pronunciation': 'PREE-yah',
    Location: null,
  },
  manager: {
    id: 'm1',
    email: 'carmen.liu@example.com',
    first_name: 'Carmen',
    last_name: 'Liu',
    profile: {Title: 'Director'},
  },
} as unknown as OktaUserDetail;

function membership(id: number, name: string): OktaUserGroupMemberDetail {
  return {id, created_at: null, active_group: {id: name, name, type: 'okta_group', is_managed: true}};
}

describe('UserProfileCard', () => {
  it('lists every set profile attribute, with pronouns under the name and the manager last', () => {
    render(
      <MemoryRouter>
        <UserProfileCard user={USER} actions={null} />
      </MemoryRouter>,
    );
    expect(screen.getByRole('heading', {name: 'Priya Natarajan'})).toBeInTheDocument();
    expect(screen.getByText('priya.natarajan@example.com')).toBeInTheDocument();
    expect(screen.getByText('she/her • PREE-yah')).toBeInTheDocument();

    const profile = screen.getByLabelText('Profile');
    const terms = within(profile)
      .getAllByRole('term')
      .map((term) => term.textContent);
    expect(terms).toEqual(['Title', 'Department', 'Reporting to']);
    expect(within(profile).getByRole('link', {name: 'Carmen Liu'})).toHaveAttribute(
      'href',
      '/users/carmen.liu@example.com',
    );
  });
});

describe('userGroupEntries', () => {
  const owned = {b: [membership(1, 'Beta')], a: [membership(2, 'Alpha')]};
  const member = {c: [membership(3, 'Gamma')], a: [membership(4, 'Alpha')]};

  it('puts ownerships before memberships, each by name', () => {
    const entries = userGroupEntries(owned, member, null);
    expect(entries.map((e) => [e.owner, e.memberships[0].active_group?.name])).toEqual([
      [true, 'Alpha'],
      [true, 'Beta'],
      [false, 'Alpha'],
      [false, 'Gamma'],
    ]);
  });

  it('keeps only groups whose name matches the search', () => {
    const entries = userGroupEntries(owned, member, ' alp ');
    expect(entries.map((e) => e.owner)).toEqual([true, false]);
  });
});

describe('UserGroupRows', () => {
  it('removes a direct membership from the expanded row, and says why when that fails', async () => {
    server.removeMembers.mockRejectedValue({status: 'unknown', payload: 'Database unavailable'});
    render(
      <MemoryRouter>
        <UserGroupRows
          user={USER}
          label="groups"
          entries={[{owner: false, memberships: [membership(1, 'Vault-Readers')]}]}
          onRemoveRole={vi.fn()}
          onRemoveOwnDirect={vi.fn()}
        />
      </MemoryRouter>,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', {name: /Vault-Readers/}));
    await user.click(screen.getByRole('button', {name: 'Remove'}));
    await user.click(within(screen.getByRole('group')).getByRole('button', {name: 'Remove'}));

    expect(server.removeMembers).toHaveBeenCalledWith({
      body: {members_to_remove: ['u1'], members_to_add: [], owners_to_remove: [], owners_to_add: []},
      pathParams: {groupId: 'Vault-Readers'},
    });
    expect(await screen.findByRole('alert')).toHaveTextContent('Database unavailable');
    // The question stays, so the removal can be tried again.
    expect(within(screen.getByRole('group')).getByRole('button', {name: 'Remove'})).toBeEnabled();
  });
});
