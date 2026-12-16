"""Validate user and role ids named in a request body."""

from __future__ import annotations

from sqlalchemy import select

from api.exceptions import InvalidRequestError
from api.extensions import db
from api.models import OktaUser, RoleGroup


async def partition_active_ids(model: type[OktaUser | RoleGroup], ids: list[str]) -> tuple[list[str], list[str]]:
    """Split the distinct ids in `ids` by whether they name an active row of `model`.

    Args:
        model: `OktaUser` or `RoleGroup`.
        ids: The ids to check.

    Returns:
        The active ids and the rest, each without duplicates and in their first order.
    """
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return [], []
    found = set(
        (await db.session.scalars(select(model.id).where(model.id.in_(wanted)).where(model.deleted_at.is_(None)))).all()
    )
    return [i for i in wanted if i in found], [i for i in wanted if i not in found]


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
    active, missing = await partition_active_ids(model, ids)
    if missing:
        kind = "user" if model is OktaUser else "role"
        raise InvalidRequestError(f"Unknown {label} {kind} ids: {', '.join(missing)}")
    return active
