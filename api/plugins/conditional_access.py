import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

import pluggy

from api.models import (
    AccessRequest,
    App,
    AppGroup,
    AppRequest,
    DeletionRequest,
    GroupRequest,
    OktaGroup,
    OktaUser,
    RoleGroup,
    RoleRequest,
    ServicePrincipal,
    Tag,
)
from api.plugins._async_dispatch import run_hooks_to_completion, verify_async_impls, verify_known_hooks

conditional_access_plugin_name = "access_conditional_access"
hookspec = pluggy.HookspecMarker(conditional_access_plugin_name)
hookimpl = pluggy.HookimplMarker(conditional_access_plugin_name)

_cached_conditional_access_hook: pluggy.HookRelay | None = None

logger = logging.getLogger(__name__)


class ConditionalAccessHook(StrEnum):
    """Conditional-access hook names (StrEnum value == the pluggy hook name)."""

    ACCESS_REQUEST_CREATED = "access_request_created"
    ROLE_REQUEST_CREATED = "role_request_created"
    GROUP_REQUEST_CREATED = "group_request_created"
    APP_REQUEST_CREATED = "app_request_created"
    GROUP_DELETION_REQUEST_CREATED = "group_deletion_request_created"
    APP_DELETION_REQUEST_CREATED = "app_deletion_request_created"


@dataclass
class ConditionalAccessResponse:
    """A plugin's decision on a request.

    Attributes:
        approved: True approves the request; False rejects it.
        reason: Recorded as the resolution reason.
        ending_at: Caps the access the approval grants. For a group request,
            it caps the owner grants.
        membership_ending_at: For a group or app request, caps the member grants.
            Ignored for other request types.
    """

    approved: bool
    reason: str = ""
    ending_at: datetime | None = None
    membership_ending_at: datetime | None = None


class ConditionalAccessPluginSpec:
    @hookspec
    async def access_request_created(
        self, access_request: AccessRequest, group: OktaGroup, group_tags: list[Tag], requester: OktaUser
    ) -> ConditionalAccessResponse | None:
        """Automatically approve, deny, or continue the access request."""

    @hookspec
    async def role_request_created(
        self, role_request: RoleRequest, role: RoleGroup, group: OktaGroup, group_tags: list[Tag], requester: OktaUser
    ) -> ConditionalAccessResponse | None:
        """Automatically approve, deny, or continue the role request."""

    @hookspec
    async def group_request_created(
        self,
        group_request: GroupRequest,
        requester: OktaUser | ServicePrincipal,
        app: App | None = None,
    ) -> ConditionalAccessResponse | None:
        """Automatically approve, deny, or continue the group request.

        ``requester`` is the user or service principal that filed the request. A
        rule that reads user-only attributes (such as ``email``) must check the
        type first; one keyed only on the app or group name applies to service
        principals' requests too. ``app`` is the requested app for an app group
        request, else None.

        An approval creates the requested group with the owners and members the
        request names (users and roles; a user's request that names no owners
        names its requester). A service principal is never made an owner. The
        approval is recorded with no resolver. When the group can't be
        created as requested (for example, its name is already taken), the
        request stays pending and goes to its reviewers. The response's
        ``ending_at`` caps the owner grants and ``membership_ending_at`` caps the
        member grants: each can shorten the end date the request asked for but
        never extend it, and the new group's tag limits still apply. An end date
        that has already passed leaves the request pending for its reviewers.
        """

    @hookspec
    async def app_request_created(
        self,
        app_request: AppRequest,
        requester: OktaUser | ServicePrincipal,
    ) -> ConditionalAccessResponse | None:
        """Automatically approve, deny, or continue the app request.

        ``requester`` is the user or service principal that filed the request; a
        service principal has no ``email``.

        An approval creates the app with the owners, owners group members, tags,
        plugin, and initial app groups the request names, recorded with no
        resolver. The app's owners own its owners group; members of that group
        are named separately in ``requested_owners_group``. The response's
        ``ending_at`` caps the owner grants (including the app's owners) and
        ``membership_ending_at`` caps the member grants; neither can extend what
        the request asked for, and tag limits still apply. When the app can't be
        created as requested (for example, its name is taken), the request stays
        pending for Access admins.
        """

    @hookspec
    async def group_deletion_request_created(
        self,
        deletion_request: DeletionRequest,
        group: OktaGroup,
        requester: OktaUser | ServicePrincipal,
    ) -> ConditionalAccessResponse | None:
        """Automatically approve, deny, or continue a request to delete ``group``.

        ``requester`` is the user or service principal that filed the request; a
        service principal has no ``email``. ``group.created_by_service_principal_id``
        names the service principal whose request created the group, if any
        (including the groups created with an app it requested), so a rule can
        limit a service to deleting what it created. An approval deletes
        the group as a direct delete would and is recorded with no resolver.
        """

    @hookspec
    async def app_deletion_request_created(
        self,
        deletion_request: DeletionRequest,
        app: App,
        groups: list[AppGroup],
        requester: OktaUser | ServicePrincipal,
    ) -> ConditionalAccessResponse | None:
        """Automatically approve, deny, or continue a request to delete ``app``.

        Approving the request deletes the app and all of its groups, the same as
        deleting the app directly. That includes groups created by people or by
        other services. ``groups`` lists every group that will be deleted: the app's
        active groups, including its owners group.

        ``created_by_service_principal_id`` on the app and on each group names the
        service principal whose request created it, and is None otherwise. To let a
        service delete only what it created, approve only when the app and every
        group name the requester, and otherwise return None to leave the request
        for a human approver.

        ``requester`` is the user or service principal that filed the request; a
        service principal has no ``email``. An approval is recorded with no resolver.
        """


async def evaluate_conditional_access(
    hook: ConditionalAccessHook, /, **kwargs: Any
) -> list[ConditionalAccessResponse | None]:
    """Run an async conditional-access hook and return each plugin's response.

    pluggy cannot wrap coroutines, so the run and error handling live here rather
    than in a ``@hookimpl(wrapper=True)``. Implementations run via
    ``run_hooks_to_completion`` (``asyncio.wait``, not ``gather``) so one plugin's
    failure doesn't cancel the others; a failing plugin is logged and simply
    omitted from the responses, leaving that decision to manual approval/denial
    rather than breaking the request.

    ``kwargs`` are forwarded verbatim and must match the hookspec's parameters.
    pluggy passes each implementation the keywords it declares, including one the
    hookspec lacks if the implementation gives it a default, so an extra keyword
    here quietly becomes part of the plugin interface.
    """
    relay = get_conditional_access_hook()
    results, _ = await run_hooks_to_completion(
        getattr(relay, hook)(**kwargs), context=f"{hook} conditional access callback"
    )
    return list(results)


def get_conditional_access_hook() -> pluggy.HookRelay:
    global _cached_conditional_access_hook

    if _cached_conditional_access_hook is not None:
        return _cached_conditional_access_hook

    pm = pluggy.PluginManager(conditional_access_plugin_name)
    pm.add_hookspecs(ConditionalAccessPluginSpec)

    count = pm.load_setuptools_entrypoints(conditional_access_plugin_name)
    print(f"Count of loaded conditional access plugins: {count}")
    verify_known_hooks(pm)
    verify_async_impls(pm, tuple(ConditionalAccessHook))
    _cached_conditional_access_hook = pm.hook

    return _cached_conditional_access_hook
