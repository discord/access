import datetime
import logging
from enum import StrEnum
from typing import Any

import pluggy

from api.models import (
    AccessRequest,
    App,
    AppRequest,
    DeletionRequest,
    GroupRequest,
    OktaGroup,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
    RoleRequest,
    ServicePrincipal,
)
from api.plugins._async_dispatch import run_hooks_to_completion, verify_async_impls, verify_known_hooks
from api.plugins.metrics_reporter import get_metrics_reporter_hook

notification_plugin_name = "access_notifications"
hookspec = pluggy.HookspecMarker(notification_plugin_name)
hookimpl = pluggy.HookimplMarker(notification_plugin_name)

_cached_notification_hook: pluggy.HookRelay | None = None

logger = logging.getLogger(__name__)


class NotificationHook(StrEnum):
    """Notification hook names. Each value is the pluggy hook attribute name, so a
    member can be passed straight to ``getattr(hook_relay, member)``."""

    ACCESS_REQUEST_CREATED = "access_request_created"
    ACCESS_REQUEST_COMPLETED = "access_request_completed"
    ACCESS_EXPIRING_USER = "access_expiring_user"
    ACCESS_EXPIRING_OWNER = "access_expiring_owner"
    ACCESS_EXPIRING_ROLE_OWNER = "access_expiring_role_owner"
    ACCESS_ROLE_REQUEST_CREATED = "access_role_request_created"
    ACCESS_ROLE_REQUEST_COMPLETED = "access_role_request_completed"
    ACCESS_GROUP_REQUEST_CREATED = "access_group_request_created"
    ACCESS_GROUP_REQUEST_COMPLETED = "access_group_request_completed"
    ACCESS_APP_REQUEST_CREATED = "access_app_request_created"
    ACCESS_APP_REQUEST_COMPLETED = "access_app_request_completed"
    ACCESS_DELETION_REQUEST_CREATED = "access_deletion_request_created"
    ACCESS_DELETION_REQUEST_COMPLETED = "access_deletion_request_completed"


# hook -> (metric name, static tags) recorded once the hook fans out
# successfully. Kept here (not at call sites) so the "sent" accounting lives
# next to the spec it measures.
_SENT_METRICS: dict[NotificationHook, tuple[str, dict[str, str] | None]] = {
    NotificationHook.ACCESS_REQUEST_CREATED: ("notifications.access_request_created.sent", None),
    NotificationHook.ACCESS_REQUEST_COMPLETED: ("notifications.access_request_completed.sent", None),
    NotificationHook.ACCESS_EXPIRING_USER: ("notifications.expiring_access.sent", {"kind": "user"}),
    NotificationHook.ACCESS_EXPIRING_OWNER: ("notifications.expiring_access.sent", {"kind": "owner"}),
    NotificationHook.ACCESS_EXPIRING_ROLE_OWNER: ("notifications.expiring_access.sent", {"kind": "role_owner"}),
    NotificationHook.ACCESS_ROLE_REQUEST_CREATED: ("notifications.role_request_created.sent", None),
    NotificationHook.ACCESS_ROLE_REQUEST_COMPLETED: ("notifications.role_request_completed.sent", None),
    NotificationHook.ACCESS_GROUP_REQUEST_CREATED: ("notifications.group_request_created.sent", None),
    NotificationHook.ACCESS_GROUP_REQUEST_COMPLETED: ("notifications.group_request_completed.sent", None),
    NotificationHook.ACCESS_APP_REQUEST_CREATED: ("notifications.app_request_created.sent", None),
    NotificationHook.ACCESS_APP_REQUEST_COMPLETED: ("notifications.app_request_completed.sent", None),
    NotificationHook.ACCESS_DELETION_REQUEST_CREATED: ("notifications.deletion_request_created.sent", None),
    NotificationHook.ACCESS_DELETION_REQUEST_COMPLETED: ("notifications.deletion_request_completed.sent", None),
}


async def _record_sent(metric_name: str, tags: dict[str, str] | None = None) -> None:
    try:
        coros = get_metrics_reporter_hook().record_counter(metric_name=metric_name, value=1, tags=tags)
    except Exception:
        logger.exception("Failed to record %s metric", metric_name)
        return
    await run_hooks_to_completion(coros, context=f"metrics record_counter {metric_name}")


