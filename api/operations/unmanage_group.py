import logging

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import selectin_polymorphic

from api.context import get_request_context
from api.extensions import db
from api.models import (
    AppGroup,
    OktaGroup,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
)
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
from api.schemas import AuditLogSchema, EventType

logger = logging.getLogger(__name__)


# Run this operation when a group becomes unmanaged by Access
class UnmanageGroup:
    def __init__(self, *, group: OktaGroup | str, current_user_id: str | None = None):
        self.group_id = group if isinstance(group, str) else group.id
        self.current_user_id = current_user_id

    async def execute(self, dry_run: bool = False) -> None:
        group = (
            await db.session.scalars(
                select(OktaGroup)
                .options(selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]))
                .where(OktaGroup.id == self.group_id)
            )
        ).first()
        assert group is not None

        current_user = (
            await db.session.scalars(
                select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == self.current_user_id)
            )
        ).first()
        current_user_id = getattr(current_user, "id", None)
        current_user_email = getattr(current_user, "email", None)

        if group.is_managed:
            return

        # The commits below expire the ORM rows, so the audit log is built
        # from plain-data snapshots taken before each update.
        audited_group = {"id": group.id, "name": group.name, "type": group.type}

        # Capture assigned reviewers before unmanaging changes ownership; see `snapshot_assigned_reviewers`.
        access_reviewers: dict[str, list[OktaUser]] = {}
        role_reviewers: dict[str, list[OktaUser]] = {}
        deletion_reviewers: dict[str, list[str]] = {}
        if not dry_run:
            access_reviewers, role_reviewers = await snapshot_obsolete_request_reviewers(
                group.id, externally_managed_role=group.is_externally_managed_role
            )
            deletion_reviewers = await snapshot_pending_deletion_requests(group_id=group.id)

        # TODO: End all direct ownerships of the group?

        # End all group memberships and ownerships via a role (not direct memberships or ownerships)
        active_access_via_roles_query = (
            select(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.group_id == group.id)
            .where(OktaUserGroupMember.role_group_map_id.isnot(None))
        )

        memberships_ended: list[dict[str, str]] = []
        ownerships_ended: list[dict[str, str]] = []
        for active_access_via_role in (await db.session.scalars(active_access_via_roles_query)).all():
            (ownerships_ended if active_access_via_role.is_owner else memberships_ended).append(
                {"user_id": active_access_via_role.user_id, "group_id": active_access_via_role.group_id}
            )
            logger.info(
                "User %s has invalid %s to unmanaged group %s via role",
                active_access_via_role.user_id,
                "ownership" if active_access_via_role.is_owner else "membership",
                group.id,
            )

        if not dry_run:
            await db.session.execute(
                update(OktaUserGroupMember)
                .where(
                    or_(
                        OktaUserGroupMember.ended_at.is_(None),
                        OktaUserGroupMember.ended_at > func.now(),
                    )
                )
                .where(OktaUserGroupMember.group_id == group.id)
                .where(OktaUserGroupMember.role_group_map_id.isnot(None))
                .values({OktaUserGroupMember.ended_at: func.now()})
                .execution_options(synchronize_session="fetch")
            )
            await db.session.commit()

        # End all roles associations where this group was a member
        active_role_assignments_query = (
            select(RoleGroupMap)
            .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))
            .where(RoleGroupMap.group_id == group.id)
        )

        role_memberships_ended: list[dict[str, str]] = []
        role_ownerships_ended: list[dict[str, str]] = []
        for active_role_assignment in (await db.session.scalars(active_role_assignments_query)).all():
            (role_ownerships_ended if active_role_assignment.is_owner else role_memberships_ended).append(
                {"role_group_id": active_role_assignment.role_group_id, "group_id": active_role_assignment.group_id}
            )
            logger.info(
                "Role %s has invalid %s to unmanaged group %s",
                active_role_assignment.role_group_id,
                "ownership" if active_role_assignment.is_owner else "membership",
                group.id,
            )

        if not dry_run:
            await db.session.execute(
                update(RoleGroupMap)
                .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))
                .where(RoleGroupMap.group_id == group.id)
                .values({RoleGroupMap.ended_at: func.now()})
                .execution_options(synchronize_session="fetch")
            )
            await db.session.commit()

        # The integrity check reruns this operation on every unmanaged group, so
        # log only when this run ended something.
        ended_anything = memberships_ended or ownerships_ended or role_memberships_ended or role_ownerships_ended
        if ended_anything and not dry_run:
            _ctx = get_request_context()
            logging.getLogger("access.audit").info(
                AuditLogSchema().dumps(
                    {
                        "event_type": EventType.group_unmanage,
                        "user_agent": _ctx.user_agent if _ctx else None,
                        "ip": _ctx.ip if _ctx else None,
                        "current_user_id": current_user_id,
                        "current_user_email": current_user_email,
                        "group": audited_group,
                        "memberships_ended": memberships_ended,
                        "ownerships_ended": ownerships_ended,
                        "role_memberships_ended": role_memberships_ended,
                        "role_ownerships_ended": role_ownerships_ended,
                    }
                )
            )

        # If this groups is a RoleGroup, do not remove the groups associated with the role
        # Unmanaged roles can still be associated with groups

        # Reject all pending access requests for this group, except ownership
        # requests for a role: Access still manages who owns it.
        for obsolete_access_request in await pending_access_requests_for_group(
            group.id, externally_managed_role=group.is_externally_managed_role
        ):
            logger.info(
                "Rejecting obsolete access request %s for unmanaged group %s", obsolete_access_request.id, group.id
            )
            if not dry_run:
                await RejectAccessRequest(
                    access_request=obsolete_access_request,
                    rejection_reason="Closed because the requested group is no longer managed by Access",
                    current_user_id=current_user_id,
                    assigned_reviewers=access_reviewers.get(obsolete_access_request.id),
                ).execute()

        # Reject all pending role requests touching this group. A role keeps the
        # requests it made: it can still be granted access to managed groups.
        for obsolete_role_request in await pending_role_requests_for_group(
            group.id, externally_managed_role=group.is_externally_managed_role
        ):
            logger.info("Rejecting obsolete role request %s for unmanaged group %s", obsolete_role_request.id, group.id)
            if not dry_run:
                await RejectRoleRequest(
                    role_request=obsolete_role_request,
                    rejection_reason="Closed because a group in this role request is no longer managed by Access",
                    current_user_id=current_user_id,
                    assigned_reviewers=role_reviewers.get(obsolete_role_request.id),
                ).execute()

        # A request to delete this group can't be carried out once Access no longer manages it.
        if not dry_run:
            await reject_pending_deletion_requests(
                group_id=group.id,
                reason="Closed because the group is no longer managed by Access",
                closed_by_user_id=current_user_id,
                assigned_reviewers=deletion_reviewers,
            )
