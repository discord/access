import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectin_polymorphic

from api.context import get_request_context
from api.exceptions import ConflictError, InvalidRequestError, ResourceGoneError
from api.extensions import db
from api.models import AccessRequest, AccessRequestStatus, AppGroup, OktaGroup, OktaUser, RoleGroup
from api.operations.constraints import UNMANAGED_GROUP_ERROR, CheckForReason, can_request_access
from api.operations.modify_group_users import ModifyGroupUsers
from api.schemas import AuditLogSchema, EventType


class ApproveAccessRequest:
    def __init__(
        self,
        *,
        access_request: AccessRequest | str,
        approver_user: OktaUser | str | None = None,
        approval_reason: str = "",
        ending_at: datetime | None = None,
        notify: bool = True,
    ):
        self.access_request_id = access_request if isinstance(access_request, str) else access_request.id
        self.approver_user_id = (
            approver_user.id if approver_user is not None and not isinstance(approver_user, str) else approver_user
        )

        self.approval_reason = approval_reason

        self.ending_at = ending_at

        self.notify = notify

    async def execute(self) -> AccessRequest:
        # Lock the request row for the duration of the transaction so two
        # concurrent approvers can't both pass the pending-state guard below
        # and double-grant. `of=AccessRequest` keeps FOR UPDATE off the
        # joinedload's nullable outer-join side (Postgres rejects that); it's
        # a no-op on SQLite.
        access_request = (
            await db.session.scalars(
                select(AccessRequest)
                .options(joinedload(AccessRequest.active_requested_group))
                .where(AccessRequest.id == self.access_request_id)
                .with_for_update(of=AccessRequest)
                # The route loads the request before calling us. Without this, the
                # lock wait returns that cached PENDING row.
                .execution_options(populate_existing=True)
            )
        ).first()
        assert access_request is not None

        if self.approver_user_id is None:
            approver_id = None
            approver_email = None
        else:
            approver = await db.session.get(OktaUser, self.approver_user_id)
            assert approver is not None
            approver_id = approver.id
            approver_email = approver.email

        # Don't allow approving a request that is already resolved. Raise
        # rather than silently no-op so a stale/concurrent approval surfaces
        # as a conflict instead of looking like a success.
        if access_request.status != AccessRequestStatus.PENDING or access_request.resolved_at is not None:
            raise ConflictError("Access request is no longer pending")

        # Don't allow requester to approve their own request
        if access_request.requester_user_id == approver_id:
            return access_request

        # Don't allow approving a request if the reason is invalid and required
        valid, _ = await CheckForReason(
            group=access_request.requested_group,
            reason=self.approval_reason,
            members_to_add=[access_request.requester_user_id] if not access_request.request_ownership else [],
            owners_to_add=[access_request.requester_user_id] if access_request.request_ownership else [],
        ).execute_for_group()
        if not valid:
            return access_request

        # Don't allow approving a request if the requester is deleted
        requester = await db.session.get(OktaUser, access_request.requester_user_id)
        if requester is None or requester.deleted_at is not None:
            raise ResourceGoneError("The requester no longer exists")

        # Don't allow approving a request for a deleted or unmanaged group
        if access_request.active_requested_group is None:
            raise ResourceGoneError("The requested group no longer exists")
        if not can_request_access(access_request.active_requested_group, ownership=access_request.request_ownership):
            raise InvalidRequestError(UNMANAGED_GROUP_ERROR)

        # Now handled inside ModifyGroupUsers
        # self.access_request.status = AccessRequestStatus.APPROVED
        # self.access_request.resolved_at = func.now()
        # self.access_request.resolver_user_id = self.approver_id
        # self.access_request.resolution_reason = self.approval_reason
        # self.access_request.approval_ending_at = self.ending_at

        # Audit logging
        group = (
            await db.session.scalars(
                select(OktaGroup)
                .options(selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]), joinedload(AppGroup.app))
                .where(OktaGroup.deleted_at.is_(None))
                .where(OktaGroup.id == access_request.requested_group_id)
            )
        ).first()

        _ctx = get_request_context()

        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.access_approve,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": approver_id,
                    "current_user_email": approver_email,
                    "group": group,
                    "request": access_request,
                    "requester": await db.session.get(OktaUser, access_request.requester_user_id),
                }
            )
        )

        if access_request.request_ownership:
            await ModifyGroupUsers(
                group=access_request.requested_group_id,
                current_user_id=approver_id,
                users_added_ended_at=self.ending_at,
                created_reason=self.approval_reason,
                owners_to_add=[access_request.requester_user_id],
                notify=self.notify,
            ).execute()
        else:
            await ModifyGroupUsers(
                group=access_request.requested_group_id,
                current_user_id=approver_id,
                users_added_ended_at=self.ending_at,
                created_reason=self.approval_reason,
                members_to_add=[access_request.requester_user_id],
                notify=self.notify,
            ).execute()

        return access_request
