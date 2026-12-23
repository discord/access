import {OktaUserDetail, AppGroupDetail, AppRequestDetail, DeletionRequestDetail, GroupDetail} from './api/apiSchemas';
import {appName} from './config/accessConfig';

export function isGroupOwner(currentUser: OktaUserDetail, groupId: string): boolean {
  const found = (currentUser.active_group_ownerships ?? []).find((ownership) => {
    return ownership.active_group?.id == groupId;
  });
  return found != null;
}

export function isAppOwnerGroupOwner(currentUser: OktaUserDetail, appId: string): boolean {
  const found = (currentUser.active_group_ownerships ?? []).find((ownership) => {
    if (ownership.active_group?.type == 'app_group') {
      const appGroup = ownership.active_group as AppGroupDetail;
      return appGroup.is_owner && appGroup.app?.id == appId;
    }
    return false;
  });
  return found != null;
}

export const ACCESS_APP_RESERVED_NAME = appName;

export function isAccessAdmin(currentUser: OktaUserDetail): boolean {
  const found = (currentUser.active_group_memberships ?? []).find((membership) => {
    if (membership.active_group?.type == 'app_group') {
      const appGroup = membership.active_group as AppGroupDetail;
      return appGroup.is_owner && appGroup.app?.name == ACCESS_APP_RESERVED_NAME;
    }
    return false;
  });
  return found != null;
}

// Helper combining all three methods above
export function canManageGroup(currentUser: OktaUserDetail, group: GroupDetail | undefined) {
  return (
    isAccessAdmin(currentUser) ||
    isGroupOwner(currentUser, group?.id ?? '') ||
    (group?.type == 'app_group' && isAppOwnerGroupOwner(currentUser, (group as AppGroupDetail).app?.id ?? ''))
  );
}

/**
 * Whether the group is a role whose membership is managed outside Access. Access manages only who
 * owns such a role; mirrors `OktaGroup.is_externally_managed_role` on the backend.
 */
export function isExternallyManagedRole(group: GroupDetail | undefined): boolean {
  return group?.is_managed === false && group?.type === 'role_group';
}

/** Whether Access manages who owns the group: every managed group, and an externally managed role. */
export function managesOwnership(group: GroupDetail | undefined): boolean {
  return group?.is_managed === true || isExternallyManagedRole(group);
}

/** Whether the user may add or remove the group's owners. */
export function canManageGroupOwnership(currentUser: OktaUserDetail, group: GroupDetail | undefined): boolean {
  return managesOwnership(group) && canManageGroup(currentUser, group);
}

/** Whether the user may approve an app request: Access admins may, except their own. */
export function canApproveAppRequest(currentUser: OktaUserDetail, appRequest: AppRequestDetail): boolean {
  return isAccessAdmin(currentUser) && appRequest.requester?.id != currentUser.id;
}

/**
 * Whether the user may approve a deletion request: anyone who could delete its target directly
 * (an owner of the group, an owner of its app, or an Access admin for a group; an owner of the app
 * or an Access admin for an app), except the requester.
 */
export function canApproveDeletionRequest(
  currentUser: OktaUserDetail,
  deletionRequest: DeletionRequestDetail,
): boolean {
  if (deletionRequest.requester?.id == currentUser.id) {
    return false;
  }
  if (isAccessAdmin(currentUser)) {
    return true;
  }
  const group = deletionRequest.group;
  if (group != null) {
    return (
      isGroupOwner(currentUser, group.id) ||
      (group.type == 'app_group' && isAppOwnerGroupOwner(currentUser, group.app_id ?? ''))
    );
  }
  return isAppOwnerGroupOwner(currentUser, deletionRequest.app?.id ?? '');
}
