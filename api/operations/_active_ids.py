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
