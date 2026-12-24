import {OktaUserGroupMemberDetail, GroupDetail, RoleGroupDetail, OktaUserDetail} from '../api/apiSchemas';
import {useNavigate} from 'react-router-dom';
import {useCurrentUser} from '../authentication';
import {canManageGroup, isExternallyManagedRole, isGroupOwner} from '../authorization';
import {displayUserName} from '../helpers';
import {ConfirmPopover, useConfirmPopover} from './rows/InlineConfirm';
import Chip from '@mui/material/Chip';
import Tooltip from '@mui/material/Tooltip';

export interface MembershipChipProps {
  okta_user_group_member: OktaUserGroupMemberDetail;
  group: GroupDetail;
  removeRoleGroup: (roleGroup: RoleGroupDetail) => void;
  removeDirectAccessAsUser: () => void;
  // Return the request's promise to show its progress and any failure in the confirm.
  removeDirectAccessAsGroupManager: () => Promise<unknown> | void;
}

// Which ways of removing one membership are open to the current user.
export function membershipRemovals(
  currentUser: OktaUserDetail,
  member: OktaUserGroupMemberDetail,
  group: GroupDetail,
): {role: boolean; ownDirect: boolean; direct: boolean} {
  const activeRoleGroup = member.active_role_group_mapping?.active_role_group;
  // Access manages every grant on a managed group, and the owners of an externally managed role.
  const managed = Boolean(group.is_managed) || (Boolean(member.is_owner) && isExternallyManagedRole(group));
  const canManageThisGroup = managed && canManageGroup(currentUser, group);
  if (activeRoleGroup) {
    const canManageUserRoleGroup = activeRoleGroup.id ? isGroupOwner(currentUser, activeRoleGroup.id) : false;
    return {role: canManageThisGroup || canManageUserRoleGroup, ownDirect: false, direct: false};
  }
  const own = managed && currentUser.id === member.active_user?.id;
  return {role: false, ownDirect: own, direct: !own && canManageThisGroup};
}

export function removeDirectAccessMessage(member: OktaUserGroupMemberDetail, group: GroupDetail) {
  return (
    <>
      Remove <b>{displayUserName(member.active_user)}</b>&apos;s direct {member.is_owner ? 'ownership' : 'membership'}{' '}
      of <b>{group.name}</b>?
    </>
  );
}

export default function MembershipChip({
  okta_user_group_member,
  group,
  removeRoleGroup,
  removeDirectAccessAsUser,
  removeDirectAccessAsGroupManager,
}: MembershipChipProps) {
  const navigate = useNavigate();
  const currentUser = useCurrentUser();
  const confirm = useConfirmPopover();
  const activeRoleGroup = okta_user_group_member.active_role_group_mapping?.active_role_group;
  const ending_date = okta_user_group_member.ended_at ?? 'Never';
  const removals = membershipRemovals(currentUser, okta_user_group_member, group);

  const moveTooltip = {modifiers: [{name: 'offset', options: {offset: [0, -10]}}]};

  return activeRoleGroup ? (
    <Tooltip
      title={ending_date}
      placement="right"
      slotProps={{
        popper: moveTooltip,
      }}>
      <Chip
        label={activeRoleGroup.name}
        variant="outlined"
        color="primary"
        onClick={() => void navigate(`/roles/${activeRoleGroup.name}`)}
        onDelete={
          removals.role
            ? () => {
                // `active_role_group` is the slim `RoleGroupMembershipRef`; the
                // parent's handler only reads id/name, which the ref carries.
                removeRoleGroup(activeRoleGroup as unknown as RoleGroupDetail);
              }
            : undefined
        }
      />
    </Tooltip>
  ) : (
    <>
      <Tooltip
        title={ending_date}
        placement="right"
        slotProps={{
          popper: moveTooltip,
        }}>
        <Chip
          label="Direct"
          color="primary"
          onDelete={
            removals.ownDirect
              ? () => {
                  removeDirectAccessAsUser();
                }
              : removals.direct
                ? confirm.open
                : undefined
          }
        />
      </Tooltip>
      <ConfirmPopover
        anchorEl={confirm.anchorEl}
        onClose={confirm.close}
        message={removeDirectAccessMessage(okta_user_group_member, group)}
        onConfirm={removeDirectAccessAsGroupManager}
      />
    </>
  );
}
