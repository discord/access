import copy
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload, selectin_polymorphic

from api.context import get_request_context
from api.exceptions import ConflictError, InvalidRequestError
from api.extensions import db
from api.models import (
    AccessRequestStatus,
    App,
    AppGroup,
    GroupRequest,
    NamedGrants,
    OktaGroup,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    ServicePrincipal,
    Tag,
)
from api.models.app_group import get_access_owners
from api.models.okta_group import is_group_name_taken
from api.models.request_reviewers import get_assigned_reviewers
from api.models.tag import effective_ended_at
from api.operations._active_ids import require_active_ids
from api.operations._ending_at import KEEP, Keep, resolve_ending_at
from api.operations._fan_out import defer_notification
from api.operations._grants import GrantOutcome, carry_out_grants, fit_resolution_reason, grants_on_group
from api.operations._requesters import load_active_requester, load_requester, requester_graph, split_requester
from api.operations._service_principals import audit_ref
from api.operations.constraints import CheckForReason, CheckForSelfAdd, prospective_group
from api.operations.create_group import CreateGroup
from api.plugins import NotificationHook
from api.routers._eager import effective_constraint_options
from api.schemas import AuditLogSchema, EventType

logger = logging.getLogger(__name__)


class ApproveGroupRequest:
    """Approve a pending group request: create the group and grant its owners and members.

    Args:
        group_request: The request or its id.
        approver_user: The approving user, or None for a conditional-access plugin approval.
        approval_reason: Recorded as the resolution reason.
        ending_at: Caps the owner grants; it never extends them.
        membership_ending_at: Caps the member grants; it never extends them.
        notify: Whether to send notifications.
        bypass_self_approval: Let the requester approve their own request (app-owner auto-approval).
            Grants the group's tags forbid the approver from adding to themself are skipped
            instead of failing the approval.
        grants: Replaces the owners and members the request names, or None to keep them.
        ownership_ending_at: The approver's end date for the owner grants, None for
            indefinite, or `KEEP` for the one already resolved on the request, else the
            requested one.
        membership_ending_at_choice: The same for the member grants.
        access_reason: The approver's access justification, replacing the request's, or None to
            keep it. Lets an approver who adds grants, or whose tags require a reason, supply one.

    Raises:
        ConflictError: The request is no longer pending, its requester is no longer active,
            or its group name is taken.
        InvalidRequestError: The approver is not an active user, or the request can't be
            carried out as resolved, for example because
            an end date has passed, no owner is named, or a grant is blocked by the new
            group's self-add or reason constraints.
    """

    def __init__(
        self,
        *,
        group_request: GroupRequest | str,
        approver_user: OktaUser | str | None = None,
        approval_reason: str = "",
        ending_at: datetime | None = None,
        membership_ending_at: datetime | None = None,
        notify: bool = True,
        bypass_self_approval: bool = False,
        grants: NamedGrants | None = None,
        ownership_ending_at: datetime | None | Keep = KEEP,
        membership_ending_at_choice: datetime | None | Keep = KEEP,
        access_reason: str | None = None,
    ):
        self.group_request_id = group_request if isinstance(group_request, str) else group_request.id
        self.approver_user_id = (
            approver_user.id if approver_user is not None and not isinstance(approver_user, str) else approver_user
        )

        self.approval_reason = approval_reason
        self.ending_at = ending_at
        self.membership_ending_at = membership_ending_at
        self.notify = notify
        self.bypass_self_approval = bypass_self_approval
        self.grants = grants
        self.ownership_ending_at = ownership_ending_at
        self.membership_ending_at_choice = membership_ending_at_choice
        self.access_reason = access_reason

    async def execute(self) -> GroupRequest | None:
        # Lock the request row for the transaction so concurrent approvers
        # can't both pass the pending-state guard and double-create the group.
        # `of=` keeps FOR UPDATE off the joinedload's nullable outer-join side
        # (Postgres rejects that); no-op on SQLite.
        group_request = (
            await db.session.scalars(
                select(GroupRequest)
                .options(joinedload(GroupRequest.active_requester))
                .where(GroupRequest.id == self.group_request_id)
                .with_for_update(of=GroupRequest)
                # The caller may have loaded the request already; read the locked row, not that copy.
                .execution_options(populate_existing=True)
            )
        ).first()

        approver_id: str | None = None
        if self.approver_user_id is None:
            approver_email = None
        else:
            approver = (
                await db.session.scalars(
                    select(OktaUser).where(OktaUser.id == self.approver_user_id).where(OktaUser.deleted_at.is_(None))
                )
            ).first()
            # A service principal, or a user since deleted, can't approve anything.
            if approver is None:
                raise InvalidRequestError("Only an active user can approve a group request")
            approver_id = approver.id
            approver_email = approver.email

        # Guard against missing group_request
        if group_request is None:
            return None

        # Don't allow approving a request that is already resolved. Raise
        # rather than silently no-op so a stale/concurrent approval surfaces
        # as a conflict instead of looking like a success.
        if group_request.status != AccessRequestStatus.PENDING or group_request.resolved_at is not None:
            raise ConflictError("Group request is no longer pending")

        # Don't allow requester to approve their own request
        if group_request.is_requested_by(approver_id) and not self.bypass_self_approval:
            return group_request

        # Don't allow approving a request whose requester is deleted.
        requester = await load_active_requester(group_request.requester_id)
        if requester is None:
            raise ConflictError("The requester is no longer active")
        requester_user, _ = split_requester(requester)

        # Resolve group fields: use resolved_* if set, otherwise fall back to requested_*
        resolved_name = (
            group_request.resolved_group_name
            if group_request.resolved_group_name
            else group_request.requested_group_name
        )
        resolved_description = (
            group_request.resolved_group_description
            if group_request.resolved_group_description
            else group_request.requested_group_description
        )
        resolved_type = (
            group_request.resolved_group_type
            if group_request.resolved_group_type
            else group_request.requested_group_type
        )
        resolved_app_id = (
            group_request.resolved_app_id if group_request.resolved_app_id else group_request.requested_app_id
        )
        resolved_tags = (
            group_request.resolved_group_tags
            if group_request.resolved_group_tags
            else group_request.requested_group_tags
        )
        resolved_plugin_data = (
            group_request.resolved_plugin_data
            if group_request.resolved_plugin_data
            else group_request.requested_plugin_data
        )

        # The approver's end dates, capped by a conditional-access plugin's, hoisted
        # here so they can be validated before anything is created.
        resolved_ownership_ending_at = resolve_ending_at(
            self.ownership_ending_at,
            group_request.resolved_ownership_ending_at or group_request.requested_ownership_ending_at,
            self.ending_at,
        )
        # Refuse to approve into an ownership window that has already closed.
        # Nothing downstream clamps it: effective_ended_at only ever moves the date
        # earlier, so a past value reaches ModifyGroupUsers and writes an ownership
        # row that is expired on arrival. get_group_managers filters on ended_at, so
        # the new group would have no owners at all, and its future approvals would
        # silently route to the app owner or an Access admin instead of the person
        # who asked for it.
        #
        # This is reachable three ways: any client that omits resolved_ownership_ending_at
        # (which keeps the requested date), an approver leaving the custom date
        # prefilled with the original — already past — date, or a conditional-access
        # plugin returning a past `ending_at`. Failing loudly makes the approver name
        # a window they mean, which is the only safe default: the alternatives
        # silently grant either nothing or more than was asked.
        if resolved_ownership_ending_at is not None and resolved_ownership_ending_at <= datetime.now(UTC):
            raise InvalidRequestError(
                "The ownership window for this request has already passed. Set an ownership end date when approving it."
            )

        # The same for the member grants; its expiry is checked once they are known below.
        resolved_membership_ending_at = resolve_ending_at(
            self.membership_ending_at_choice,
            group_request.resolved_membership_ending_at or group_request.requested_membership_ending_at,
            self.membership_ending_at,
        )

        # authorization: no approver means a conditional-access plugin approved the
        # request (see `ConditionalAccessPluginSpec.group_request_created`), and that
        # operator-installed plugin stands in for the approval tiers below. The resolve
        # route always passes the calling user, so a person never reaches this path.
        access_owner_ids = {u.id for u in await get_access_owners()}
        may_approve_any = approver_id is None or approver_id in access_owner_ids

        if not may_approve_any:
            type_changed = resolved_type != group_request.requested_group_type
            app_changed = resolved_app_id != group_request.requested_app_id
            if type_changed or app_changed:
                return group_request

        if resolved_app_id is not None:
            # App group request: admins OR owners of that specific app can approve
            if not may_approve_any:
                is_app_owner = (
                    await db.session.scalars(
                        select(OktaUserGroupMember)
                        .join(AppGroup, OktaUserGroupMember.group_id == AppGroup.id)
                        .where(
                            AppGroup.app_id == resolved_app_id,
                            AppGroup.is_owner.is_(True),
                            AppGroup.deleted_at.is_(None),
                            OktaUserGroupMember.user_id == approver_id,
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
            # okta_group / role_group request: only admins can approve
            if not may_approve_any:
                return group_request

        # Validation
        if resolved_type != "app_group" and resolved_name.startswith(AppGroup.APP_GROUP_NAME_PREFIX):
            return group_request

        if resolved_type != "role_group" and resolved_name.startswith(RoleGroup.ROLE_GROUP_NAME_PREFIX):
            return group_request

        if resolved_type == "app_group" and resolved_name.endswith(
            f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}"
        ):
            return group_request

        named = self.grants if self.grants is not None else group_request.requested_grants
        # A request saved without owners (one filed by an older release mid-deploy, say)
        # makes its requester the owner, as creating one does.
        if self.grants is None and not named.has_owners and group_request.requester_user_id is not None:
            named = NamedGrants(
                owner_user_ids=[group_request.requester_user_id],
                member_user_ids=named.member_user_ids,
                member_role_ids=named.member_role_ids,
            )
        grants = NamedGrants(
            owner_user_ids=await require_active_ids(OktaUser, named.owner_user_ids, "owner"),
            owner_role_ids=await require_active_ids(RoleGroup, named.owner_role_ids, "owner"),
            member_user_ids=await require_active_ids(OktaUser, named.member_user_ids, "member"),
            member_role_ids=await require_active_ids(RoleGroup, named.member_role_ids, "member"),
        )
        if not grants.has_owners:
            raise InvalidRequestError("A group request must name at least one owner")
        if resolved_type == "role_group" and grants.role_ids:
            raise InvalidRequestError("Roles cannot be added to other Roles")
        # A request without members grants no membership, so it has no membership window.
        if not grants.has_members:
            resolved_membership_ending_at = None
        elif resolved_membership_ending_at is not None and resolved_membership_ending_at <= datetime.now(UTC):
            raise InvalidRequestError(
                "The membership window for this request has already passed. "
                "Set a membership end date when approving it."
            )

        # A request making only its requester the owner records the request reason, as
        # it always has; any other grant records the request's access justification.
        requester_only = requester_user is not None and grants == NamedGrants(owner_user_ids=[requester_user.id])
        access_reason = self.access_reason if self.access_reason is not None else group_request.access_reason
        created_reason = f"Group request approved: {group_request.request_reason}" if requester_only else access_reason

        # Check the grants against the new group's self-add and reason constraints
        # before anything is created, with the same checks each grant runs. App-owner
        # auto-approval skips a blocked self-add instead: the requester already
        # manages the group through the app.
        candidate = await prospective_group(
            new_group(resolved_type, resolved_name, resolved_description, resolved_app_id),
            tag_ids=resolved_tags,
            app_id=resolved_app_id if resolved_type == "app_group" else None,
        )

        async def self_add_allowed(valid: bool, message: str) -> bool:
            if valid:
                return True
            if not self.bypass_self_approval:
                raise InvalidRequestError(message)
            return False

        if grants.owner_user_ids and not await self_add_allowed(
            *await CheckForSelfAdd(
                group=candidate, current_user=approver_id, owners_to_add=grants.owner_user_ids
            ).execute_for_group()
        ):
            grants.owner_user_ids = [u for u in grants.owner_user_ids if u != approver_id]
        if grants.member_user_ids and not await self_add_allowed(
            *await CheckForSelfAdd(
                group=candidate, current_user=approver_id, members_to_add=grants.member_user_ids
            ).execute_for_group()
        ):
            grants.member_user_ids = [u for u in grants.member_user_ids if u != approver_id]
        grants.owner_role_ids = [
            r
            for r in grants.owner_role_ids
            if await self_add_allowed(
                *await CheckForSelfAdd(group=r, current_user=approver_id, owners_to_add=[candidate]).execute_for_role()
            )
        ]
        grants.member_role_ids = [
            r
            for r in grants.member_role_ids
            if await self_add_allowed(
                *await CheckForSelfAdd(group=r, current_user=approver_id, members_to_add=[candidate]).execute_for_role()
            )
        ]
        await require_access_reason(candidate, grants, created_reason)

        # Raise rather than leave the request pending: otherwise the approver sees a
        # successful response for an approval that created nothing.
        if await is_group_name_taken(resolved_name):
            raise ConflictError(
                f"A group named '{resolved_name}' already exists. Reject this request, "
                "or approve it under a different name."
            )

        # Resolve the plugin config the new group will carry, and re-validate it here
        # with the rest of the validation: the app or its plugin config may have
        # changed since the request was filed, so this can legitimately fail, and
        # failing here is before the group is created.
        new_group_plugin_data: dict[str, Any] = {}
        if resolved_type == "app_group" and resolved_plugin_data:
            resolved_app = await db.session.get(App, resolved_app_id)
            plugin_id = resolved_app.app_group_lifecycle_plugin if resolved_app is not None else None
            if plugin_id is None:
                logger.warning(
                    "Group request %s carried plugin_data, "
                    "but app %s has no app_group_lifecycle_plugin; "
                    "dropping the supplied config.",
                    group_request.id,
                    resolved_app_id,
                )
            else:
                from api.plugins.app_group_lifecycle import (
                    validate_app_group_lifecycle_plugin_group_config,
                )

                plugin_errors = validate_app_group_lifecycle_plugin_group_config(
                    resolved_plugin_data,
                    plugin_id,
                )
                if plugin_errors:
                    raise ValueError(f"plugin_data: {plugin_errors}")
                # Deep-copy so the created group and the persisted request don't share
                # nested plugin_data objects: the group_created hook may mutate the
                # group's copy (e.g. writing status), which must not leak back into the
                # immutable request record.
                new_group_plugin_data = copy.deepcopy(resolved_plugin_data)

        # CreateGroup commits the new group, and that commit ends the
        # FOR UPDATE lock taken above. A second approver is waiting on
        # that lock (two owners, or one Approve submitted twice). The
        # request has to already be approved in that commit, or the
        # waiter creates a second group with this name.
        group_request.status = AccessRequestStatus.APPROVED
        group_request.resolved_at = datetime.now(UTC)
        group_request.resolver_user_id = approver_id
        # CreateGroup commits this row before the grants run. The column is 1024
        # characters, so the raw reason cannot wait for the later fit. Flush so a
        # read of this row in the same transaction sees the approved status.
        group_request.resolution_reason = fit_resolution_reason(self.approval_reason, GrantOutcome())
        await db.session.flush()

        group_to_create = new_group(resolved_type, resolved_name, resolved_description, resolved_app_id)
        # Carry the config resolved and validated above onto the group so the
        # group_created hook (fired inside CreateGroup) sees it.
        if new_group_plugin_data:
            group_to_create.plugin_data = new_group_plugin_data

        group_to_create.created_by_service_principal_id = group_request.requester_service_principal_id

        created_group: AppGroup | OktaGroup | RoleGroup = await CreateGroup(
            group=group_to_create,
            tags=resolved_tags,
            current_user_id=approver_id,
        ).execute()

        # Check tags on created group for ownership length constraints including propagated app tags
        created_group_with_tags = (
            await db.session.scalars(
                select(OktaGroup)
                .options(
                    selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]),
                    *effective_constraint_options(),
                )
                .where(OktaGroup.id == created_group.id)
                .where(OktaGroup.deleted_at.is_(None))
            )
        ).first()
        assert created_group_with_tags is not None

        coalesced_ownership_ending_at = effective_ended_at(
            Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY, created_group_with_tags, resolved_ownership_ending_at
        )
        coalesced_membership_ending_at = (
            effective_ended_at(
                Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY, created_group_with_tags, resolved_membership_ending_at
            )
            if grants.has_members
            else None
        )

        created_group_id = created_group.id
        group_request_id = group_request.id
        outcome = await carry_out_grants(
            grants_on_group(
                created_group_id,
                grants,
                ownership_ending_at=coalesced_ownership_ending_at,
                membership_ending_at=coalesced_membership_ending_at,
                current_user_id=approver_id,
                created_reason=created_reason or f"Group request approved: {group_request.request_reason}",
                notify=self.notify,
            ),
            f"group request {group_request_id}",
        )

        # A failed grant rolled the session back, so re-read the request before resolving it.
        reloaded = await db.session.get(GroupRequest, group_request_id)
        assert reloaded is not None
        group_request = reloaded
        group_request.resolved_ownership_ending_at = coalesced_ownership_ending_at
        group_request.resolved_membership_ending_at = coalesced_membership_ending_at
        group_request.resolved_grants = outcome.granted
        group_request.resolved_access_reason = access_reason

        group_request.status = AccessRequestStatus.APPROVED
        group_request.resolved_at = func.now()
        group_request.resolver_user_id = approver_id
        group_request.resolution_reason = fit_resolution_reason(self.approval_reason, outcome)
        group_request.approved_group_id = created_group_id

        await db.session.commit()

        # Logged once the grants are made, so the entry records what was granted. A
        # failed grant rolled the session back, so the requester is read again.
        audit_user, audit_service_principal = split_requester(await load_active_requester(group_request.requester_id))
        _ctx = get_request_context()
        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.group_request_approve,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": approver_id,
                    "current_user_email": approver_email,
                    "group_request": group_request,
                    "requester": audit_user,
                    "requester_service_principal": audit_ref(audit_service_principal),
                }
            )
        )

        # Approvers are always told the request closed. A service principal requester
        # reads the outcome from the request, so it isn't notified.
        if self.notify:
            created_group = (
                await db.session.scalars(
                    select(OktaGroup)
                    .options(selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]))
                    .where(OktaGroup.id == created_group_id)
                )
            ).one()
            requester = await load_requester(group_request.requester_id)
            # Same as before the commit: a group request's levels are the requested
            # app's owners and Access admins, which creating the group leaves unchanged.
            approvers = await get_assigned_reviewers(group_request)
            await defer_notification(
                db.session,
                NotificationHook.ACCESS_GROUP_REQUEST_COMPLETED,
                detach=[group_request, created_group, *requester_graph(requester), *approvers],
                group_request=group_request,
                group=created_group,
                requester=requester,
                approvers=approvers,
                notify_requester=not isinstance(requester, ServicePrincipal),
            )

        return group_request


