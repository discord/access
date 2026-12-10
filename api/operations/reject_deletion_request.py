import logging

from sqlalchemy import func

from api.auth.permissions import can_approve_deletion
from api.context import get_request_context
from api.exceptions import ConflictError, ResourceGoneError
from api.extensions import db
from api.models import AccessRequestStatus, DeletionRequest, OktaUser, ServicePrincipal
from api.models.request_reviewers import get_assigned_reviewers, snapshot_assigned_reviewers
from api.operations._deletion_requests import (
    load_deletion_target,
    load_users,
    lock_deletion_request,
    pending_deletion_requests,
    targets,
)
from api.operations._fan_out import defer_notification
from api.operations._requesters import load_active_requester, load_requester, requester_graph, split_requester
from api.operations._service_principals import audit_ref
from api.plugins import NotificationHook
from api.schemas import AuditLogSchema, EventType


class RejectDeletionRequest:
    """Reject a pending deletion request.

    Anyone who could approve it may reject it, and its requester (user or service
    principal), while active, may withdraw it. With no rejecter, the system or a
    conditional-access plugin is rejecting it.

    Args:
        deletion_request: The request or its id.
        rejection_reason: Recorded as the resolution reason.
        notify: Whether to send notifications.
        notify_requester: Whether the notification goes to the requester.
        current_user_id: The rejecting user or service principal, or None.
        closed_by_user_id: The user whose change to the target closes the request, such as
            deleting it. Recorded as the resolver, without checking that they may reject it.
        assigned_reviewers: The request's assigned reviewers from `snapshot_assigned_reviewers`,
            for a caller that changes ownership before rejecting. When None, they are computed
            at rejection time.

    Raises:
        ResourceGoneError: The request does not exist.
        ConflictError: The request is no longer pending.
    """

    def __init__(
        self,
        *,
        deletion_request: DeletionRequest | str,
        rejection_reason: str = "",
        notify: bool = True,
        notify_requester: bool = True,
        current_user_id: str | None = None,
        closed_by_user_id: str | None = None,
        assigned_reviewers: list[OktaUser] | None = None,
    ):
        self.deletion_request_id = deletion_request if isinstance(deletion_request, str) else deletion_request.id
        self.rejection_reason = rejection_reason
        self.notify = notify
        self.notify_requester = notify_requester
        self.current_user_id = current_user_id
        self.closed_by_user_id = closed_by_user_id
        self.assigned_reviewers = assigned_reviewers

    async def execute(self) -> DeletionRequest:
        """Reject the request and return it, or return it unchanged when the caller may not reject it."""
        deletion_request = await lock_deletion_request(self.deletion_request_id)
        if deletion_request is None:
            raise ResourceGoneError("Deletion request not found")
        if deletion_request.status != AccessRequestStatus.PENDING or deletion_request.resolved_at is not None:
            raise ConflictError("Deletion request is no longer pending")
        deletion_request_id = deletion_request.id

        # The target may have been deleted since; a rejection still reports it.
        target = await load_deletion_target(
            group_id=deletion_request.group_id, app_id=deletion_request.app_id, active_only=False
        )

        rejecter: OktaUser | None = None
        rejecter_service_principal: ServicePrincipal | None = None
        if self.closed_by_user_id is not None:
            rejecter = await db.session.get(OktaUser, self.closed_by_user_id)
        elif self.current_user_id is not None:
            acting = await load_active_requester(self.current_user_id)
            if acting is None:
                return deletion_request
            rejecter, rejecter_service_principal = split_requester(acting)
            if not deletion_request.is_requested_by(acting.id) and (
                rejecter is None
                or not await can_approve_deletion(db.session, rejecter.id, group=target.group, app=target.app)
            ):
                return deletion_request

        requester_user, requester_service_principal = split_requester(
            await load_active_requester(deletion_request.requester_id)
        )

        deletion_request.status = AccessRequestStatus.REJECTED
        deletion_request.resolved_at = func.now()
        deletion_request.resolver_user_id = rejecter.id if rejecter else None
        if rejecter_service_principal is not None:
            deletion_request.resolver_service_principal_id = rejecter_service_principal.id
        deletion_request.resolution_reason = self.rejection_reason
        await db.session.commit()

        _ctx = get_request_context()
        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.deletion_request_reject,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": self.closed_by_user_id or self.current_user_id,
                    "current_user_email": rejecter.email if rejecter else None,
                    "deletion_request": deletion_request,
                    "group": target.group,
                    "app": target.app,
                    "requester": requester_user,
                    "requester_service_principal": audit_ref(requester_service_principal),
                }
            )
        )

        # Approvers are always told the request closed. A service principal requester
        # reads the outcome from the request, so it isn't notified.
        if self.notify:
            requester = await load_requester(deletion_request.requester_id)
            approvers = (
                self.assigned_reviewers
                if self.assigned_reviewers is not None
                else await get_assigned_reviewers(deletion_request)
            )
            reloaded = await db.session.get(DeletionRequest, deletion_request_id)
            assert reloaded is not None
            await defer_notification(
                db.session,
                NotificationHook.ACCESS_DELETION_REQUEST_COMPLETED,
                detach=[reloaded, target.group, target.app, *requester_graph(requester), *approvers],
                deletion_request=reloaded,
                group=target.group,
                app=target.app,
                requester=requester,
                approvers=approvers,
                notify_requester=self.notify_requester and not isinstance(requester, ServicePrincipal),
            )
        return deletion_request


