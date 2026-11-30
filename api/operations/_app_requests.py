"""Checks shared by the app request operations."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select

from api.exceptions import ConflictError, InvalidRequestError
from api.extensions import db
from api.models import App, AppGroup, NamedGrants, OktaUser, RoleGroup
from api.models.okta_group import is_group_name_taken
from api.operations._active_ids import require_active_ids
from api.operations.approve_group_request import require_access_reason
from api.operations.constraints import prospective_group
from api.operations.create_app import owner_group_conflict
from api.schemas.app_requests import AppRequestGroup


async def ensure_app_name_available(app_name: str) -> None:
    """Check that an app named `app_name` can be created.

    Args:
        app_name: The requested app name.

    Raises:
        ConflictError: An app has the name, or its owners group already exists with owners.
    """
    existing = (
        await db.session.scalars(
            select(App.id).where(func.lower(App.name) == func.lower(app_name)).where(App.deleted_at.is_(None))
        )
    ).first()
    if existing is not None:
        raise ConflictError(f"An app named '{app_name}' already exists.")
    conflict = await owner_group_conflict(app_name)
    if conflict is not None:
        raise ConflictError(conflict)


async def ensure_app_group_names_free(names: Sequence[str]) -> None:
    """Check that no group already has one of `names`, since creating the app would take it over.

    Args:
        names: The initial app groups' full names.

    Raises:
        ConflictError: A group with one of the names exists.
    """
    for name in names:
        if await is_group_name_taken(name):
            raise ConflictError(f"A group named '{name}' already exists")


async def active_grants(grants: NamedGrants) -> NamedGrants:
    """Check that every user and role `grants` names is active.

    Args:
        grants: The owners and members to check.

    Returns:
        The grants with duplicates removed.

    Raises:
        InvalidRequestError: A named user or role is unknown or deleted.
    """
    return NamedGrants(
        owner_user_ids=await require_active_ids(OktaUser, grants.owner_user_ids, "owner"),
        owner_role_ids=await require_active_ids(RoleGroup, grants.owner_role_ids, "owner"),
        member_user_ids=await require_active_ids(OktaUser, grants.member_user_ids, "member"),
        member_role_ids=await require_active_ids(RoleGroup, grants.member_role_ids, "member"),
    )


async def validate_app_groups(app_name: str, app_groups: Sequence[AppRequestGroup]) -> list[AppRequestGroup]:
    """Check an app request's initial app groups.

    Args:
        app_name: The requested app name.
        app_groups: The initial app groups the request names.

    A name without the app's prefix is given it, as `POST /api/apps` does for its
    initial app groups.

    Returns:
        The groups with full names and each one's named ids deduplicated.

    Raises:
        InvalidRequestError: A name names the app's owners group or repeats, or a
            named owner or member is unknown.
        ConflictError: A group with one of the names already exists.
    """
    prefix = AppGroup.prefix_for(app_name)
    owners_group_name = AppGroup.owners_group_name_for(app_name)
    seen: set[str] = set()
    validated = []
    for group in app_groups:
        name = group.name if group.name.startswith(prefix) else prefix + group.name
        if name.lower() == owners_group_name.lower():
            raise InvalidRequestError(f"{owners_group_name} is created with the app; name its owners on the app")
        if name.lower() in seen:
            raise InvalidRequestError(f"App group {name} is named more than once")
        seen.add(name.lower())
        validated.append(group.model_copy(update={"name": name, "grants": await active_grants(group.grants)}))
    await ensure_app_group_names_free([group.name for group in validated])
    return validated


def has_member_grants(owners_group: NamedGrants, app_groups: Sequence[AppRequestGroup]) -> bool:
    """Whether an app request names members of any of its groups.

    Args:
        owners_group: The owners and members of the app's owners group.
        app_groups: The initial app groups.

    Returns:
        True when the owners group or any initial app group has a named member.
    """
    return owners_group.has_members or any(group.grants.has_members for group in app_groups)


def requester_only(
    owners_group: NamedGrants, app_groups: Sequence[AppRequestGroup], requester_user_id: str | None
) -> bool:
    """Whether an app request grants nothing but its user requester's ownership of the app.

    Args:
        owners_group: The owners and members of the app's owners group.
        app_groups: The initial app groups.
        requester_user_id: The requesting user, or None for a service principal.

    Returns:
        True when the requester is the app's only owner and nothing else is named.
    """
    return (
        requester_user_id is not None
        and owners_group == NamedGrants(owner_user_ids=[requester_user_id])
        and not any(group.grants.user_ids or group.grants.role_ids for group in app_groups)
    )


async def require_app_access_reason(
    app_name: str,
    tag_ids: Sequence[str],
    owners_group: NamedGrants,
    app_groups: Sequence[AppRequestGroup],
    reason: str,
) -> None:
    """Check that `reason` satisfies the reason constraints the app's tags put on what the request names.

    Every group of a new app carries the app's tags, so each group is checked as
    an unsaved group carrying them.

    Args:
        app_name: The requested app name.
        tag_ids: The app's tags.
        owners_group: The owners and members of the app's owners group.
        app_groups: The initial app groups.
        reason: The reason the grants will record.

    Raises:
        InvalidRequestError: A grant needs a reason and `reason` is blank.
    """
    groups = [(AppGroup.owners_group_name_for(app_name), owners_group)] + [(g.name, g.grants) for g in app_groups]
    for name, grants in groups:
        candidate = await prospective_group(AppGroup(name=name, description=""), tag_ids=tag_ids, app_id=None)
        await require_access_reason(candidate, grants, reason)
