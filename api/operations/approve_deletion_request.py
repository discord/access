import logging

from sqlalchemy import func, select

from api.auth.permissions import can_approve_deletion
from api.context import get_request_context
from api.exceptions import ConflictError, ResourceGoneError
from api.extensions import db
from api.models import AccessRequestStatus, DeletionRequest, OktaUser, ServicePrincipal
from api.models.request_reviewers import get_assigned_reviewers
from api.operations._deletion_requests import (
    load_deletable_target,
    load_deletion_target,
    load_users,
    lock_active_target,
    lock_deletion_request,
)
from api.operations._fan_out import defer_notification
from api.operations._requesters import load_active_requester, load_requester, requester_graph, split_requester
from api.operations._service_principals import audit_ref
from api.operations.delete_app import DeleteApp
from api.operations.delete_group import DeleteGroup
from api.plugins import NotificationHook
from api.schemas import AuditLogSchema, EventType


class ApproveDeletionRequest:
    """Approve a pending deletion request by deleting its target as a direct delete would.

    Args:
        deletion_request: The request or its id.
        approver_user: The approving user, or None for a conditional-access plugin approval.
            The approver must be able to delete the target directly and can't be the requester.
        approval_reason: Recorded as the resolution reason.
        notify: Whether to send notifications.

    Raises:
        ResourceGoneError: The request does not exist, or its target was deleted since it was filed.
        ConflictError: The request is no longer pending, or its requester is no longer active.
        InvalidRequestError: The target can no longer be deleted.
    """

    def __init__(
        self,
        *,
        deletion_request: DeletionRequest | str,
        approver_user: OktaUser | str | None = None,
        approval_reason: str = "",
        notify: bool = True,
    ):
        self.deletion_request_id = deletion_request if isinstance(deletion_request, str) else deletion_request.id
        self.approver_user_id = approver_user if not isinstance(approver_user, OktaUser) else approver_user.id
        self.approval_reason = approval_reason
        self.notify = notify

    async def execute(self) -> DeletionRequest:
        """Approve the request and return it, or return it unchanged when the approver may not approve it."""
        deletion_request = await lock_deletion_request(self.deletion_request_id)
        if deletion_request is None:
            raise ResourceGoneError("Deletion request not found")
        if deletion_request.status != AccessRequestStatus.PENDING or deletion_request.resolved_at is not None:
            raise ConflictError("Deletion request is no longer pending")
        deletion_request_id = deletion_request.id

        requester = await load_active_requester(deletion_request.requester_id)
        if requester is None:
            raise ConflictError("The requester is no longer active")

        if not await lock_active_target(group_id=deletion_request.group_id, app_id=deletion_request.app_id):
            raise ResourceGoneError("The target was already deleted")
        target = await load_deletable_target(group_id=deletion_request.group_id, app_id=deletion_request.app_id)

        approver: OktaUser | None = None
        if self.approver_user_id is not None:
            approver = (
                await db.session.scalars(
                    select(OktaUser).where(OktaUser.id == self.approver_user_id).where(OktaUser.deleted_at.is_(None))
                )
            ).first()
            if approver is None or approver.id == requester.id:
                return deletion_request
            if not await can_approve_deletion(db.session, approver.id, group=target.group, app=target.app):
                return deletion_request
        approver_id = approver.id if approver else None
        approver_email = approver.email if approver else None

        # Who to notify is read before the delete ends the target's ownerships.
        approver_ids = [a.id for a in await get_assigned_reviewers(deletion_request)] if self.notify else []

        # Recorded on the locked request before the delete, whose first commit saves both and
        # releases the lock, so a concurrent reject finds the request already approved.
        deletion_request.status = AccessRequestStatus.APPROVED
        deletion_request.resolved_at = func.now()
        deletion_request.resolver_user_id = approver_id
        deletion_request.resolution_reason = self.approval_reason

        # Serialized now, since the delete fires a plugin hook whose failure can expire these
        # instances, and logged once the target is deleted, so a failed delete records no approval.
        requester_user, requester_service_principal = split_requester(requester)
        _ctx = get_request_context()
        audit_entry = AuditLogSchema().dumps(
            {
                "event_type": EventType.deletion_request_approve,
                "user_agent": _ctx.user_agent if _ctx else None,
                "ip": _ctx.ip if _ctx else None,
                "current_user_id": approver_id,
                "current_user_email": approver_email,
                "deletion_request": deletion_request,
                "group": target.group,
                "app": target.app,
                "requester": requester_user,
                "requester_service_principal": audit_ref(requester_service_principal),
            }
        )
        group_id, app_id = deletion_request.group_id, deletion_request.app_id
        requester_id = requester.id

        if target.group is not None:
            await DeleteGroup(
                group=target.group, current_user_id=approver_id, deletion_request_id=deletion_request_id
            ).execute()
        else:
            assert target.app is not None
            await DeleteApp(
                app=target.app, current_user_id=approver_id, deletion_request_id=deletion_request_id
            ).execute()

        logging.getLogger("access.audit").info(audit_entry)

        # Reloaded rather than reused, for the same reason the audit entry was serialized early.
        deletion_request = await db.session.get(DeletionRequest, deletion_request_id, populate_existing=True)
        assert deletion_request is not None

        # Approvers are always told the request closed. A service principal requester
        # reads the outcome from the request, so it isn't notified.
        if self.notify:
            target = await load_deletion_target(group_id=group_id, app_id=app_id, active_only=False)
            requester = await load_requester(requester_id)
            approvers = await load_users(approver_ids)
            await defer_notification(
                db.session,
                NotificationHook.ACCESS_DELETION_REQUEST_COMPLETED,
                detach=[deletion_request, target.group, target.app, *requester_graph(requester), *approvers],
                deletion_request=deletion_request,
                group=target.group,
                app=target.app,
                requester=requester,
                approvers=approvers,
                notify_requester=not isinstance(requester, ServicePrincipal),
            )
        return deletion_request
