import logging
import secrets
import string
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select

from api.context import get_request_context
from api.exceptions import InvalidRequestError
from api.extensions import db
from api.models import AccessRequestStatus, AppRequest, NamedGrants, OktaUser, ServicePrincipal, Tag
from api.models.request_reviewers import get_assigned_reviewers
from api.models.tag import coalesce_ended_at
from api.operations._app_requests import (
    active_grants,
    ensure_app_name_available,
    has_member_grants,
    requester_only,
    require_app_access_reason,
    validate_app_groups,
)
from api.operations._conditional_access import apply_conditional_access, current_status
from api.operations._fan_out import defer_notification
from api.operations._requesters import load_active_requester, requester_graph, split_requester
from api.operations._service_principals import audit_ref
from api.operations.approve_app_request import ApproveAppRequest
from api.operations.reject_app_request import RejectAppRequest
from api.plugins import ConditionalAccessHook, NotificationHook, evaluate_conditional_access
from api.plugins.app_group_lifecycle import validate_app_group_lifecycle_plugin_app_config
from api.schemas import AuditLogSchema, EventType
from api.schemas.app_requests import AppRequestGroup

logger = logging.getLogger(__name__)


@dataclass
class ValidAppRequest:
    """What `CreateAppRequest.validate` loaded and checked.

    Attributes:
        requester: The active user or service principal filing the request.
        tags: The app's tags.
        owners_group: The app's owners and its owners group's members, owners defaulted.
        app_groups: The initial app groups, with their grants checked.
    """

    requester: OktaUser | ServicePrincipal
    tags: list[Tag]
    owners_group: NamedGrants
    app_groups: list[AppRequestGroup]


