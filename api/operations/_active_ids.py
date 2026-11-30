"""Validate user and role ids named in a request body."""

from __future__ import annotations

from sqlalchemy import select

from api.exceptions import InvalidRequestError
from api.extensions import db
from api.models import OktaUser, RoleGroup


async def require_active_ids(model: type[OktaUser | RoleGroup], ids: list[str], label: str) -> list[str]:
    """Return the distinct ids in `ids`, in order, after checking each names an active row of `model`.

    Args:
        model: `OktaUser` or `RoleGroup`.
        ids: The ids to check.
        label: Names the field in the error message, such as "owner".

    Returns:
        The ids with duplicates removed, in their first order.

    Raises:
        InvalidRequestError: An id does not name an active user or role.
    """
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return []
    found = set(
        (await db.session.scalars(select(model.id).where(model.id.in_(wanted)).where(model.deleted_at.is_(None)))).all()
    )
    missing = [i for i in wanted if i not in found]
    if missing:
        kind = "user" if model is OktaUser else "role"
        raise InvalidRequestError(f"Unknown {label} {kind} ids: {', '.join(missing)}")
    return wanted


async def partition_active_user_ids(user_ids: list[str]) -> tuple[list[str], list[str]]:
    """Split the distinct ids in `user_ids` into (active users, the rest), keeping order."""
    wanted = list(dict.fromkeys(user_ids))
    if not wanted:
        return [], []
    found = set(
        (
            await db.session.scalars(
                select(OktaUser.id).where(OktaUser.id.in_(wanted)).where(OktaUser.deleted_at.is_(None))
            )
        ).all()
    )
    return [u for u in wanted if u in found], [u for u in wanted if u not in found]


async def partition_active_role_ids(role_ids: list[str]) -> tuple[list[str], list[str]]:
    """Split the distinct ids in `role_ids` into (active roles, the rest), keeping order."""
    wanted = list(dict.fromkeys(role_ids))
    if not wanted:
        return [], []
    found = set(
        (
            await db.session.scalars(
                select(RoleGroup.id).where(RoleGroup.id.in_(wanted)).where(RoleGroup.deleted_at.is_(None))
            )
        ).all()
    )
    return [r for r in wanted if r in found], [r for r in wanted if r not in found]
