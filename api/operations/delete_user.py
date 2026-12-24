import asyncio
import logging

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import (
    joinedload,
)

from api.context import get_request_context
from api.extensions import db
from api.models import (
    AccessRequest,
    AccessRequestStatus,
    AppRequest,
    DeletionRequest,
    GroupRequest,
    OktaGroup,
    OktaUser,
    OktaUserGroupMember,
    RoleRequest,
)
from api.operations._deletion_requests import pending_deletion_requests
from api.operations._fan_out import defer_or_drain_fan_out
from api.operations.reject_access_request import RejectAccessRequest
from api.operations.reject_app_request import RejectAppRequest
from api.operations.reject_deletion_request import RejectDeletionRequest
from api.operations.reject_group_request import RejectGroupRequest
from api.operations.reject_role_request import RejectRoleRequest
from api.schemas import AuditLogSchema, EventType
from api.services import okta


class DeleteUser:
    def __init__(
        self,
        *,
        user: OktaUser | str,
        sync_to_okta: bool = True,
        current_user_id: str | None = None,
        newly_deleted: bool = False,
    ):
        """Prepare to delete a user and end all of their group access.

        Args:
            user: The user, or their id.
            sync_to_okta: Whether to also remove the user's managed group access in Okta.
            current_user_id: The acting user, or None for a system action such as the syncer.
            newly_deleted: Whether the caller has just marked the user deleted, as
                the user sync does when Okta suspends them. Such a run is audited as
                a deletion rather than a cleanup of an already-deleted user.
        """
        self.user_id = user if isinstance(user, str) else user.id
        self.newly_deleted = newly_deleted

        self.sync_to_okta = sync_to_okta

        self.current_user_id = current_user_id

    async def execute(self) -> None:
        user = (await db.session.scalars(select(OktaUser).where(OktaUser.id == self.user_id))).first()
        assert user is not None

        current_user = (
            await db.session.scalars(
                select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == self.current_user_id)
            )
        ).first()
        current_user_id = getattr(current_user, "id", None)
        current_user_email = getattr(current_user, "email", None)

        # Create a list of okta asyncio tasks to wait to completion on at the end of this function
        okta_tasks = []

        newly_deleted = self.newly_deleted or user.deleted_at is None
        if user.deleted_at is None:
            user.deleted_at = func.now()

        # End all user memberships including group memberships via a role
        group_access_query = (
            select(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.user_id == user.id)
        )

        if self.sync_to_okta:
            # Don't sync group access changes back to Okta for unmanaged groups
            managed_group_access_query = (
                group_access_query.options(joinedload(OktaUserGroupMember.group))
                .join(OktaUserGroupMember.group)
                .where(OktaGroup.is_managed.is_(True))
            )
            # Remove user from group membership in Okta
            group_memberships_to_remove_ids = [
                m.group_id
                for m in (
                    await db.session.scalars(managed_group_access_query.where(OktaUserGroupMember.is_owner.is_(False)))
                ).all()
            ]

            for group_id in group_memberships_to_remove_ids:
                okta_tasks.append(asyncio.create_task(okta.remove_user_from_group(group_id, user.id)))

            # Remove user from group ownerships in Okta
            group_ownerships_to_remove_ids = [
                m.group_id
                for m in (
                    await db.session.scalars(managed_group_access_query.where(OktaUserGroupMember.is_owner.is_(True)))
                ).all()
            ]

            for group_id in group_ownerships_to_remove_ids:
                okta_tasks.append(asyncio.create_task(okta.remove_owner_from_group(group_id, user.id)))

        # Snapshot what the update below ends as plain data for the audit log;
        # the commit expires these rows, and reading them afterwards would
        # trigger a lazy load.
        audited_user = {"id": user.id, "email": user.email}
        memberships_ended: list[dict[str, str]] = []
        ownerships_ended: list[dict[str, str]] = []
        for m in (await db.session.scalars(group_access_query)).all():
            (ownerships_ended if m.is_owner else memberships_ended).append(
                {"user_id": m.user_id, "group_id": m.group_id}
            )

        await db.session.execute(
            update(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.user_id == user.id)
            .values({OktaUserGroupMember.ended_at: func.now()})
            .execution_options(synchronize_session="fetch")
        )

        await db.session.commit()

        # The syncer also runs this operation on users it deleted earlier who
        # still hold access. That cleanup gets its own event type so it can't be
        # read as a second deletion, and is skipped when it ends nothing.
        if newly_deleted or memberships_ended or ownerships_ended:
            _ctx = get_request_context()
            logging.getLogger("access.audit").info(
                AuditLogSchema().dumps(
                    {
                        "event_type": EventType.user_delete if newly_deleted else EventType.deleted_user_access_end,
                        "user_agent": _ctx.user_agent if _ctx else None,
                        "ip": _ctx.ip if _ctx else None,
                        "current_user_id": current_user_id,
                        "current_user_email": current_user_email,
                        "user": audited_user,
                        "memberships_ended": memberships_ended,
                        "ownerships_ended": ownerships_ended,
                    }
                )
            )

        obsolete_access_requests = (
            await db.session.scalars(
                select(AccessRequest)
                .where(AccessRequest.requester_user_id == user.id)
                .where(AccessRequest.status == AccessRequestStatus.PENDING)
                .where(AccessRequest.resolved_at.is_(None))
            )
        ).all()
        for obsolete_access_request in obsolete_access_requests:
            await RejectAccessRequest(
                access_request=obsolete_access_request,
                rejection_reason="Closed because the requestor was deleted",
                current_user_id=current_user_id,
            ).execute()

        # Reject pending role requests by the deleted user. ApproveRoleRequest
        # doesn't guard on a deleted requester, so a surviving one would still
        # grant the role access to the group after the requester is gone.
        obsolete_role_requests = (
            await db.session.scalars(
                select(RoleRequest)
                .where(RoleRequest.requester_user_id == user.id)
                .where(RoleRequest.status == AccessRequestStatus.PENDING)
                .where(RoleRequest.resolved_at.is_(None))
            )
        ).all()
        for obsolete_role_request in obsolete_role_requests:
            await RejectRoleRequest(
                role_request=obsolete_role_request,
                rejection_reason="Closed because the requestor was deleted",
                current_user_id=current_user_id,
            ).execute()

        # Reject pending group requests by the deleted user, mirroring above.
        obsolete_group_requests = (
            await db.session.scalars(
                select(GroupRequest)
                .where(GroupRequest.requester_user_id == user.id)
                .where(GroupRequest.status == AccessRequestStatus.PENDING)
                .where(GroupRequest.resolved_at.is_(None))
            )
        ).all()
        for obsolete_group_request in obsolete_group_requests:
            await RejectGroupRequest(
                group_request=obsolete_group_request,
                rejection_reason="Closed because the requestor was deleted",
                current_user_id=current_user_id,
            ).execute()

        obsolete_app_requests = (
            await db.session.scalars(
                select(AppRequest)
                .where(AppRequest.requester_user_id == user.id)
                .where(AppRequest.status == AccessRequestStatus.PENDING)
                .where(AppRequest.resolved_at.is_(None))
            )
        ).all()
        for obsolete_app_request in obsolete_app_requests:
            await RejectAppRequest(
                app_request=obsolete_app_request,
                rejection_reason="Closed because the requestor was deleted",
                current_user_id=current_user_id,
            ).execute()

        for obsolete_deletion_request in await pending_deletion_requests(DeletionRequest.is_requested_by(user.id)):
            await RejectDeletionRequest(
                deletion_request=obsolete_deletion_request,
                rejection_reason="Closed because the requestor was deleted",
                current_user_id=current_user_id,
            ).execute()

        await defer_or_drain_fan_out(okta_tasks, f"DeleteUser for user {self.user_id}")
