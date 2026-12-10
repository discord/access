import logging
import secrets
import string
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from api.context import get_request_context
from api.exceptions import ConflictError, InvalidRequestError
from api.extensions import db
from api.models import (
    AccessRequestStatus,
    App,
    AppGroup,
    GroupRequest,
    NamedGrants,
    OktaUser,
    RoleGroup,
    ServicePrincipal,
    Tag,
)
from api.models.app_group import get_app_managers
from api.models.okta_group import is_group_name_taken
from api.models.request_reviewers import get_assigned_reviewers
from api.models.tag import coalesce_ended_at
from api.operations._active_ids import require_active_ids
from api.operations._fan_out import defer_notification
from api.operations._requesters import load_active_requester, requester_graph, split_requester
from api.operations._service_principals import audit_ref
from api.operations.approve_group_request import ApproveGroupRequest, new_group, require_access_reason
from api.operations.constraints import prospective_group
from api.operations.reject_group_request import RejectGroupRequest
from api.plugins import ConditionalAccessHook, NotificationHook, evaluate_conditional_access
from api.schemas import AuditLogSchema, EventType

logger = logging.getLogger(__name__)


@dataclass
class ValidGroupRequest:
    """What `CreateGroupRequest.validate` loaded and checked.

    Attributes:
        requester: The requesting user or service principal.
        app: The requested app, for an app group.
        tags: The requested tags.
        grants: The owners and members to grant, owners defaulted to the requester.
    """

    requester: OktaUser | ServicePrincipal
    app: App | None
    tags: list[Tag]
    grants: NamedGrants