class CreateAppRequest:
    """Create an app request, then auto-approve, reject, or route it to its reviewers.

    The requester is a user or a service principal. A user's request that names
    no owners makes the user the app's owner; a service principal's request must
    name at least one owner, since a service principal is never made an owner.

    Raises:
        InvalidRequestError: The requester is not active; a tag, owner, or member is
            unknown; an app group name or the plugin config is invalid; a service
            principal's request names no owners; or the app's tags require an access
            justification the request lacks.
        ConflictError: The app can't be created under the requested name.
        AppGroupLifecyclePluginFilteringError: The requested plugin is not registered.
    """

    def __init__(
        self,
        *,
        requester: OktaUser | ServicePrincipal | str,
        requested_app_name: str,
        requested_app_description: str = "",
        requested_app_tags: list[str] | None = None,
        requested_owners_group: NamedGrants | None = None,
        requested_app_groups: list[AppRequestGroup] | None = None,
        requested_ownership_ending_at: datetime | None = None,
        requested_membership_ending_at: datetime | None = None,
        requested_app_group_lifecycle_plugin: str | None = None,
        requested_plugin_data: dict[str, Any] | None = None,
        request_reason: str = "",
        access_reason: str = "",
    ):
        self.id = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))
        self.requester_id = requester if isinstance(requester, str) else requester.id
        self.requested_app_name = requested_app_name
        self.requested_app_description = requested_app_description
        self.requested_app_tags = requested_app_tags or []
        self.requested_owners_group = requested_owners_group or NamedGrants()
        self.requested_app_groups = requested_app_groups or []
        self.requested_ownership_ending_at = requested_ownership_ending_at
        self.requested_membership_ending_at = requested_membership_ending_at
        self.requested_app_group_lifecycle_plugin = requested_app_group_lifecycle_plugin
        self.requested_plugin_data = requested_plugin_data or {}
        self.request_reason = request_reason
        self.access_reason = access_reason

    async def validate(self) -> ValidAppRequest:
        """Check the request without creating it, so a caller can do so before acting on it.

        Returns:
            What the check loaded, for `execute` to create the request from.

        Raises:
            The same errors as `execute`.
        """
        requester = await load_active_requester(self.requester_id)
        if requester is None:
            raise InvalidRequestError("The requester is not an active user or service principal")
        requester_user, _ = split_requester(requester)

        await ensure_app_name_available(self.requested_app_name)

        tag_ids = list(dict.fromkeys(self.requested_app_tags))
        tags = list(
            (await db.session.scalars(select(Tag).where(Tag.id.in_(tag_ids)).where(Tag.deleted_at.is_(None)))).all()
        )
        if len(tags) != len(tag_ids):
            raise InvalidRequestError("One or more tags not found")

        if self.requested_app_group_lifecycle_plugin is not None:
            plugin_errors = validate_app_group_lifecycle_plugin_app_config(
                self.requested_plugin_data, self.requested_app_group_lifecycle_plugin
            )
            if plugin_errors:
                raise InvalidRequestError(f"plugin_data: {plugin_errors}")

        owners_group = await active_grants(self.requested_owners_group)
        if not owners_group.has_owners:
            if requester_user is None:
                raise InvalidRequestError("A service principal's app request must name at least one owner")
            owners_group.owner_user_ids = [requester_user.id]
        app_groups = await validate_app_groups(self.requested_app_name, self.requested_app_groups)
        if not requester_only(owners_group, app_groups, requester_user.id if requester_user else None):
            await require_app_access_reason(
                self.requested_app_name, tag_ids, owners_group, app_groups, self.access_reason
            )
        return ValidAppRequest(requester=requester, tags=tags, owners_group=owners_group, app_groups=app_groups)

    async def execute(self) -> AppRequest:
        """Validate and create the request and return it."""
        valid = await self.validate()
        requester = valid.requester
        requester_user, requester_service_principal = split_requester(requester)

        app_request = AppRequest(
            id=self.id,
            status=AccessRequestStatus.PENDING,
            requester_user_id=requester_user.id if requester_user else None,
            requester_service_principal_id=requester_service_principal.id if requester_service_principal else None,
            requested_app_name=self.requested_app_name,
            requested_app_description=self.requested_app_description,
            requested_app_tags=[tag.id for tag in valid.tags],
            requested_owners_group=valid.owners_group,
            requested_app_groups=[group.model_dump() for group in valid.app_groups],
            requested_ownership_ending_at=coalesce_ended_at(
                Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY,
                valid.tags,
                self.requested_ownership_ending_at,
                group_is_managed=True,
            ),
            # A request without members grants no membership, so it has no membership window.
            requested_membership_ending_at=(
                coalesce_ended_at(
                    Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY,
                    valid.tags,
                    self.requested_membership_ending_at,
                    group_is_managed=True,
                )
                if has_member_grants(valid.owners_group, valid.app_groups)
                else None
            ),
            requested_app_group_lifecycle_plugin=self.requested_app_group_lifecycle_plugin,
            requested_plugin_data=self.requested_plugin_data,
            request_reason=self.request_reason,
            access_reason=self.access_reason,
        )
        db.session.add(app_request)
        await db.session.commit()
        app_request_id = app_request.id

        _ctx = get_request_context()
        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.app_request_create,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": requester.id,
                    "current_user_email": requester_user.email if requester_user else None,
                    "app_request": app_request,
                    "requester": requester_user,
                    "requester_service_principal": audit_ref(requester_service_principal),
                }
            )
        )

        if await apply_conditional_access(
            await evaluate_conditional_access(
                ConditionalAccessHook.APP_REQUEST_CREATED, app_request=app_request, requester=requester
            ),
            request_label=f"app request {app_request_id}",
            approve=lambda r: ApproveAppRequest(
                app_request=app_request_id,
                approval_reason=r.reason,
                ending_at=r.ending_at,
                membership_ending_at=r.membership_ending_at,
                notify=False,
            ).execute(),
            reject=lambda r: RejectAppRequest(
                app_request=app_request_id, rejection_reason=r.reason, notify=False
            ).execute(),
            status=lambda: current_status(AppRequest, app_request_id),
        ):
            return app_request

        approvers = await get_assigned_reviewers(app_request)
        await defer_notification(
            db.session,
            NotificationHook.ACCESS_APP_REQUEST_CREATED,
            detach=[app_request, *requester_graph(requester), *approvers],
            app_request=app_request,
            requester=requester,
            approvers=approvers,
        )
        return app_request
