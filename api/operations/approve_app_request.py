import logging
from datetime import UTC, datetime

from sqlalchemy import func, select

from api.context import get_request_context
from api.exceptions import ConflictError, InvalidRequestError, ResourceGoneError
from api.extensions import db
from api.models import (
    AccessRequestStatus,
    App,
    AppGroup,
    AppRequest,
    NamedGrants,
    OktaUser,
    RoleGroup,
    ServicePrincipal,
    Tag,
)
from api.models.app_group import get_access_owners
from api.models.request_reviewers import get_assigned_reviewers
from api.models.tag import coalesce_ended_at
from api.operations._active_ids import partition_active_ids
from api.operations._app_requests import (
    ensure_app_group_names_free,
    ensure_app_name_available,
    has_member_grants,
    requester_only,
    require_app_access_reason,
)
from api.operations._ending_at import KEEP, Keep, resolve_ending_at
from api.operations._fan_out import defer_notification
from api.operations._grants import GrantOutcome, carry_out_grants, fit_resolution_reason, grants_on_group
from api.operations._requesters import load_active_requester, load_requester, requester_graph, split_requester
from api.operations._service_principals import audit_ref
from api.operations.create_app import CreateApp
from api.operations.create_group import GroupDict
from api.plugins import NotificationHook
from api.schemas import AuditLogSchema, EventType
from api.schemas.app_requests import AppRequestGroup

logger = logging.getLogger(__name__)


async def _lock_app_request(app_request_id: str) -> AppRequest | None:
    """Lock and return the app request, read from the locked row, or None if it doesn't exist."""
    return (
        await db.session.scalars(
            select(AppRequest)
            .where(AppRequest.id == app_request_id)
            .with_for_update()
            # The caller may have loaded the request already; read the locked row, not that copy.
            .execution_options(populate_existing=True)
        )
    ).first()


