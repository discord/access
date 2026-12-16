"""Load the user or service principal that files a request."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from api.extensions import db
from api.models import OktaUser, ServicePrincipal
from api.routers._eager import service_principal_options


async def load_active_requester(requester_id: str | None) -> OktaUser | ServicePrincipal | None:
    """Return the active user or service principal with id `requester_id`, or None.

    A service principal comes with its owners and each owner's user or role loaded, so
    plugins handed it as a request's requester can read them.
    """
    return await _load_requester(requester_id, active_only=True)


async def load_requester(requester_id: str | None) -> OktaUser | ServicePrincipal | None:
    """Return the user or service principal with id `requester_id`, deleted or not, or None.

    Loaded like `load_active_requester`, for notifying about a request whose requester
    may since have been deleted (deleting one closes its pending requests).
    """
    return await _load_requester(requester_id, active_only=False)


async def _load_requester(requester_id: str | None, *, active_only: bool) -> OktaUser | ServicePrincipal | None:
    """Load a requester by id, skipping deleted ones when `active_only` is set."""
    if requester_id is None:
        return None
    if ServicePrincipal.is_service_principal_id(requester_id):
        query = (
            select(ServicePrincipal).options(*service_principal_options()).where(ServicePrincipal.id == requester_id)
        )
        if active_only:
            query = query.where(ServicePrincipal.deleted_at.is_(None))
        return (await db.session.scalars(query)).first()
    user_query = select(OktaUser).where(OktaUser.id == requester_id)
    if active_only:
        user_query = user_query.where(OktaUser.deleted_at.is_(None))
    return (await db.session.scalars(user_query)).first()


def split_requester(
    requester: OktaUser | ServicePrincipal | None,
) -> tuple[OktaUser | None, ServicePrincipal | None]:
    """Split a requester into its (user, service principal) pair, exactly one of which is set."""
    if isinstance(requester, ServicePrincipal):
        return None, requester
    return requester, None


def requester_graph(requester: OktaUser | ServicePrincipal | None) -> list[Any]:
    """List a requester with the owner rows, users and roles it carries loaded.

    Args:
        requester: The requester from `load_active_requester`, or None.

    Returns:
        The objects a deferred notification must detach so a hook can read the
        requester's owners; just the requester for a user, and empty for None.
    """
    if requester is None:
        return []
    if not isinstance(requester, ServicePrincipal):
        return [requester]
    owners = list(requester.owners)
    return [
        requester,
        *owners,
        *(o.active_user for o in owners if o.active_user is not None),
        *(o.active_role_group for o in owners if o.active_role_group is not None),
    ]