class NotificationPluginSpec:
    """Notification hook specifications.

    **The ORM instances passed to the request-path hooks are read-only, detached
    snapshots.** Every request-path notification — the `*_created` and
    `*_completed` hooks for access, role, and group requests — is dispatched from
    a post-response background task, i.e. *after* the request's DB session has
    been committed and torn down, so Access `expunge`s the objects it hands them
    (the request, its `group`/`role`, a group request's `requested_app`, the
    `requester`, and the `approvers`) so their already-loaded attributes stay
    readable. A hook may therefore read only attributes Access already loaded —
    those objects and their column attributes.
    Do **not** access an unloaded relationship or otherwise trigger a lazy load /
    re-query (there is no live session behind these objects; `lazy="raise_on_sql"`
    forbids it regardless), and do not mutate them expecting it to persist. Treat
    the values as a snapshot taken when the operation ran. If a hook needs a wider
    object graph, that graph must be eager-loaded by the operation before dispatch
    — open an issue.

    `approvers` is the request's assigned reviewers in both the `*_created` and
    the `*_completed` hooks: the eligible reviewers at the nearest owner level
    that has any. It never includes the requester. A `*_completed` hook
    receives the reviewers assigned just before whatever closed the request,
    with two exceptions: a request opened while an ownership change was under
    way gets the reviewers assigned after it, and a role request closed by
    unmanaging its group can include owners a `disallow_self_add_*` tag would
    exclude, because the group is no longer managed by then. Either way they
    may differ from who was notified at creation, so a plugin that updates
    messages it sent should track those messages by request id.

    (The `access_expiring_*` hooks are the exception: they fire from the syncer
    CronJob, not an HTTP request, and run inline on its session.)
    """

    @hookspec
    async def access_request_created(
        self, access_request: AccessRequest, group: OktaGroup, requester: OktaUser, approvers: list[OktaUser]
    ) -> None:
        """Notify the approvers of the access request."""

    @hookspec
    async def access_request_completed(
        self,
        access_request: AccessRequest,
        group: OktaGroup,
        requester: OktaUser,
        approvers: list[OktaUser],
        notify_requester: bool,
    ) -> None:
        """Notify the requester that their access request has been processed."""

    @hookspec
    async def access_expiring_user(
        self,
        user: OktaUser,
        expiration_datetime: datetime.datetime,
        okta_user_group_members: list[OktaUserGroupMember] | None,
    ) -> None:
        """Notify individuals that their access to a group is expiring soon"""

    @hookspec
    async def access_expiring_owner(
        self,
        owner: OktaUser,
        expiration_datetime: datetime.datetime,
        group_user_associations: list[OktaUserGroupMember] | None,
        role_group_associations: list[RoleGroupMap] | None,
    ) -> None:
        """Notify group owners that individuals or roles access to a group is expiring soon"""

    @hookspec
    async def access_expiring_role_owner(
        self,
        owner: OktaUser,
        roles: list[RoleGroupMap],
        expiration_datetime: datetime.datetime,
    ) -> None:
        """Notify role owners that roles they own will be losing access soon"""

    @hookspec
    async def access_role_request_created(
        self,
        role_request: RoleRequest,
        role: RoleGroup,
        group: OktaGroup,
        requester: OktaUser,
        approvers: list[OktaUser],
    ) -> None:
        """Notify the approvers of the role request."""

    @hookspec
    async def access_role_request_completed(
        self,
        role_request: RoleRequest,
        role: RoleGroup,
        group: OktaGroup,
        requester: OktaUser,
        approvers: list[OktaUser],
        notify_requester: bool,
    ) -> None:
        """Notify the requester that their role request has been processed."""

    @hookspec
    async def access_group_request_created(
        self,
        group_request: GroupRequest,
        requester: OktaUser | ServicePrincipal,
        approvers: list[OktaUser],
    ) -> None:
        """Notify the approvers of the group request.

        ``requester`` is the user or service principal that filed it; a service
        principal has no ``email``.
        """

    @hookspec
    async def access_group_request_completed(
        self,
        group_request: GroupRequest,
        group: OktaGroup | None,
        requester: OktaUser | ServicePrincipal,
        approvers: list[OktaUser],
        notify_requester: bool,
    ) -> None:
        """Notify the requester that their group request has been processed.

        ``requester`` is the user or service principal that filed it. Approvers are
        told either way, so they can mark their review messages resolved; for a
        service principal ``notify_requester`` is false, since it reads the outcome
        from the request.
        """

    @hookspec
    async def access_app_request_created(
        self,
        app_request: AppRequest,
        requester: OktaUser | ServicePrincipal,
        approvers: list[OktaUser],
    ) -> None:
        """Notify the approvers (Access admins) of the app request.

        ``requester`` is the user or service principal that filed it; a service
        principal has no ``email``.
        """

    @hookspec
    async def access_app_request_completed(
        self,
        app_request: AppRequest,
        app: App | None,
        requester: OktaUser | ServicePrincipal,
        approvers: list[OktaUser],
        notify_requester: bool,
    ) -> None:
        """Notify the requester that their app request has been processed.

        ``app`` is the created app when the request was approved, else None.
        ``requester`` and ``notify_requester`` work as in
        ``access_group_request_completed``.
        """

    @hookspec
    async def access_deletion_request_created(
        self,
        deletion_request: DeletionRequest,
        group: OktaGroup | None,
        app: App | None,
        requester: OktaUser | ServicePrincipal,
        approvers: list[OktaUser],
    ) -> None:
        """Notify the approvers of a request to delete a group or an app.

        Exactly one of ``group`` and ``app`` is set. ``approvers`` follow the usual
        routing: the group's owners, then its app's owners, then Access admins.
        ``requester`` is the user or service principal that filed it; a service
        principal has no ``email``.
        """

    @hookspec
    async def access_deletion_request_completed(
        self,
        deletion_request: DeletionRequest,
        group: OktaGroup | None,
        app: App | None,
        requester: OktaUser | ServicePrincipal,
        approvers: list[OktaUser],
        notify_requester: bool,
    ) -> None:
        """Notify the requester that their deletion request has been processed.

        Exactly one of ``group`` and ``app`` is set. ``requester`` and
        ``notify_requester`` work as in ``access_group_request_completed``.
        """