class ApproveAppRequest:
    """Approve a pending app request: create the app, its owners group, and its initial
    app groups, and grant the owners and members the request names.

    The app's owners own its owners group; members the request names for that group
    are granted separately. Only Access admins approve app requests; with no
    approver, a conditional-access plugin is approving it.

    The approval is saved with the app, on `CreateApp`'s first commit, so a
    concurrent withdrawal or rejection gets a 409. A failure before that leaves the
    request pending. A failure after it leaves the request approved and linked to
    the app, with the failure noted in its resolution reason, and still audits and
    notifies the approval; the app may then need an admin to finish it.

    Args:
        app_request: The request or its id.
        approver_user: The approving Access admin, or None for a plugin approval.
        approval_reason: Recorded as the resolution reason.
        ending_at: Caps the owner grants; it never extends them.
        membership_ending_at: Caps the member grants; it never extends them.
        approver_ownership_ending_at: The approver's end date for the owner grants, None for
            indefinite, or `KEEP` for the requested one.
        approver_membership_ending_at: The same for the member grants.
        notify: Whether to send notifications.

    Raises:
        ResourceGoneError: The request does not exist.
        ConflictError: The request is no longer pending, its requester is no longer
            active, the app can't be created under its name, or a group already has
            the name of an initial app group.
        InvalidRequestError: An end date has passed, none of the named app owners is
            still active, the plugin config no longer validates, or the app's tags
            require an access justification the request lacks. Other named users and
            roles that are no longer active are skipped and noted in the resolution reason.
        AppGroupLifecyclePluginFilteringError: The requested plugin is no longer registered.
    """

    def __init__(
        self,
        *,
        app_request: AppRequest | str,
        approver_user: OktaUser | str | None = None,
        approval_reason: str = "",
        ending_at: datetime | None = None,
        membership_ending_at: datetime | None = None,
        approver_ownership_ending_at: datetime | None | Keep = KEEP,
        approver_membership_ending_at: datetime | None | Keep = KEEP,
        notify: bool = True,
    ):
        self.app_request_id = app_request if isinstance(app_request, str) else app_request.id
        self.approver_user_id = approver_user if not isinstance(approver_user, OktaUser) else approver_user.id
        self.approval_reason = approval_reason
        self.ending_at = ending_at
        self.membership_ending_at = membership_ending_at
        self.approver_ownership_ending_at = approver_ownership_ending_at
        self.approver_membership_ending_at = approver_membership_ending_at
        self.notify = notify

    async def execute(self) -> AppRequest:
        """Approve the request and return it, or return it unchanged when the approver may not approve it."""
        app_request = await _lock_app_request(self.app_request_id)
        if app_request is None:
            raise ResourceGoneError("App request not found")
        if app_request.status != AccessRequestStatus.PENDING or app_request.resolved_at is not None:
            raise ConflictError("App request is no longer pending")
        app_request_id = app_request.id

        approver: OktaUser | None = None
        if self.approver_user_id is not None:
            approver = (
                await db.session.scalars(
                    select(OktaUser).where(OktaUser.id == self.approver_user_id).where(OktaUser.deleted_at.is_(None))
                )
            ).first()
            if approver is None or approver.id not in {u.id for u in await get_access_owners()}:
                return app_request
            if app_request.is_requested_by(approver.id):
                return app_request

        requester = await load_active_requester(app_request.requester_id)
        if requester is None:
            raise ConflictError("The requester is no longer active")
        requester_user, _ = split_requester(requester)

        app_groups = [AppRequestGroup.model_validate(group) for group in app_request.requested_app_groups]
        tags = list(
            (
                await db.session.scalars(
                    select(Tag).where(Tag.id.in_(app_request.requested_app_tags)).where(Tag.deleted_at.is_(None))
                )
            ).all()
        )

        # Users and roles named in the request may have been deleted since. They are
        # skipped and the resolution reason says so, rather than leaving a request
        # nobody can approve; the app still needs one active owner.
        departed: list[str] = []

        async def active(grants: NamedGrants) -> NamedGrants:
            result = NamedGrants()
            for field, model, kind in (
                ("owner_user_ids", OktaUser, "user"),
                ("owner_role_ids", RoleGroup, "role"),
                ("member_user_ids", OktaUser, "user"),
                ("member_role_ids", RoleGroup, "role"),
            ):
                kept, gone = await partition_active_ids(model, getattr(grants, field))
                setattr(result, field, kept)
                departed.extend(f"{kind} {i}" for i in gone)
            return result

        owners_group = await active(app_request.requested_owners_group)
        if not owners_group.has_owners:
            raise InvalidRequestError("None of the app owners this request names is still active")
        app_groups = [group.model_copy(update={"grants": await active(group.grants)}) for group in app_groups]

        # Every group of a new app carries exactly the app's tags, so the tag limits
        # capping each grant are known before anything is created.
        ownership_ending_at = coalesce_ended_at(
            Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY,
            tags,
            resolve_ending_at(
                self.approver_ownership_ending_at, app_request.requested_ownership_ending_at, self.ending_at
            ),
            group_is_managed=True,
        )
        membership_ending_at = (
            coalesce_ended_at(
                Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY,
                tags,
                resolve_ending_at(
                    self.approver_membership_ending_at,
                    app_request.requested_membership_ending_at,
                    self.membership_ending_at,
                ),
                group_is_managed=True,
            )
            if has_member_grants(owners_group, app_groups)
            else None
        )
        now = datetime.now(UTC)
        if ownership_ending_at is not None and ownership_ending_at.replace(tzinfo=UTC) <= now:
            raise InvalidRequestError(
                "The ownership window for this request has already passed. Set an ownership end date when approving it."
            )
        if membership_ending_at is not None and membership_ending_at.replace(tzinfo=UTC) <= now:
            raise InvalidRequestError(
                "The membership window for this request has already passed. "
                "Set a membership end date when approving it."
            )

        # The app or its group names may have been claimed since the request was filed.
        await ensure_app_name_available(app_request.requested_app_name)
        await ensure_app_group_names_free([group.name for group in app_groups])

        # A request making only its requester the app's owner records the request
        # reason; any other grant records the request's access justification.
        created_reason = (
            f"App request approved: {app_request.request_reason}"
            if requester_only(owners_group, app_groups, requester_user.id if requester_user else None)
            else app_request.access_reason
        )
        await require_app_access_reason(
            app_request.requested_app_name, app_request.requested_app_tags, owners_group, app_groups, created_reason
        )

        approver_id = approver.id if approver else None
        approver_email = approver.email if approver else None
        additional_app_groups: list[GroupDict] = [
            {"name": group.name, "description": group.description} for group in app_groups
        ]
        # Resolved on the locked request before anything commits. CreateApp's first commit saves it with
        # the app and releases the lock, so a withdrawal or rejection arriving after that finds it approved.
        app_request.status = AccessRequestStatus.APPROVED
        app_request.resolved_at = func.now()
        app_request.resolver_user_id = approver_id
        app_request.resolved_ownership_ending_at = ownership_ending_at
        app_request.resolved_membership_ending_at = membership_ending_at
        new_app = App(
            name=app_request.requested_app_name,
            description=app_request.requested_app_description,
            created_by_service_principal_id=app_request.requester_service_principal_id,
        )
        create_app = CreateApp(
            app=new_app,
            tags=app_request.requested_app_tags,
            additional_app_groups=additional_app_groups,
            app_group_lifecycle_plugin=app_request.requested_app_group_lifecycle_plugin,
            plugin_data=app_request.requested_plugin_data or None,
            current_user_id=approver_id,
        )
        # Assigned by CreateApp, and read now since a rollback below expires the instance.
        new_app_id = new_app.id
        outcome = GrantOutcome()
        failure_note = ""
        try:
            try:
                created_app = await create_app.execute()
            except ValueError as e:
                raise InvalidRequestError(str(e)) from e
            # CreateApp returns an existing app of the same name rather than failing, so an app created
            # since the check above (by a concurrent approval, say) must not receive this request's grants.
            if created_app.id != new_app_id:
                raise ConflictError(f"An app named {app_request.requested_app_name} already exists")

            app_groups_by_name = {
                g.name.lower(): g
                for g in (
                    await db.session.scalars(
                        select(AppGroup).where(AppGroup.app_id == new_app_id).where(AppGroup.deleted_at.is_(None))
                    )
                ).all()
            }
            owners_group_id = next(g for g in app_groups_by_name.values() if g.is_owner).id
            group_ids = {group.name: app_groups_by_name[group.name.lower()].id for group in app_groups}
            # The checks above leave no existing group for the app to absorb, so it created every one of its groups.
            if app_request.requester_service_principal_id is not None:
                for created in app_groups_by_name.values():
                    created.created_by_service_principal_id = app_request.requester_service_principal_id
                await db.session.commit()

            grant_options = {
                "ownership_ending_at": ownership_ending_at,
                "membership_ending_at": membership_ending_at,
                "current_user_id": approver_id,
                "created_reason": created_reason or f"App request approved: {app_request.request_reason}",
                "notify": self.notify,
            }
            grants = grants_on_group(owners_group_id, owners_group, label_prefix="app owners group ", **grant_options)
            for group in app_groups:
                grants += grants_on_group(
                    group_ids[group.name], group.grants, label_prefix=f"{group.name} ", **grant_options
                )
            outcome = await carry_out_grants(grants, f"app request {app_request_id}")
        except Exception:
            await db.session.rollback()
            # The approval is saved with the app on CreateApp's first commit. Without the app, nothing was
            # saved and the request is still pending, to approve again.
            if (await db.session.scalars(select(App.id).where(App.id == new_app_id))).first() is None:
                raise
            # Past that commit the request stays approved, so the record says what wasn't done and
            # the approval is still audited and notified.
            logger.exception("App request %s was approved, but creating its app failed partway", app_request_id)
            failure_note = " (Creating the app failed partway, see logs: it may be missing groups or grants)"

        # A rollback expired the request, and the lock has been released since, so re-read it locked.
        app_request = await _lock_app_request(app_request_id)
        assert app_request is not None
        app_request.resolution_reason = fit_resolution_reason(
            self.approval_reason,
            outcome,
            f" (Skipped, no longer active: {'; '.join(departed)})" if departed else "",
            failure_note,
        )
        app_request.approved_app_id = new_app_id
        await db.session.commit()

        # Logged once the app exists and its grants are made. The requester is read
        # again, since a failed grant rolled the session back.
        requester_user, requester_service_principal = split_requester(
            await load_active_requester(app_request.requester_id)
        )
        _ctx = get_request_context()
        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.app_request_approve,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": approver_id,
                    "current_user_email": approver_email,
                    "app_request": app_request,
                    "requester": requester_user,
                    "requester_service_principal": audit_ref(requester_service_principal),
                }
            )
        )

        # Approvers are always told the request closed. A service principal requester
        # reads the outcome from the request, so it isn't notified.
        if self.notify:
            approved_app = await db.session.get(App, new_app_id)
            requester = await load_requester(app_request.requester_id)
            approvers = await get_assigned_reviewers(app_request)
            await defer_notification(
                db.session,
                NotificationHook.ACCESS_APP_REQUEST_COMPLETED,
                detach=[app_request, approved_app, *requester_graph(requester), *approvers],
                app_request=app_request,
                app=approved_app,
                requester=requester,
                approvers=approvers,
                notify_requester=not isinstance(requester, ServicePrincipal),
            )

        return app_request
