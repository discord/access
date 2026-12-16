import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import joinedload, selectin_polymorphic, selectinload

from api.context import get_request_context
from api.exceptions import InvalidRequestError
from api.extensions import db
from api.models import (
    AccessRequest,
    AccessRequestStatus,
    AppGroup,
    OktaGroup,
    OktaGroupTagMap,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
    RoleRequest,
    Tag,
)
from api.models.request_reviewers import get_assigned_reviewers, snapshot_assigned_reviewers
from api.models.tag import effective_ended_at
from api.operations._derived_reason import role_derived_reason
from api.operations._fan_out import defer_or_drain_fan_out, prepare_notification_task
from api.operations._lifecycle_fan_out import defer_or_invoke_lifecycle_hook
from api.operations._time_limits import limit_access_conferred_by_roles, propagating_seconds_limit
from api.operations.constraints import CheckForReason, CheckForSelfAdd
from api.plugins import NotificationHook
from api.plugins.app_group_lifecycle import (
    AppGroupLifecycleHook,
    get_app_group_lifecycle_plugin_to_invoke,
)
from api.schemas import AuditLogSchema, EventType
from api.services import okta


class ModifyRoleGroups:
    def __init__(
        self,
        role_group: RoleGroup | str,
        groups_added_ended_at: datetime | None = None,
        groups_to_add: list[str] | None = None,
        owner_groups_to_add: list[str] | None = None,
        groups_should_expire: list[int] | None = None,
        owner_groups_should_expire: list[int] | None = None,
        groups_to_remove: list[str] | None = None,
        owner_groups_to_remove: list[str] | None = None,
        sync_to_okta: bool = True,
        current_user_id: str | None = None,
        created_reason: str = "",
        notify: bool = True,
        raise_if_blocked: bool = False,
    ):
        self.role_group_id = role_group if isinstance(role_group, str) else role_group.id

        self.groups_added_ended_at = groups_added_ended_at

        self.group_ids_to_add = groups_to_add or []
        self.owner_group_ids_to_add = owner_groups_to_add or []
        self.group_should_expire_ids = groups_should_expire or []
        self.owner_group_should_expire_ids = owner_groups_should_expire or []
        self.group_ids_to_remove = groups_to_remove or []
        self.owner_group_ids_to_remove = owner_groups_to_remove or []

        self.sync_to_okta = sync_to_okta

        self.current_user_id = current_user_id

        self.created_reason = created_reason

        self.notify = notify
        # Raise instead of returning unchanged when a self-add or reason constraint blocks the change.
        self.raise_if_blocked = raise_if_blocked

    async def execute(self) -> RoleGroup:
        self.role = (
            await db.session.scalars(
                select(RoleGroup).where(RoleGroup.deleted_at.is_(None)).where(RoleGroup.id == self.role_group_id)
            )
        ).first()
        assert self.role is not None

        groups_to_add: list[OktaGroup] = []
        if len(self.group_ids_to_add) > 0:
            groups_to_add = list(
                (
                    await db.session.scalars(
                        select(OktaGroup)
                        .options(
                            selectinload(OktaGroup.active_group_tags).joinedload(OktaGroupTagMap.active_tag),
                            selectin_polymorphic(OktaGroup, [AppGroup]),
                            joinedload(AppGroup.app),
                        )
                        .where(OktaGroup.id.in_(self.group_ids_to_add))
                        .where(OktaGroup.is_managed.is_(True))
                        .where(OktaGroup.deleted_at.is_(None))
                        # Don't allow Roles to be added as Groups to Roles
                        .where(OktaGroup.type != RoleGroup.__mapper_args__["polymorphic_identity"])
                    )
                ).all()
            )
        owner_groups_to_add: list[OktaGroup] = []
        if len(self.owner_group_ids_to_add) > 0:
            owner_groups_to_add = list(
                (
                    await db.session.scalars(
                        select(OktaGroup)
                        .options(selectinload(OktaGroup.active_group_tags).joinedload(OktaGroupTagMap.active_tag))
                        .where(OktaGroup.id.in_(self.owner_group_ids_to_add))
                        .where(OktaGroup.is_managed.is_(True))
                        .where(OktaGroup.deleted_at.is_(None))
                        # Don't allow Roles to be added as Groups to Roles
                        .where(OktaGroup.type != RoleGroup.__mapper_args__["polymorphic_identity"])
                    )
                ).all()
            )

        groups_should_expire: list[RoleGroupMap] = []
        if len(self.group_should_expire_ids) > 0:
            groups_should_expire = list(
                (
                    await db.session.scalars(
                        select(RoleGroupMap)
                        .where(RoleGroupMap.id.in_(self.group_should_expire_ids))
                        .where(RoleGroupMap.role_group_id == self.role.id)
                        .where(RoleGroupMap.ended_at > func.now())
                        .where(RoleGroupMap.is_owner.is_(False))
                    )
                ).all()
            )

        owner_groups_should_expire: list[RoleGroupMap] = []
        if len(self.owner_group_should_expire_ids) > 0:
            owner_groups_should_expire = list(
                (
                    await db.session.scalars(
                        select(RoleGroupMap)
                        .where(RoleGroupMap.id.in_(self.owner_group_should_expire_ids))
                        .where(RoleGroupMap.role_group_id == self.role.id)
                        .where(RoleGroupMap.ended_at > func.now())
                        .where(RoleGroupMap.is_owner.is_(True))
                    )
                ).all()
            )

        groups_to_remove: list[OktaGroup] = []
        if len(self.group_ids_to_remove) > 0:
            groups_to_remove = list(
                (
                    await db.session.scalars(
                        select(OktaGroup)
                        # `app` is eager-loaded so the app-group-lifecycle hook path below
                        # can read `group.app` without tripping `lazy="raise_on_sql"`.
                        .options(selectin_polymorphic(OktaGroup, [AppGroup]), joinedload(AppGroup.app))
                        .where(OktaGroup.id.in_(self.group_ids_to_remove))
                        .where(OktaGroup.deleted_at.is_(None))
                    )
                ).all()
            )

        owner_groups_to_remove: list[OktaGroup] = []
        if len(self.owner_group_ids_to_remove) > 0:
            owner_groups_to_remove = list(
                (
                    await db.session.scalars(
                        select(OktaGroup)
                        .where(OktaGroup.id.in_(self.owner_group_ids_to_remove))
                        .where(OktaGroup.deleted_at.is_(None))
                    )
                ).all()
            )

        self.current_user_id = getattr(
            (
                await db.session.scalars(
                    select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == self.current_user_id)
                )
            ).first(),
            "id",
            None,
        )

        # Fast return if no changes are being made
        if (
            len(groups_to_add)
            + len(groups_to_remove)
            + len(groups_should_expire)
            + len(owner_groups_to_add)
            + len(owner_groups_to_remove)
            + len(owner_groups_should_expire)
            == 0
        ):
            return self.role

        # Check group tags on groups being added to see if current user isn't adding themselves as member or owner
        valid, message = await CheckForSelfAdd(
            group=self.role,
            current_user=self.current_user_id,
            members_to_add=[g.id for g in groups_to_add],
            owners_to_add=[g.id for g in owner_groups_to_add],
        ).execute_for_role()
        if not valid:
            if self.raise_if_blocked:
                raise InvalidRequestError(message)
            return self.role

        # Check group tags on groups being added to see if a reason is required
        valid, message = await CheckForReason(
            group=self.role,
            reason=self.created_reason,
            members_to_add=[g.id for g in groups_to_add],
            owners_to_add=[g.id for g in owner_groups_to_add],
        ).execute_for_role()
        if not valid:
            if self.raise_if_blocked:
                raise InvalidRequestError(message)
            return self.role

        # Audit logging
        email = None
        if self.current_user_id is not None:
            email = getattr(await db.session.get(OktaUser, self.current_user_id), "email", None)

        _ctx = get_request_context()

        logging.getLogger("access.audit").info(
            AuditLogSchema(exclude=["group.app.id", "group.app.name"]).dumps(
                {
                    "event_type": EventType.role_group_modify,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": self.current_user_id,
                    "current_user_email": email,
                    "role": self.role,
                    "groups_added_ending_at": self.groups_added_ended_at,
                    "owner_groups_removed_ids_names": owner_groups_to_remove,
                    "owner_groups_added_ids_names": owner_groups_to_add,
                    "owner_groups_should_expire_role_id_group_id": owner_groups_should_expire,
                    "groups_removed_ids_names": groups_to_remove,
                    "groups_added_ids_names": groups_to_add,
                    "groups_should_expire_role_id_group_id": groups_should_expire,
                }
            )
        )

        # Create a list of okta asyncio tasks to wait to completion on at the end of this function
        async_tasks = []
        # Requests approved by this operation; their notifications are
        # prepared after the final commit and dispatched alongside async_tasks.
        approved_access_requests: list[AccessRequest] = []
        approved_role_requests: list[RoleRequest] = []
        # Capture assigned reviewers before ownership changes; see `snapshot_assigned_reviewers`.
        # The requests it can fulfil target a group it adds the role to: a role
        # request from this role, or an access request from a role member.
        assigned_before_change: dict[str, list[OktaUser]] = {}
        if self.notify:
            added_group_ids = {g.id for g in groups_to_add} | {g.id for g in owner_groups_to_add}
            role_member_ids = (
                await db.session.scalars(
                    select(OktaUserGroupMember.user_id)
                    .where(OktaUserGroupMember.group_id == self.role.id)
                    .where(OktaUserGroupMember.is_owner.is_(False))
                    .where(or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))
                )
            ).all()
            candidate_access_requests = (
                await db.session.scalars(
                    select(AccessRequest)
                    .where(AccessRequest.status == AccessRequestStatus.PENDING)
                    .where(AccessRequest.resolved_at.is_(None))
                    .where(AccessRequest.requested_group_id.in_(added_group_ids))
                    .where(AccessRequest.requester_user_id.in_(role_member_ids))
                )
            ).all()
            candidate_role_requests = (
                await db.session.scalars(
                    select(RoleRequest)
                    .where(RoleRequest.status == AccessRequestStatus.PENDING)
                    .where(RoleRequest.resolved_at.is_(None))
                    .where(RoleRequest.requester_role_id == self.role.id)
                    .where(RoleRequest.requested_group_id.in_(added_group_ids))
                )
            ).all()
            assigned_before_change = await snapshot_assigned_reviewers(
                [*candidate_access_requests, *candidate_role_requests]
            )
        # App groups whose membership changed, and who gained or lost it. Accumulated during the
        # loops below and handed to the lifecycle hooks after the commit that makes each change
        # durable -- see the comments at the collection sites.
        members_lost_by_group: dict[OktaGroup, list[OktaUser]] = {}
        members_gained_by_group: dict[OktaGroup, list[OktaUser]] = {}

        # First remove all groups from the role including those that we wish to add.
        # That way we can easily extend time-bounded group memberships and audit when
        # those extensions occured

        # Remove groups from role
        await self.__remove_groups_from_role(groups_to_remove + groups_to_add, False)
        # Remove owner groups from role
        await self.__remove_groups_from_role(owner_groups_to_remove + owner_groups_to_add, True)

        # Remove role members and owners from Okta groups associated with the role
        if len(groups_to_remove) > 0 or len(owner_groups_to_remove) > 0:
            # Check if there are other OktaUserGroupMembers for this user/group
            # combination before removing role, there can be multiple role groups
            # which allow group access for this user

            active_role_members = (
                await db.session.scalars(
                    select(OktaUserGroupMember)
                    .where(
                        or_(
                            OktaUserGroupMember.ended_at.is_(None),
                            OktaUserGroupMember.ended_at > func.now(),
                        )
                    )
                    .where(OktaUserGroupMember.group_id == self.role.id)
                    .where(OktaUserGroupMember.is_owner.is_(False))
                )
            ).all()

            role_members_to_remove_ids = [m.user_id for m in active_role_members]
            groups_to_remove_ids = [m.id for m in groups_to_remove]
            owner_groups_to_remove_ids = [m.id for m in owner_groups_to_remove]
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
                    .where(OktaUserGroupMember.user_id.in_(role_members_to_remove_ids))
                    .where(OktaUserGroupMember.group_id.in_(groups_to_remove_ids + owner_groups_to_remove_ids))
                    .group_by(
                        OktaUserGroupMember.user_id,
                        OktaUserGroupMember.group_id,
                        OktaUserGroupMember.is_owner,
                    )
                )
            ).all()

            groups_to_remove_by_id = {group.id: group for group in groups_to_remove}
            for group_id in groups_to_remove_ids:
                removed_members_with_other_access_ids = [
                    m.user_id
                    for m in removed_role_group_users_with_other_access
                    if group_id == m.group_id and not m.is_owner
                ]
                okta_members_to_remove_ids = set(role_members_to_remove_ids) - set(
                    removed_members_with_other_access_ids
                )

                # Collect the membership the lifecycle hook is told about. Fired after the
                # commit below, not here: a deferred fire carries this member list verbatim, so
                # firing before the change is durable would let the post-response drain report a
                # removal that a later failure rolled back.
                if len(okta_members_to_remove_ids) > 0:
                    # Use the eager-loaded group (with `app`) rather than a bare
                    # db.session.get, so the hook path can read `group.app`.
                    group = groups_to_remove_by_id[group_id]
                    if get_app_group_lifecycle_plugin_to_invoke(group) is not None:
                        members_losing_access = (
                            await db.session.scalars(
                                select(OktaUser)
                                .where(OktaUser.id.in_(okta_members_to_remove_ids))
                                .where(OktaUser.deleted_at.is_(None))
                            )
                        ).all()
                        members_lost_by_group[group] = list(members_losing_access)

                if self.sync_to_okta:
                    for member_id in okta_members_to_remove_ids:
                        # Remove user from okta group members
                        async_tasks.append(asyncio.create_task(okta.remove_user_from_group(group_id, member_id)))

            if self.sync_to_okta:
                for group_id in owner_groups_to_remove_ids:
                    removed_owners_with_other_access_ids = [
                        m.user_id
                        for m in removed_role_group_users_with_other_access
                        if group_id == m.group_id and m.is_owner
                    ]
                    okta_owners_to_remove_ids = set(role_members_to_remove_ids) - set(
                        removed_owners_with_other_access_ids
                    )
                    for owner_id in okta_owners_to_remove_ids:
                        # Remove user from okta group owners
                        # https://help.okta.com/en-us/Content/Topics/identity-governance/group-owner.htm
                        async_tasks.append(asyncio.create_task(okta.remove_owner_from_group(group_id, owner_id)))

        # Mark relevant role memberships and ownerships as 'Should expire'
        # Only relevant for the expiring roles page so not adding checks for this field anywhere else since OK if marked to expire
        # then manually renewed from group/role page or with an access request
        if len(groups_should_expire) > 0:
            await db.session.execute(
                update(RoleGroupMap)
                .where(RoleGroupMap.id.in_(m.id for m in groups_should_expire))
                .values({RoleGroupMap.should_expire: True})
                .execution_options(synchronize_session="fetch")
            )

        if len(owner_groups_should_expire) > 0:
            await db.session.execute(
                update(RoleGroupMap)
                .where(RoleGroupMap.id.in_(m.id for m in owner_groups_should_expire))
                .values({RoleGroupMap.should_expire: True})
                .execution_options(synchronize_session="fetch")
            )

        # Publish removals before their lifecycle hook, which reads committed
        # rows. A pure add has nothing to publish. An empty commit here would
        # drop a caller's FOR UPDATE on a role request while that request is
        # still pending, and the waiting approver would attach the role again.
        if (
            members_lost_by_group
            or groups_to_remove
            or owner_groups_to_remove
            or groups_should_expire
            or owner_groups_should_expire
        ):
            await db.session.commit()
            for affected_group, lost_members in members_lost_by_group.items():
                await defer_or_invoke_lifecycle_hook(
                    AppGroupLifecycleHook.GROUP_MEMBERS_REMOVED,
                    group=affected_group,
                    members=lost_members,
                )

        # Add new groups to role and owner groups to role
        if len(groups_to_add) > 0 or len(owner_groups_to_add) > 0:
            role_memberships_added: dict[str, RoleGroupMap] = {}
            for group in groups_to_add:
                # Handle group time limit constraints when roles are added to groups
                # with tagged time limits as members
                membership_ended_at = effective_ended_at(
                    Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY, group, self.groups_added_ended_at
                )
                membership_to_add = RoleGroupMap(
                    group_id=group.id,
                    role_group_id=self.role.id,
                    is_owner=False,
                    ended_at=membership_ended_at,
                    created_actor_id=self.current_user_id,
                    ended_actor_id=self.current_user_id if self.groups_added_ended_at is not None else None,
                    created_reason=self.created_reason,
                )
                role_memberships_added[group.id] = membership_to_add
                db.session.add(membership_to_add)

            role_ownerships_added: dict[str, RoleGroupMap] = {}
            for owner_group in owner_groups_to_add:
                # Handle group time limit constraints when roles are added to groups
                # with tagged time limits as owners
                ownership_ended_at = effective_ended_at(
                    Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY, owner_group, self.groups_added_ended_at
                )
                ownership_to_add = RoleGroupMap(
                    group_id=owner_group.id,
                    role_group_id=self.role.id,
                    is_owner=True,
                    ended_at=ownership_ended_at,
                    created_actor_id=self.current_user_id,
                    ended_actor_id=self.current_user_id if self.groups_added_ended_at is not None else None,
                    created_reason=self.created_reason,
                )
                role_ownerships_added[owner_group.id] = ownership_to_add
                db.session.add(ownership_to_add)

            # Flush, not commit: the new role group maps need ids for the
            # OktaUserGroupMembers below, and staying in this transaction is
            # what lets the cap at the end of this block be atomic with them.
            await db.session.flush()

            # Group members of a role should be added as members to all newly added groups
            # and owner groups associated with that role
            active_role_memberships = (
                await db.session.scalars(
                    select(OktaUserGroupMember)
                    .where(
                        or_(
                            OktaUserGroupMember.ended_at.is_(None),
                            OktaUserGroupMember.ended_at > func.now(),
                        )
                    )
                    .where(OktaUserGroupMember.group_id == self.role.id)
                    .where(OktaUserGroupMember.is_owner.is_(False))
                )
            ).all()
            groups_added_by_id = {group.id: group for group in groups_to_add}
            group_memberships_added: dict[str, dict[str, OktaUserGroupMember]] = {}
            for role_associated_group_map in role_memberships_added.values():
                group_memberships_added[role_associated_group_map.group_id] = role_associated_membership_added = {}

                # Check which members being added currently have NO active memberships (to track first-time access)
                members_to_add_ids = [m.user_id for m in active_role_memberships]
                existing_members_with_access = (
                    await db.session.scalars(
                        select(OktaUserGroupMember.user_id)
                        .where(or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))
                        .where(OktaUserGroupMember.group_id == role_associated_group_map.group_id)
                        .where(OktaUserGroupMember.user_id.in_(members_to_add_ids))
                        .where(OktaUserGroupMember.is_owner.is_(False))
                        .group_by(OktaUserGroupMember.user_id)
                    )
                ).all()
                existing_member_ids = set(existing_members_with_access)
                members_gaining_access_ids = set(members_to_add_ids) - existing_member_ids

                # Collected and fired after the commit below, for the reason given on the
                # removal path above.
                if len(members_gaining_access_ids) > 0:
                    group = groups_added_by_id[role_associated_group_map.group_id]
                    if get_app_group_lifecycle_plugin_to_invoke(group) is not None:
                        members_gaining_access = (
                            await db.session.scalars(
                                select(OktaUser)
                                .where(OktaUser.id.in_(members_gaining_access_ids))
                                .where(OktaUser.deleted_at.is_(None))
                            )
                        ).all()
                        members_gained_by_group[group] = list(members_gaining_access)

                for member in active_role_memberships:
                    # Add user to okta group members
                    if self.sync_to_okta:
                        async_tasks.append(
                            asyncio.create_task(
                                okta.add_user_to_group(role_associated_group_map.group_id, member.user_id)
                            )
                        )

                    # If the both the role membership and role group map are time bounded,
                    # use the earliest of the two for setting the end date for associated group members and owners
                    if role_associated_group_map.ended_at is None:
                        associated_users_ended_at = member.ended_at
                    elif member.ended_at is None:
                        associated_users_ended_at = role_associated_group_map.ended_at
                    else:
                        associated_users_ended_at = min(
                            member.ended_at.replace(tzinfo=UTC), role_associated_group_map.ended_at.replace(tzinfo=UTC)
                        )

                    membership_to_add = OktaUserGroupMember(
                        user_id=member.user_id,
                        group_id=role_associated_group_map.group_id,
                        is_owner=role_associated_group_map.is_owner,
                        role_group_map_id=role_associated_group_map.id,
                        ended_at=associated_users_ended_at,
                        created_actor_id=self.current_user_id,
                        ended_actor_id=self.current_user_id if self.groups_added_ended_at is not None else None,
                        # This operation supplies why the role was attached;
                        # `member` is the user's role membership and supplies
                        # why they are in the role to begin with.
                        created_reason=role_derived_reason(
                            member.created_reason,
                            self.created_reason,
                            is_owner=role_associated_group_map.is_owner,
                        ),
                    )
                    role_associated_membership_added[member.user_id] = membership_to_add
                    db.session.add(membership_to_add)

            group_ownerships_added: dict[str, dict[str, OktaUserGroupMember]] = {}
            for role_associated_group_map in role_ownerships_added.values():
                group_ownerships_added[role_associated_group_map.group_id] = role_associated_ownership_added = {}
                for member in active_role_memberships:
                    # Add user to okta group owners
                    # https://help.okta.com/en-us/Content/Topics/identity-governance/group-owner.htm
                    if self.sync_to_okta:
                        async_tasks.append(
                            asyncio.create_task(
                                okta.add_owner_to_group(role_associated_group_map.group_id, member.user_id)
                            )
                        )
                    # If the both the role membership and role group map are time bounded,
                    # use the earliest of the two for setting the end date for associated group members and owners
                    if role_associated_group_map.ended_at is None:
                        associated_users_ended_at = member.ended_at
                    elif member.ended_at is None:
                        associated_users_ended_at = role_associated_group_map.ended_at
                    else:
                        associated_users_ended_at = min(
                            member.ended_at.replace(tzinfo=UTC), role_associated_group_map.ended_at.replace(tzinfo=UTC)
                        )
                    ownership_to_add = OktaUserGroupMember(
                        user_id=member.user_id,
                        group_id=role_associated_group_map.group_id,
                        is_owner=role_associated_group_map.is_owner,
                        role_group_map_id=role_associated_group_map.id,
                        ended_at=associated_users_ended_at,
                        created_actor_id=self.current_user_id,
                        ended_actor_id=self.current_user_id if self.groups_added_ended_at is not None else None,
                        created_reason=role_derived_reason(
                            member.created_reason,
                            self.created_reason,
                            is_owner=role_associated_group_map.is_owner,
                        ),
                    )
                    role_associated_ownership_added[member.user_id] = ownership_to_add
                    db.session.add(ownership_to_add)

            # A group's time limits govern the members of any role associated
            # with it. Capping the association alone is not enough: membership
            # of the role would stay unbounded, and renewing the role's access
            # would rebuild each derived grant from a membership nobody
            # re-examined.
            if self.role.is_managed:
                # A role that is a MEMBER of a group is governed by that
                # group's member limit and one that OWNS it by the owner
                # limit, but both land on the role's own member side, so the
                # tighter governs. Both lists hold managed, non-deleted groups
                # -- the precondition `propagating_seconds_limit` states.
                propagated_limits = [
                    await propagating_seconds_limit(
                        [g.id for g in groups_to_add], Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY
                    ),
                    await propagating_seconds_limit(
                        [g.id for g in owner_groups_to_add], Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY
                    ),
                ]
                seconds_limit = min((limit for limit in propagated_limits if limit is not None), default=None)
                if seconds_limit is not None:
                    await limit_access_conferred_by_roles(
                        [self.role.id], end_at=datetime.now(UTC) + timedelta(seconds=seconds_limit)
                    )

            # Map and membership ids for the approval rows below. flush does
            # not end the transaction. The commit after those rows are marked
            # approved stores the associations and the request together, so a
            # cap that cannot be applied does not leave the associations
            # durable, and a waiting approver does not attach the role again.
            await db.session.flush()

            # Approve any pending access requests for access granted by this operation
            pending_requests_query = (
                select(AccessRequest)
                .options(joinedload(AccessRequest.requested_group))
                .where(AccessRequest.status == AccessRequestStatus.PENDING)
                .where(AccessRequest.resolved_at.is_(None))
            )
            active_role_membership_ids = [m.user_id for m in active_role_memberships]

            # Find all pending membership requests to approve for groups added as members via this role
            pending_member_requests = (
                await db.session.scalars(
                    pending_requests_query.where(AccessRequest.requested_group_id.in_(group_memberships_added.keys()))
                    .where(AccessRequest.requester_user_id.in_(active_role_membership_ids))
                    .where(AccessRequest.request_ownership.is_(False))
                )
            ).all()
            for access_request in pending_member_requests:
                approved_access_requests.append(
                    self._approve_access_request(
                        access_request,
                        group_memberships_added[access_request.requested_group_id][access_request.requester_user_id],
                    )
                )

            # Find all pending ownership requests to approve for groups added as owners via this role
            pending_role_associated_owner_requests = (
                await db.session.scalars(
                    pending_requests_query.where(AccessRequest.requested_group_id.in_(group_ownerships_added.keys()))
                    .where(AccessRequest.requester_user_id.in_(active_role_membership_ids))
                    .where(AccessRequest.request_ownership.is_(True))
                )
            ).all()
            for access_request in pending_role_associated_owner_requests:
                approved_access_requests.append(
                    self._approve_access_request(
                        access_request,
                        group_ownerships_added[access_request.requested_group_id][access_request.requester_user_id],
                    )
                )

            # Approve any pending role requests for memberships granted by this operation
            pending_role_requests_query = (
                select(RoleRequest)
                .options(joinedload(RoleRequest.requested_group), joinedload(RoleRequest.requester_role))
                .where(RoleRequest.status == AccessRequestStatus.PENDING)
                .where(RoleRequest.resolved_at.is_(None))
                .where(RoleRequest.requester_role == self.role)
            )

            added_group_ids = [group.id for group in groups_to_add]
            pending_role_memberships = (
                await db.session.scalars(
                    pending_role_requests_query.where(RoleRequest.request_ownership.is_(False)).where(
                        RoleRequest.requested_group_id.in_(added_group_ids)
                    )
                )
            ).all()
            for role_request in pending_role_memberships:
                approved_role_requests.append(
                    self._approve_role_request(role_request, role_memberships_added[role_request.requested_group_id])
                )

            # Approve any pending role requests for ownerships granted by this operation
            added_owner_group_ids = [group.id for group in owner_groups_to_add]
            pending_role_ownerships = (
                await db.session.scalars(
                    pending_role_requests_query.where(RoleRequest.request_ownership.is_(True)).where(
                        RoleRequest.requested_group_id.in_(added_owner_group_ids)
                    )
                )
            ).all()
            for role_request in pending_role_ownerships:
                approved_role_requests.append(
                    self._approve_role_request(role_request, role_ownerships_added[role_request.requested_group_id])
                )

            await db.session.commit()

            for affected_group, gained_members in members_gained_by_group.items():
                await defer_or_invoke_lifecycle_hook(
                    AppGroupLifecycleHook.GROUP_MEMBERS_ADDED,
                    group=affected_group,
                    members=gained_members,
                )
        else:
            # should_expire with nothing added still has to be stored.
            await db.session.commit()

        # Resolve everything the notification hooks need on the main coroutine
        # before spawning tasks: spawned tasks must only perform network I/O,
        # never db.session access (a session cannot be used concurrently, and
        # under async SQLAlchemy that raises rather than interleaving).
        if self.notify:
            for access_request in approved_access_requests:
                group = access_request.requested_group
                # `resolved_at` was assigned func.now() and expired at flush;
                # reload it explicitly so the hook sees a concrete value.
                await db.session.refresh(access_request, attribute_names=["resolved_at"])
                requester = await db.session.get(OktaUser, access_request.requester_user_id)
                approvers = assigned_before_change.get(access_request.id)
                if approvers is None:
                    approvers = await get_assigned_reviewers(access_request)
                # Spawn + drain in one batch with the Okta tasks below, so on the
                # inline path notifications run concurrently. prepare_notification_task
                # expunges the payload so the async hook can read it after the
                # router's db.expire_all()/teardown.
                async_tasks.append(
                    prepare_notification_task(
                        db.session,
                        NotificationHook.ACCESS_REQUEST_COMPLETED,
                        detach=[access_request, group, requester, *approvers],
                        access_request=access_request,
                        group=group,
                        requester=requester,
                        approvers=approvers,
                        notify_requester=True,
                    )
                )

            for role_request in approved_role_requests:
                role = role_request.requester_role
                group = role_request.requested_group
                await db.session.refresh(role_request, attribute_names=["resolved_at"])
                requester = await db.session.get(OktaUser, role_request.requester_user_id)
                approvers = assigned_before_change.get(role_request.id)
                if approvers is None:
                    approvers = await get_assigned_reviewers(role_request)
                async_tasks.append(
                    prepare_notification_task(
                        db.session,
                        NotificationHook.ACCESS_ROLE_REQUEST_COMPLETED,
                        detach=[role_request, role, group, requester, *approvers],
                        role_request=role_request,
                        role=role,
                        group=group,
                        requester=requester,
                        approvers=approvers,
                        notify_requester=True,
                    )
                )

        await defer_or_drain_fan_out(async_tasks, f"ModifyRoleGroups for role {self.role.id}")

        return self.role

    async def __remove_groups_from_role(self, groups_to_remove: list[OktaGroup], owner_groups: bool = False) -> None:
        if len(groups_to_remove) == 0:
            return

        assert self.role is not None

        # Role user members should be removed from any groups associated with that role being removed
        old_role_associated_groups_mappings = (
            await db.session.scalars(
                select(RoleGroupMap)
                .where(
                    or_(
                        RoleGroupMap.ended_at.is_(None),
                        RoleGroupMap.ended_at > func.now(),
                    )
                )
                .where(RoleGroupMap.role_group_id == self.role.id)
                .where(RoleGroupMap.group_id.in_([g.id for g in groups_to_remove]))
                .where(RoleGroupMap.is_owner == owner_groups)
            )
        ).all()

        # End group memberships via role
        await db.session.execute(
            update(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.role_group_map_id.in_([m.id for m in old_role_associated_groups_mappings]))
            .values(
                {OktaUserGroupMember.ended_at: func.now(), OktaUserGroupMember.ended_actor_id: self.current_user_id}
            )
            .execution_options(synchronize_session="fetch")
        )

        # End mappings of role associated group to role
        await db.session.execute(
            update(RoleGroupMap)
            .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))
            .where(RoleGroupMap.role_group_id == self.role.id)
            .where(RoleGroupMap.group_id.in_([g.id for g in groups_to_remove]))
            .where(RoleGroupMap.is_owner == owner_groups)
            .values({RoleGroupMap.ended_at: func.now(), RoleGroupMap.ended_actor_id: self.current_user_id})
            .execution_options(synchronize_session="fetch")
        )

    def _approve_access_request(
        self, access_request: AccessRequest, added_okta_user_group_member: OktaUserGroupMember
    ) -> AccessRequest:
        access_request.status = AccessRequestStatus.APPROVED
        access_request.resolved_at = func.now()
        access_request.resolver_user_id = self.current_user_id
        access_request.resolution_reason = self.created_reason
        access_request.approval_ending_at = added_okta_user_group_member.ended_at
        access_request.approved_membership_id = added_okta_user_group_member.id

        return access_request

    def _approve_role_request(self, role_request: RoleRequest, added_role_group_map: RoleGroupMap) -> RoleRequest:
        role_request.status = AccessRequestStatus.APPROVED
        role_request.resolved_at = func.now()
        role_request.resolver_user_id = self.current_user_id
        role_request.resolution_reason = self.created_reason
        role_request.approval_ending_at = added_role_group_map.ended_at
        role_request.approved_membership_id = added_role_group_map.id

        return role_request