async def send_notification(hook: NotificationHook, /, **kwargs: Any) -> None:
    """Fire an async notification hook, swallow plugin errors, and record a
    "sent" counter when every implementation succeeded.

    pluggy cannot wrap coroutines, so exception handling and the success metric
    live here rather than in a ``@hookimpl(wrapper=True)``. Notification failures
    are logged and never propagate: a request must still succeed even if a
    plugin's DM/email fails, and approvers can be pinged manually from the UI.

    The plugin coroutines are run via ``run_hooks_to_completion`` (``asyncio.wait``,
    not ``gather``) so a cancelled request doesn't tear down an in-flight send and
    one plugin's failure doesn't cancel the others.

    ``kwargs`` are forwarded verbatim and must match the hookspec's parameters.
    pluggy passes each implementation the keywords it declares, including one the
    hookspec lacks if the implementation gives it a default, so an extra keyword
    here quietly becomes part of the plugin interface.
    """
    relay = get_notification_hook()
    _, exceptions = await run_hooks_to_completion(
        getattr(relay, hook)(**kwargs), context=f"{hook} notification callback"
    )
    if exceptions:
        # Failures are already logged; don't record a "sent" for a partial fire.
        return
    metric, tags = _SENT_METRICS[hook]
    await _record_sent(metric, tags)


def get_notification_hook() -> pluggy.HookRelay:
    global _cached_notification_hook

    if _cached_notification_hook is not None:
        return _cached_notification_hook

    pm = pluggy.PluginManager(notification_plugin_name)
    pm.add_hookspecs(NotificationPluginSpec)

    count = pm.load_setuptools_entrypoints(notification_plugin_name)
    print(f"Count of loaded notification plugins: {count}")
    verify_known_hooks(pm)
    verify_async_impls(pm, tuple(NotificationHook))
    _cached_notification_hook = pm.hook

    return _cached_notification_hook