async def snapshot_pending_deletion_requests(
    *, group_id: str | None = None, app_id: str | None = None
) -> dict[str, list[str]]:
    """Return the ids of the assigned reviewers of the pending deletion requests for a group or app.

    Call it before a change that ends the target's ownerships, such as deleting it,
    so `reject_pending_deletion_requests` notifies who was assigned before. Ids, not
    users, since the change may fire a plugin hook whose failure expires loaded users.

    Args:
        group_id: The group. Exactly one of `group_id` and `app_id` is given.
        app_id: The app.

    Returns:
        Request id to the ids of that request's assigned reviewers.
    """
    snapshot = await snapshot_assigned_reviewers(
        await pending_deletion_requests(targets(group_id=group_id, app_id=app_id))
    )
    return {request_id: [reviewer.id for reviewer in reviewers] for request_id, reviewers in snapshot.items()}


async def reject_pending_deletion_requests(
    *,
    group_id: str | None = None,
    app_id: str | None = None,
    reason: str,
    closed_by_user_id: str | None = None,
    except_id: str | None = None,
    assigned_reviewers: dict[str, list[str]] | None = None,
) -> None:
    """Close the pending deletion requests for a group or app that can no longer be deleted as requested.

    Args:
        group_id: The group. Exactly one of `group_id` and `app_id` is given.
        app_id: The app.
        reason: Recorded as each request's resolution reason.
        closed_by_user_id: The user whose change closes the requests, recorded as their resolver.
        except_id: A request being approved by this change, left for its approval to resolve.
        assigned_reviewers: From `snapshot_pending_deletion_requests`, taken before the change.
    """
    for deletion_request in await pending_deletion_requests(targets(group_id=group_id, app_id=app_id)):
        if deletion_request.id == except_id:
            continue
        try:
            await RejectDeletionRequest(
                deletion_request=deletion_request.id,
                rejection_reason=reason,
                closed_by_user_id=closed_by_user_id,
                assigned_reviewers=await load_users(assigned_reviewers[deletion_request.id])
                if assigned_reviewers is not None and deletion_request.id in assigned_reviewers
                else None,
            ).execute()
        except ConflictError:
            # Resolved since it was listed, so there is nothing left to close, and the
            # change that ran this sweep has already been committed.
            continue
