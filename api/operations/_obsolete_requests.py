"""The pending requests a group's deletion or unmanaging closes.

`DeleteGroup` and `UnmanageGroup` select these twice: once before they change
the group's ownership, for `snapshot_assigned_reviewers`, and again when
rejecting. Both selections go through here so the snapshot covers exactly the
requests that are later rejected.
"""

from collections.abc import Sequence

from sqlalchemy import or_, select

from api.extensions import db
from api.models import AccessRequest, AccessRequestStatus, OktaUser, RoleRequest
from api.models.request_reviewers import snapshot_assigned_reviewers


async def pending_access_requests_for_group(
    group_id: str, *, externally_managed_role: bool = False
) -> Sequence[AccessRequest]:
    """Return the pending access requests for the group `group_id`.

    With `externally_managed_role`, ownership requests are left out: Access still
    manages who owns such a role, so they stay valid.
    """
    query = (
        select(AccessRequest)
        .where(AccessRequest.requested_group_id == group_id)
        .where(AccessRequest.status == AccessRequestStatus.PENDING)
        .where(AccessRequest.resolved_at.is_(None))
    )
    if externally_managed_role:
        query = query.where(AccessRequest.request_ownership.is_(False))
    return (await db.session.scalars(query)).all()


async def pending_role_requests_for_group(
    group_id: str, *, externally_managed_role: bool = False
) -> Sequence[RoleRequest]:
    """Return the pending role requests naming `group_id` as the requested group or the requesting role.

    With `externally_managed_role`, requests made by the role are left out: an
    externally managed role can still be granted access to managed groups.
    """
    names_group = (
        RoleRequest.requested_group_id == group_id
        if externally_managed_role
        else or_(RoleRequest.requested_group_id == group_id, RoleRequest.requester_role_id == group_id)
    )
    return (
        await db.session.scalars(
            select(RoleRequest)
            .where(names_group)
            .where(RoleRequest.status == AccessRequestStatus.PENDING)
            .where(RoleRequest.resolved_at.is_(None))
        )
    ).all()


async def snapshot_obsolete_request_reviewers(
    group_id: str, *, externally_managed_role: bool = False
) -> tuple[dict[str, list[OktaUser]], dict[str, list[OktaUser]]]:
    """Return the assigned reviewers of the group's pending access and role requests, keyed by request id.

    Args:
        group_id: The group about to be deleted or unmanaged.
        externally_managed_role: Select as the two `pending_*` helpers do for a
            role being unmanaged, so the snapshot covers the same requests.

    Returns:
        A pair of request-id-to-reviewers maps: access requests, then role requests.
    """
    access_reviewers = await snapshot_assigned_reviewers(
        await pending_access_requests_for_group(group_id, externally_managed_role=externally_managed_role)
    )
    role_reviewers = await snapshot_assigned_reviewers(
        await pending_role_requests_for_group(group_id, externally_managed_role=externally_managed_role)
    )
    return access_reviewers, role_reviewers