def new_group(group_type: str, name: str, description: str, app_id: str | None) -> OktaGroup:
    """Build an unsaved group for a group request.

    Args:
        group_type: "okta_group", "role_group", or "app_group".
        name: The group's name.
        description: The group's description.
        app_id: The app, for an app group.

    Returns:
        An `OktaGroup`, `RoleGroup`, or `AppGroup`.
    """
    if group_type == "role_group":
        return RoleGroup(name=name, description=description)
    if group_type == "app_group":
        return AppGroup(name=name, description=description, app_id=app_id)
    return OktaGroup(name=name, description=description)


async def require_access_reason(group: OktaGroup, grants: NamedGrants, reason: str) -> None:
    """Check that `reason` satisfies the reason constraints `grants` meet on `group`.

    Runs the same `CheckForReason` checks each grant runs when it is made.

    Args:
        group: The group to grant on; an unsaved one from `prospective_group` for a new group.
        grants: The owners and members to grant.
        reason: The reason the grants will record.

    Raises:
        InvalidRequestError: A grant needs a reason and `reason` is blank.
    """
    checks = [
        CheckForReason(
            group=group, reason=reason, owners_to_add=grants.owner_user_ids, members_to_add=grants.member_user_ids
        ).execute_for_group(),
        *(
            CheckForReason(group=r, reason=reason, owners_to_add=[group]).execute_for_role()
            for r in grants.owner_role_ids
        ),
        *(
            CheckForReason(group=r, reason=reason, members_to_add=[group]).execute_for_role()
            for r in grants.member_role_ids
        ),
    ]
    for check in checks:
        valid, message = await check
        if not valid:
            raise InvalidRequestError(f"{message}. Give an access justification for the owners and members it names.")
