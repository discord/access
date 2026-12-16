import logging

from sqlalchemy import func, or_, select

from api.context import get_request_context
from api.exceptions import ConflictError
from api.extensions import db
from api.models import AccessRequestStatus, AppGroup, GroupRequest, OktaUser, OktaUserGroupMember, ServicePrincipal
from api.models.app_group import get_access_owners
from api.models.request_reviewers import get_assigned_reviewers
from api.operations._fan_out import defer_notification
from api.operations._requesters import load_active_requester, load_requester, requester_graph, split_requester
from api.operations._service_principals import audit_ref
from api.plugins import NotificationHook
from api.schemas import AuditLogSchema, EventType


class RejectGroupRequest:
    def __init__(
        self,
        *,
        group_request: GroupRequest | str,
        rejection_reason: str = "",
        notify: bool = True,
        notify_requester: bool = True,
        current_user_id: str | OktaUser | ServicePrincipal | None = None,
    ):
        self.group_request_id = group_request if isinstance(group_request, str) else group_request.id
        self.current_user_id = (
            current_user_id.id
            if current_user_id is not None and not isinstance(current_user_id, str)
            else current_user_id
        )

        self.rejection_reason = rejection_reason
        self.notify = notify
        self.notify_requester = notify_requester

    async def execute(self) -> GroupRequest:
        # Lock the request row so a reject can't race a concurrent approve/
        # reject; both serialize on this row and the loser hits the resolved
        # guard. No-op on SQLite. `populate_existing` because callers (the
        # resolve route among them) load the request first: without it, the
        # read after the lock wait returns that cached PENDING copy, and the
        # reject overwrites an approval that committed meanwhile.
        group_request = (
            await db.session.scalars(
                select(GroupRequest)
                .where(GroupRequest.id == self.group_request_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).first()
        assert group_request is not None

        rejecter = await load_active_requester(self.current_user_id)
        # A service principal may only withdraw its own request, and only while it is active.
        withdrawing = self.current_user_id is not None and ServicePrincipal.is_service_principal_id(
            self.current_user_id
        )
        if withdrawing and (rejecter is None or not group_request.is_requested_by(rejecter.id)):
            return group_request
        rejecter_user, rejecter_service_principal = split_requester(rejecter)
        rejecter_id = rejecter.id if rejecter else None

        # Already resolved — raise rather than silently no-op so a stale/
        # concurrent rejection surfaces as a conflict instead of a success.
        if group_request.status != AccessRequestStatus.PENDING or group_request.resolved_at is not None:
            raise ConflictError("Group request is no longer pending")

        resolved_app_id = (
            group_request.resolved_app_id if group_request.resolved_app_id else group_request.requested_app_id
        )

        if rejecter_id is not None:
            is_self_rejection = group_request.is_requested_by(rejecter_id)

            if not is_self_rejection:
                access_owner_ids = {u.id for u in await get_access_owners()}
                is_global_admin = rejecter_id in access_owner_ids

                if not is_global_admin:
                    # Check app ownership if this is an app group request
                    if resolved_app_id is not None:
                        is_app_owner = (
                            await db.session.scalars(
                                select(OktaUserGroupMember)
                                .join(AppGroup, OktaUserGroupMember.group_id == AppGroup.id)
                                .where(
                                    AppGroup.app_id == resolved_app_id,
                                    AppGroup.is_owner.is_(True),
                                    AppGroup.deleted_at.is_(None),
                                    OktaUserGroupMember.user_id == rejecter_id,
                                    OktaUserGroupMember.is_owner.is_(True),
                                    or_(
                                        OktaUserGroupMember.ended_at.is_(None),
                                        OktaUserGroupMember.ended_at > func.now(),
                                    ),
                                )
                            )
                        ).first()

                        if not is_app_owner:
                            return group_request
                    else:
                        # Non-app-group request: only global admins can reject
                        return group_request

        # Audit logging
        email = rejecter_user.email if rejecter_user else None
        requester_service_principal = (
            await db.session.get(ServicePrincipal, group_request.requester_service_principal_id)
            if group_request.requester_service_principal_id is not None
            else None
        )
        _ctx = get_request_context()
        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.group_request_reject,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": rejecter_id,
                    "current_user_email": email,
                    "group_request": group_request,
                    "requester": (
                        await db.session.get(OktaUser, group_request.requester_user_id)
                        if group_request.requester_user_id is not None
                        else None
                    ),
                    "requester_service_principal": audit_ref(requester_service_principal),
                }
            )
        )

        group_request.status = AccessRequestStatus.REJECTED
        group_request.resolved_at = func.now()
        if rejecter_service_principal is not None:
            group_request.resolver_service_principal_id = rejecter_service_principal.id
        else:
            group_request.resolver_user_id = rejecter_id
        group_request.resolution_reason = self.rejection_reason

        await db.session.commit()

        # Approvers are always told the request closed. A service principal requester
        # reads the outcome from the request, so it isn't notified.
        if self.notify:
            requester = await load_requester(group_request.requester_id)

            approvers = await get_assigned_reviewers(group_request)

            await defer_notification(
                db.session,
                NotificationHook.ACCESS_GROUP_REQUEST_COMPLETED,
                detach=[group_request, *requester_graph(requester), *approvers],
                group_request=group_request,
                group=None,
                requester=requester,
                approvers=approvers,
                notify_requester=self.notify_requester and not isinstance(requester, ServicePrincipal),
            )

        return group_request
