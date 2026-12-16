import logging

from sqlalchemy import func, nullsfirst, select
from sqlalchemy.orm import joinedload, selectin_polymorphic

from api.context import get_request_context
from api.exceptions import ConflictError
from api.extensions import db
from api.models import AccessRequest, AccessRequestStatus, AppGroup, OktaGroup, OktaUser, RoleGroup
from api.models.request_reviewers import get_assigned_reviewers
from api.operations._fan_out import defer_notification
from api.plugins import NotificationHook
from api.schemas import AuditLogSchema, EventType


class RejectAccessRequest:
    def __init__(
        self,
        *,
        access_request: AccessRequest | str,
        rejection_reason: str = "",
        notify: bool = True,
        notify_requester: bool = True,
        current_user_id: str | OktaUser | None = None,
        assigned_reviewers: list[OktaUser] | None = None,
    ):
        """Reject a pending access request.

        Args:
            access_request: The request, or its id.
            rejection_reason: Recorded as the request's resolution reason.
            notify: Send the close notification.
            notify_requester: Include the requester in the close notification.
            current_user_id: The rejecting user, or their id; None for a system rejection.
            assigned_reviewers: The request's assigned reviewers from
                `snapshot_assigned_reviewers`, for a caller that changes
                ownership before rejecting. When None, they are computed at
                rejection time.

        Raises:
            ConflictError: From `execute`, when the request is no longer pending.
        """
        self.access_request_id = access_request if isinstance(access_request, str) else access_request.id
        self.current_user_id = (
            current_user_id.id
            if current_user_id is not None and not isinstance(current_user_id, str)
            else current_user_id
        )

        self.rejection_reason = rejection_reason
        self.notify = notify
        self.notify_requester = notify_requester
        self.assigned_reviewers = assigned_reviewers

    async def execute(self) -> AccessRequest:
        # Lock the request row so a reject can't race a concurrent approve/
        # reject; both serialize on this row and the loser hits the resolved
        # guard. No-op on SQLite. `populate_existing` because callers (the
        # resolve route among them) load the request first: without it, the
        # read after the lock wait returns that cached PENDING copy, and the
        # reject overwrites an approval that committed meanwhile.
        access_request = (
            await db.session.scalars(
                select(AccessRequest)
                .where(AccessRequest.id == self.access_request_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).first()
        assert access_request is not None

        if self.current_user_id is None:
            rejecter_id = None
        else:
            rejecter_id = getattr(
                (
                    await db.session.scalars(
                        select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == self.current_user_id)
                    )
                ).first(),
                "id",
                None,
            )

        # Don't allow rejecting a request that is already resolved. Raise
        # rather than silently no-op so a stale/concurrent rejection surfaces
        # as a conflict instead of looking like a success.
        if access_request.status != AccessRequestStatus.PENDING or access_request.resolved_at is not None:
            raise ConflictError("Access request is no longer pending")

        access_request.status = AccessRequestStatus.REJECTED
        access_request.resolved_at = func.now()
        access_request.resolver_user_id = rejecter_id
        access_request.resolution_reason = self.rejection_reason

        await db.session.commit()

        # Audit logging
        email = None
        if rejecter_id is not None:
            email = getattr(await db.session.get(OktaUser, rejecter_id), "email", None)

        group = (
            await db.session.scalars(
                select(OktaGroup)
                .options(selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]), joinedload(AppGroup.app))
                .where(OktaGroup.id == access_request.requested_group_id)
                .order_by(nullsfirst(OktaGroup.deleted_at.desc()))
            )
        ).first()

        _ctx = get_request_context()

        logging.getLogger("access.audit").info(
            AuditLogSchema(exclude=["request.approval_ending_at"]).dumps(
                {
                    "event_type": EventType.access_reject,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": rejecter_id,
                    "current_user_email": email,
                    "group": group,
                    "request": access_request,
                    "requester": await db.session.get(OktaUser, access_request.requester_user_id),
                }
            )
        )

        if self.notify:
            requester = await db.session.get(OktaUser, access_request.requester_user_id)

            approvers = (
                self.assigned_reviewers
                if self.assigned_reviewers is not None
                else await get_assigned_reviewers(access_request)
            )

            await defer_notification(
                db.session,
                NotificationHook.ACCESS_REQUEST_COMPLETED,
                detach=[access_request, group, requester, *approvers],
                access_request=access_request,
                group=group,
                requester=requester,
                approvers=approvers,
                notify_requester=self.notify_requester,
            )

        return access_request