class CreateGroupRequest:
    """Create a group request, then auto-approve, reject, or route it to its approvers.

    The requester is a user or a service principal. A user's request that names
    no owners makes the user the owner; a service principal's request must name
    at least one owner, since a service principal is never made an owner.

    Raises:
        InvalidRequestError: A named owner or member is unknown, roles are named on a
            role request, or a service principal's request names no owners.
        ConflictError: A group with the requested name already exists.
    """

    def __init__(
        self,
        *,
        requester: OktaUser | ServicePrincipal | str,
        requested_group_name: str,
        requested_group_description: str = "",
        requested_group_type: str,
        requested_app_id: str | None = None,
        requested_group_tags: list[str] | None = None,
        requested_ownership_ending_at: datetime | None = None,
        request_reason: str = "",
        requested_plugin_data: dict | None = None,
        requested_grants: NamedGrants | None = None,
        requested_membership_ending_at: datetime | None = None,
        access_reason: str = "",
    ):
        self.id = self.__generate_id()

        self.requester_id = requester if isinstance(requester, str) else requester.id

        self.requested_group_name = requested_group_name
        self.requested_group_description = requested_group_description
        self.requested_group_type = requested_group_type
        self.requested_app_id = requested_app_id
        self.requested_group_tags = requested_group_tags if requested_group_tags is not None else []
        self.requested_ownership_ending_at = requested_ownership_ending_at
        self.request_reason = request_reason
        self.requested_plugin_data = requested_plugin_data if requested_plugin_data is not None else {}
        self.requested_grants = requested_grants or NamedGrants()
        self.requested_membership_ending_at = requested_membership_ending_at
        self.access_reason = access_reason

    async def validate(self) -> ValidGroupRequest | None:
        """Check the request without creating it, so a caller can do so before acting on it.

        A caller that replaces the requester's earlier pending request calls this first, so a
        request that would fail leaves the earlier one pending.

        Returns:
            What the check loaded, or None for a request that can't be created as named.

        Raises:
            ConflictError: The group name is taken.
            InvalidRequestError: A named owner or member is unknown, a role names roles, or
                the new group's tags require an access justification the request lacks.
        """
        requester = await load_active_requester(self.requester_id)
        if requester is None:
            raise InvalidRequestError("The requester is not an active user or service principal")
        requester_user, _ = split_requester(requester)

        # Don't allow creating groups with -Owners suffix (reserved for app owner groups)
        if self.requested_group_name.endswith(f"-{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}"):
            return None

        # Validate that app_id is only provided for AppGroup type
        if self.requested_app_id is not None and self.requested_group_type != "app_group":
            return None

        # Validate that role prefix is used for all role groups and prefix is not used for other group types
        if self.requested_group_type == "role_group" and not self.requested_group_name.startswith(
            RoleGroup.ROLE_GROUP_NAME_PREFIX
        ):
            return None

        if self.requested_group_type != "role_group" and self.requested_group_name.startswith(
            RoleGroup.ROLE_GROUP_NAME_PREFIX
        ):
            return None

        # Validate that app_id is provided if type is AppGroup
        if self.requested_group_type == "app_group" and self.requested_app_id is None:
            return None

        # Validate app exists if app_id provided and desired group name prefix is correct
        app = None
        if self.requested_app_id is not None:
            app = (
                await db.session.scalars(
                    select(App).where(
                        App.id == self.requested_app_id,
                        App.deleted_at.is_(None),
                    )
                )
            ).first()

            if app is None:
                return None
            app_group_prefix = f"{AppGroup.APP_GROUP_NAME_PREFIX}{app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"
            if not self.requested_group_name.startswith(app_group_prefix):
                return None

        # Validate tags exist and load them
        tags = []
        if self.requested_group_tags:
            tags = list(
                (
                    await db.session.scalars(
                        select(Tag).where(Tag.id.in_(self.requested_group_tags)).where(Tag.deleted_at.is_(None))
                    )
                ).all()
            )
            if len(tags) != len(self.requested_group_tags):
                return None

        # Approval can never create a group whose name is taken, so refuse the
        # request now instead of leaving it for a reviewer to discover.
        if await is_group_name_taken(self.requested_group_name):
            raise ConflictError(f"A group named '{self.requested_group_name}' already exists.")

        grants = NamedGrants(
            owner_user_ids=await require_active_ids(OktaUser, self.requested_grants.owner_user_ids, "owner"),
            owner_role_ids=await require_active_ids(RoleGroup, self.requested_grants.owner_role_ids, "owner"),
            member_user_ids=await require_active_ids(OktaUser, self.requested_grants.member_user_ids, "member"),
            member_role_ids=await require_active_ids(RoleGroup, self.requested_grants.member_role_ids, "member"),
        )
        if self.requested_group_type == "role_group" and grants.role_ids:
            raise InvalidRequestError("Roles cannot be added to other Roles")
        # A request that names no owners makes its requester the owner. A service
        # principal is never an owner, so its request must name one.
        if not grants.has_owners:
            if requester_user is None:
                raise InvalidRequestError("A service principal's group request must name at least one owner")
            grants.owner_user_ids = [requester_user.id]
        # Grants beyond a user requester's own ownership need the justification the new group's tags require.
        if requester_user is None or grants != NamedGrants(owner_user_ids=[requester_user.id]):
            candidate = await prospective_group(
                new_group(
                    self.requested_group_type,
                    self.requested_group_name,
                    self.requested_group_description,
                    app.id if app else None,
                ),
                tag_ids=self.requested_group_tags,
                app_id=app.id if app else None,
            )
            await require_access_reason(candidate, grants, self.access_reason)

        return ValidGroupRequest(requester=requester, app=app, tags=tags, grants=grants)

    async def execute(self) -> GroupRequest | None:
        valid = await self.validate()
        if valid is None:
            return None
        requester, app, tags, grants = valid.requester, valid.app, valid.tags, valid.grants
        requester_user, requester_service_principal = split_requester(requester)

        # Apply tag ownership time constraints to requested_ownership_ending_at
        # Ensures that if tags have ownership time limits, they are enforced
        coalesced_ownership_ending_at = coalesce_ended_at(
            constraint_key=Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY,
            tags=tags,
            initial_ended_at=self.requested_ownership_ending_at,
            group_is_managed=True,
        )
        # A request without members grants no membership, so it has no membership window.
        coalesced_membership_ending_at = (
            coalesce_ended_at(
                constraint_key=Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY,
                tags=tags,
                initial_ended_at=self.requested_membership_ending_at,
                group_is_managed=True,
            )
            if grants.has_members
            else None
        )

        group_request = GroupRequest(
            id=self.id,
            status=AccessRequestStatus.PENDING,
            requester_user_id=requester_user.id if requester_user else None,
            requester_service_principal_id=requester_service_principal.id if requester_service_principal else None,
            requested_group_name=self.requested_group_name,
            requested_group_description=self.requested_group_description,
            requested_group_type=self.requested_group_type,
            requested_app=app,
            requested_group_tags=self.requested_group_tags,
            requested_ownership_ending_at=coalesced_ownership_ending_at,
            requested_grants=grants,
            requested_membership_ending_at=coalesced_membership_ending_at,
            request_reason=self.request_reason,
            access_reason=self.access_reason,
            requested_plugin_data=self.requested_plugin_data,
        )

        db.session.add(group_request)
        await db.session.commit()

        # If the requested group is an app group and the requester is the app owner, approve the request
        if self.requested_group_type == "app_group" and app is not None and requester_user is not None:
            # Get app owners by checking active owner app groups
            app_owner_user_ids = {u.id for u in await get_app_managers(app.id)}

            if requester_user.id in app_owner_user_ids:
                try:
                    await ApproveGroupRequest(
                        group_request=group_request,
                        approver_user=requester_user,
                        approval_reason="Requester owns parent app and can create app groups",
                        notify=False,
                        bypass_self_approval=True,
                    ).execute()
                    return group_request
                except (ConflictError, InvalidRequestError) as e:
                    # The name was taken after the check above, or a named grant can't be
                    # made (for example, a self-add the group's tags forbid); the request is
                    # already saved, so route it to reviewers like any other.
                    logger.warning("App owner auto-approval of group request %s failed: %s", group_request.id, e)

        approvers = await get_assigned_reviewers(group_request)

        # Audit logging
        _ctx = get_request_context()

        logging.getLogger("access.audit").info(
            AuditLogSchema(
                exclude=[
                    "group_request.resolution_reason",
                    "group_request.resolved_group_name",
                    "group_request.resolved_group_description",
                    "group_request.resolved_group_type",
                    "group_request.resolved_app_id",
                    "group_request.resolved_group_tags",
                    "group_request.resolved_ownership_ending_at",
                    "group_request.resolved_grants",
                    "group_request.resolved_membership_ending_at",
                ]
            ).dumps(
                {
                    "event_type": EventType.group_request_create,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": requester.id,
                    "current_user_email": requester_user.email if requester_user else None,
                    "group_request": group_request,
                    "requester": requester_user,
                    "requester_service_principal": audit_ref(requester_service_principal),
                }
            )
        )

        # Check conditional access hook
        conditional_access_responses = await evaluate_conditional_access(
            ConditionalAccessHook.GROUP_REQUEST_CREATED,
            group_request=group_request,
            requester=requester,
            app=app,
        )

        for response in conditional_access_responses:
            if response is not None:
                if response.approved:
                    try:
                        await ApproveGroupRequest(
                            group_request=group_request,
                            approval_reason=response.reason,
                            ending_at=response.ending_at,
                            membership_ending_at=response.membership_ending_at,
                            notify=False,
                        ).execute()
                    except (ConflictError, InvalidRequestError) as e:
                        logger.warning(
                            "Conditional access approval of group request %s failed: %s", group_request.id, e
                        )
                    # Approval leaves the request pending when the group can't be
                    # created as requested (e.g. its name is already taken, or the
                    # plugin's ending_at has passed); route it to reviewers like any
                    # other pending request.
                    if group_request.status == AccessRequestStatus.PENDING:
                        break
                else:
                    await RejectGroupRequest(
                        group_request=group_request,
                        rejection_reason=response.reason,
                        notify=False,
                    ).execute()

                return group_request

        # Send notification to approvers (deferred to after the response)
        await defer_notification(
            db.session,
            NotificationHook.ACCESS_GROUP_REQUEST_CREATED,
            # `app` too: hooks may read it via group_request.requested_app
            detach=[group_request, app, *requester_graph(requester), *approvers],
            group_request=group_request,
            requester=requester,
            approvers=approvers,
        )

        return group_request

    def __generate_id(self) -> str:
        """Generate a random 20 character ID like Okta IDs"""
        return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))
