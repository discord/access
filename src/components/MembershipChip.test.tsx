import {describe, expect, it, vi} from 'vitest';
import {render, screen} from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import {GroupDetail, OktaUserDetail, OktaUserGroupMemberDetail} from '../api/apiSchemas';

const GROUP = {id: 'group-1', name: 'Engineering', type: 'okta_group', is_managed: true} as GroupDetail;

// The current user owns the group, so they may remove other people's direct access.
const OWNER = {
  id: 'user-owner',
  active_group_ownerships: [{active_group: {id: 'group-1'}}],
} as unknown as OktaUserDetail;

let currentUser: OktaUserDetail = OWNER;
vi.mock('../authentication', () => ({useCurrentUser: () => currentUser}));
vi.mock('react-router-dom', () => ({useNavigate: () => vi.fn()}));

import MembershipChip, {membershipRemovals} from './MembershipChip';

const DIRECT = {
  id: 1,
  is_owner: false,
  created_at: null,
  active_user: {id: 'user-jamie', email: 'jamie@example.com', first_name: 'Jamie', last_name: 'Martinez'},
} as unknown as OktaUserGroupMemberDetail;

function renderChip(member = DIRECT) {
  const handlers = {
    removeRoleGroup: vi.fn(),
    removeDirectAccessAsUser: vi.fn(),
    removeDirectAccessAsGroupManager: vi.fn(),
  };
  render(<MembershipChip okta_user_group_member={member} group={GROUP} {...handlers} />);
  return handlers;
}

function deleteIcon() {
  return screen.getByText('Direct').closest('.MuiChip-root')!.querySelector('.MuiChip-deleteIcon')!;
}

describe('MembershipChip', () => {
  it("asks before removing someone else's direct access", async () => {
    currentUser = OWNER;
    const handlers = renderChip();
    await userEvent.click(deleteIcon());
    expect(handlers.removeDirectAccessAsGroupManager).not.toHaveBeenCalled();
    expect(screen.getByRole('group')).toHaveTextContent("Remove Jamie Martinez's direct membership of Engineering?");

    await userEvent.click(screen.getByRole('button', {name: 'Remove'}));
    expect(handlers.removeDirectAccessAsGroupManager).toHaveBeenCalledOnce();
  });

  it('removes nothing when the question is cancelled', async () => {
    currentUser = OWNER;
    const handlers = renderChip();
    await userEvent.click(deleteIcon());
    await userEvent.click(screen.getByRole('button', {name: 'Cancel'}));
    expect(handlers.removeDirectAccessAsGroupManager).not.toHaveBeenCalled();
  });

  it('leaves removing your own access to its own dialog', async () => {
    currentUser = {id: 'user-jamie'} as OktaUserDetail;
    const handlers = renderChip();
    await userEvent.click(deleteIcon());
    expect(handlers.removeDirectAccessAsUser).toHaveBeenCalledOnce();
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
  });
});

describe('membershipRemovals on an externally managed role', () => {
  const ROLE = {id: 'group-1', name: 'Role-Engineering', type: 'role_group', is_managed: false} as GroupDetail;

  it("lets an owner remove another owner's direct ownership", () => {
    const owner = {...DIRECT, is_owner: true} as OktaUserGroupMemberDetail;
    expect(membershipRemovals(OWNER, owner, ROLE)).toEqual({role: false, ownDirect: false, direct: true});
  });

  it('removes no members, which are managed outside Access', () => {
    expect(membershipRemovals(OWNER, DIRECT, ROLE)).toEqual({role: false, ownDirect: false, direct: false});
  });

  it('removes nothing on other unmanaged groups', () => {
    const owner = {...DIRECT, is_owner: true} as OktaUserGroupMemberDetail;
    const group = {...GROUP, is_managed: false} as GroupDetail;
    expect(membershipRemovals(OWNER, owner, group)).toEqual({role: false, ownDirect: false, direct: false});
  });
});
