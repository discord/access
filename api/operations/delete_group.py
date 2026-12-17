import asyncio
import logging

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import joinedload, selectin_polymorphic

from api.context import get_request_context
from api.extensions import db
from api.models import (
    App,
    AppGroup,
    OktaGroup,
    OktaGroupTagMap,
    OktaUser,
    OktaUserGroupMember,
    PendingAppGroupDeletion,
    RoleGroup,
    RoleGroupMap,
)
from api.operations._fan_out import defer_or_drain_fan_out
from api.operations._obsolete_requests import (
    pending_access_requests_for_group,
    pending_role_requests_for_group,
    snapshot_obsolete_request_reviewers,
)
from api.operations.reject_access_request import RejectAccessRequest
from api.operations.reject_deletion_request import (
    reject_pending_deletion_requests,
    snapshot_pending_deletion_requests,
)
from api.operations.reject_role_request import RejectRoleRequest
from api.plugins.app_group_lifecycle import (
    AppGroupLifecycleHook,
    get_active_group_members,
    get_app_group_lifecycle_plugin_to_invoke,
    invoke_app_group_lifecycle_hook,
)
from api.schemas import AuditLogSchema, EventType
from api.services import okta


class DeleteGroup:
    def __init__(
        self,
        *,
        group: OktaGroup | str,
        sync_to_okta: bool = True,
        current_user_id: str | None = None,
        deletion_request_id: str | None = None,
    ):
        self.group_id = group if isinstance(group, str) else group.id
        # The deletion request this delete carries out, which its approval resolves.
        self.deletion_request_id = deletion_request_id

        self.sync_to_okta = sync_to_okta

        self.current_user_id = current_user_id

    async def execute(self) -> None:
        group = (
            await db.session.scalars(
                select(OktaGroup)
                .options(selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]), joinedload(AppGroup.app))
                .where(OktaGroup.id == self.group_id)
            )
        ).first()
        assert group is not None

        current_user_id = getattr(
            (
                await db.session.scalars(
                    select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == self.current_user_id)
                )
            ).first(),
            "id",
            None,
        )

        # Create a list of okta asyncio tasks to wait to completion on at the end of this function
        okta_tasks = []

        # Prevent deletion of the Access owner group
        if type(group) is AppGroup and group.is_owner:
            app = (
                await db.session.scalars(select(App).where(App.id == group.app_id).where(App.deleted_at.is_(None)))
            ).first()
            if app is not None and app.name == App.ACCESS_APP_RESERVED_NAME:
                raise ValueError("Access application owner group cannot be deleted")

        # Audit logging
        email = None
        if current_user_id is not None:
            email = getattr(await db.session.get(OktaUser, current_user_id), "email", None)

        _ctx = get_request_context()

        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.group_delete,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": current_user_id,
                    "current_user_email": email,
                    "group": group,
                }
            )
        )

        # Capture assigned reviewers before deleting changes ownership; see `snapshot_assigned_reviewers`.
        access_reviewers, role_reviewers = await snapshot_obsolete_request_reviewers(group.id)
        deleted_group_id = group.id
        deletion_reviewers = await snapshot_pending_deletion_requests(group_id=deleted_group_id)

        if self.sync_to_okta:
            okta_tasks.append(asyncio.create_task(okta.delete_group(group.id)))

        group.deleted_at = func.now()

        # End all group members including group members via a role
        group_memberships_query = (
            select(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.group_id == group.id)
        )

        # Capture the membership the group_deleted hook receives, before the bulk UPDATE below
        # ends it. A plugin that provisions users individually needs to know who it provisioned in
        # order to deprovision them, and cannot recover it afterwards. Distinct from
        # `direct_members_to_remove_ids`, which drops role-granted members -- those hold the access
        # too, so the hook has to see them.
        lifecycle_hook_members = await get_active_group_members(db.session, group.id)
        lifecycle_plugin_id = get_app_group_lifecycle_plugin_to_invoke(group)
        if lifecycle_plugin_id is not None:
            db.session.add(
                PendingAppGroupDeletion(
                    group_id=group.id,
                    plugin_id=lifecycle_plugin_id,
                    member_ids=[member.id for member in lifecycle_hook_members],
                )
            )

        direct_members_to_remove_ids = [
            m.user_id
            for m in (
                await db.session.scalars(
                    group_memberships_query.where(OktaUserGroupMember.is_owner.is_(False)).where(
                        OktaUserGroupMember.role_group_map_id.is_(None)
                    )
                )
            ).all()
        ]
        direct_owners_to_remove_ids = [
            m.user_id
            for m in (
                await db.session.scalars(
                    group_memberships_query.where(OktaUserGroupMember.is_owner.is_(True)).where(
                        OktaUserGroupMember.role_group_map_id.is_(None)
                    )
                )
            ).all()
        ]

        await db.session.execute(
            update(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.group_id == group.id)
            .values({OktaUserGroupMember.ended_at: func.now()})
            .execution_options(synchronize_session="fetch")
        )

        # End all roles associations where this group was a member
        await db.session.execute(
            update(RoleGroupMap)
            .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))
            .where(RoleGroupMap.group_id == group.id)
            .values({RoleGroupMap.ended_at: func.now()})
            .execution_options(synchronize_session="fetch")
        )

        if type(group) is RoleGroup:
            # End all group memberships via the role grant
            await db.session.execute(
                update(OktaUserGroupMember)
                .where(
                    or_(
                        OktaUserGroupMember.ended_at.is_(None),
                        OktaUserGroupMember.ended_at > func.now(),
                    )
                )
                .where(
                    OktaUserGroupMember.role_group_map_id.in_(
                        select(RoleGroupMap.id)
                        .where(
                            or_(
                                RoleGroupMap.ended_at.is_(None),
                                RoleGroupMap.ended_at > func.now(),
                            )
                        )
                        .where(RoleGroupMap.role_group_id == group.id)
                    )
                )
                .values({OktaUserGroupMember.ended_at: func.now()})
                .execution_options(synchronize_session="fetch")
            )

            # Check if there are other OktaUserGroupMembers for this user/group
            # combination before removing group membership in Okta, there can be multiple role groups
            # which allow group access for this user
            role_associated_groups_mappings_query = (
                select(RoleGroupMap)
                .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))
                .where(RoleGroupMap.role_group_id == group.id)
            )

            if self.sync_to_okta:
                role_associated_groups_mappings = (
                    await db.session.scalars(role_associated_groups_mappings_query)
                ).all()

                removed_role_group_users_with_other_access = (
                    await db.session.execute(
                        select(
                            OktaUserGroupMember.user_id,
                            OktaUserGroupMember.group_id,
                            OktaUserGroupMember.is_owner,
                        )
                        .where(
                            or_(
                                OktaUserGroupMember.ended_at.is_(None),
                                OktaUserGroupMember.ended_at > func.now(),
                            )
                        )
                        .where(
                            OktaUserGroupMember.user_id.in_(direct_members_to_remove_ids + direct_owners_to_remove_ids)
                        )
                        .where(OktaUserGroupMember.group_id.in_([r.group_id for r in role_associated_groups_mappings]))
                        .group_by(
                            OktaUserGroupMember.user_id,
                            OktaUserGroupMember.group_id,
                            OktaUserGroupMember.is_owner,
                        )
                    )
                ).all()

                for role_associated_group_map in role_associated_groups_mappings:
                    if not role_associated_group_map.is_owner:
                        removed_members_with_other_access_ids = [
                            m.user_id
                            for m in removed_role_group_users_with_other_access
                            if role_associated_group_map.group_id == m.group_id and not m.is_owner
                        ]
                        okta_members_to_remove_ids = set(direct_members_to_remove_ids) - set(
                            removed_members_with_other_access_ids
                        )
                        for member_id in okta_members_to_remove_ids:
                            okta_tasks.append(
                                asyncio.create_task(
                                    okta.remove_user_from_group(role_associated_group_map.group_id, member_id)
                                )
                            )
                    else:
                        removed_owners_with_other_access_ids = [
                            m.user_id
                            for m in removed_role_group_users_with_other_access
                            if role_associated_group_map.group_id == m.group_id and m.is_owner
                        ]
                        okta_owners_to_remove_ids = set(direct_owners_to_remove_ids) - set(
                            removed_owners_with_other_access_ids
                        )
                        for owner_id in okta_owners_to_remove_ids:
                            # Remove user from okta group owners
                            # https://help.okta.com/en-us/Content/Topics/identity-governance/group-owner.htm
                            okta_tasks.append(
                                asyncio.create_task(
                                    okta.remove_owner_from_group(role_associated_group_map.group_id, owner_id)
                                )
                            )

            # End all group attachments to this role
            await db.session.execute(
                update(RoleGroupMap)
                .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))
                .where(RoleGroupMap.role_group_id == group.id)
                .values({RoleGroupMap.ended_at: func.now()})
                .execution_options(synchronize_session="fetch")
            )

        await db.session.commit()

        # Reject all pending access requests for this group
        for obsolete_access_request in await pending_access_requests_for_group(group.id):
            await RejectAccessRequest(
                access_request=obsolete_access_request,
                rejection_reason="Closed because the requested group was deleted",
                current_user_id=current_user_id,
                assigned_reviewers=access_reviewers.get(obsolete_access_request.id),
            ).execute()

        # Reject all pending role requests touching this group, either as the
        # requested target or as the requester role.
        for obsolete_role_request in await pending_role_requests_for_group(group.id):
            await RejectRoleRequest(
                role_request=obsolete_role_request,
                rejection_reason="Closed because a group in this role request was deleted",
                current_user_id=current_user_id,
                assigned_reviewers=role_reviewers.get(obsolete_role_request.id),
            ).execute()

        # End all tag mappings for this group
        await db.session.execute(
            update(OktaGroupTagMap)
            .where(
                or_(
                    OktaGroupTagMap.ended_at.is_(None),
                    OktaGroupTagMap.ended_at > func.now(),
                )
            )
            .where(
                OktaGroupTagMap.group_id == group.id,
            )
            .values({OktaGroupTagMap.ended_at: func.now()})
            .execution_options(synchronize_session="fetch")
        )
        await db.session.commit()

        # Invoke app group lifecycle plugin hook, if configured.
        #
        # Fired inline, unlike every other hook on the request path. Deferral trades a lost fire for
        # a faster response on the argument that `sync_group` re-converges afterwards -- and that
        # argument does not hold here: the sweep skips soft-deleted groups, and retries only from the
        # PendingAppGroupDeletion row committed with the soft delete above and removed below once the
        # hook succeeds. A dropped delete leaves the external group and its members alive until that
        # retry lands, while Access shows the access as revoked, which is not a latency cost.
        # Deleting a group is also rare and not latency-sensitive, so there is little to trade away.
        lifecycle_exceptions = await invoke_app_group_lifecycle_hook(
            AppGroupLifecycleHook.GROUP_DELETED,
            session=db.session,
            group=group,
            members=lifecycle_hook_members,
        )
        if lifecycle_plugin_id is not None and not lifecycle_exceptions:
            await db.session.execute(
                delete(PendingAppGroupDeletion).where(PendingAppGroupDeletion.group_id == deleted_group_id)
            )
            await db.session.commit()

        # Any other request to delete this group can no longer be carried out.
        await reject_pending_deletion_requests(
            group_id=deleted_group_id,
            reason="Closed because the group was deleted",
            closed_by_user_id=current_user_id,
            except_id=self.deletion_request_id,
            assigned_reviewers=deletion_reviewers,
        )

        await defer_or_drain_fan_out(okta_tasks, f"DeleteGroup for group {self.group_id}")
