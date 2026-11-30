"""Carry out the grants an approved request names, one at a time."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from api.extensions import db
from api.models import NamedGrants
from api.operations.modify_group_users import ModifyGroupUsers
from api.operations.modify_role_groups import ModifyRoleGroups

logger = logging.getLogger(__name__)


@dataclass
class Grant:
    """One grant an approval makes.

    Attributes:
        label: Names the grant in logs and in the resolution reason.
        grants: What the grant gives, for recording what was granted.
        make: Makes the grant.
    """

    label: str
    grants: NamedGrants
    make: Callable[[], Awaitable[object]]


@dataclass
class GrantOutcome:
    """What `carry_out_grants` granted.

    Attributes:
        granted: Everything the grants that succeeded gave.
        failed: The grants that failed.
    """

    granted: NamedGrants = field(default_factory=NamedGrants)
    failed: list[Grant] = field(default_factory=list)

    @property
    def note(self) -> str:
        """A resolution-reason suffix naming the failed grants, or "" when none failed."""
        if not self.failed:
            return ""
        return f" (Not granted, see logs: {'; '.join(g.label for g in self.failed)})"


# The width of a request's `resolution_reason` column.
RESOLUTION_REASON_MAX_LENGTH = 1024


def fit_resolution_reason(reason: str, outcome: GrantOutcome, *notes: str) -> str:
    """Build a resolution reason from the approver's reason and notes, fitting its column.

    The failed grants are listed when they fit and counted when they don't; whatever
    still overflows is cut, since an oversized value would fail the commit after the
    grants were made. The logs name every failed grant either way.

    Args:
        reason: The approver's reason.
        outcome: What the grants did.
        notes: Other notes to append, such as principals skipped as no longer active.

    Returns:
        The resolution reason, at most `RESOLUTION_REASON_MAX_LENGTH` characters.
    """
    full = reason + "".join(notes) + outcome.note
    if len(full) <= RESOLUTION_REASON_MAX_LENGTH or not outcome.failed:
        return full[:RESOLUTION_REASON_MAX_LENGTH]
    counted = f" ({len(outcome.failed)} grants not made, see logs)"
    return (reason + "".join(notes))[: RESOLUTION_REASON_MAX_LENGTH - len(counted)] + counted


def grants_on_group(
    group_id: str,
    grants: NamedGrants,
    *,
    ownership_ending_at: datetime | None,
    membership_ending_at: datetime | None,
    current_user_id: str | None,
    created_reason: str,
    notify: bool,
    label_prefix: str = "",
) -> list[Grant]:
    """Build the grants that give `grants` on a group.

    Each grant raises when a self-add or reason constraint blocks it, so a
    blocked grant counts as failed rather than as made.

    Args:
        group_id: The group to grant on.
        grants: The users and roles to make owners and members.
        ownership_ending_at: When the owner grants end, or None for indefinite.
        membership_ending_at: When the member grants end, or None for indefinite.
        current_user_id: The approver, or None for a plugin approval.
        created_reason: Recorded as each grant's reason.
        notify: Whether the grants send notifications.
        label_prefix: Prepended to each label, such as the group's name.

    Returns:
        One grant for the owner users, one for the member users, and one per role.
    """

    def add_users(owners: list[str], members: list[str], ended_at: datetime | None) -> Callable[[], Awaitable[object]]:
        return lambda: ModifyGroupUsers(
            group=group_id,
            owners_to_add=owners,
            members_to_add=members,
            users_added_ended_at=ended_at,
            current_user_id=current_user_id,
            created_reason=created_reason,
            notify=notify,
            raise_if_blocked=True,
        ).execute()

    def add_role(role_id: str, owner: bool, ended_at: datetime | None) -> Callable[[], Awaitable[object]]:
        return lambda: ModifyRoleGroups(
            role_group=role_id,
            owner_groups_to_add=[group_id] if owner else [],
            groups_to_add=[] if owner else [group_id],
            groups_added_ended_at=ended_at,
            current_user_id=current_user_id,
            created_reason=created_reason,
            notify=notify,
            raise_if_blocked=True,
        ).execute()

    result: list[Grant] = []
    if grants.owner_user_ids:
        result.append(
            Grant(
                f"{label_prefix}owner users {', '.join(grants.owner_user_ids)}",
                NamedGrants(owner_user_ids=grants.owner_user_ids),
                add_users(grants.owner_user_ids, [], ownership_ending_at),
            )
        )
    if grants.member_user_ids:
        result.append(
            Grant(
                f"{label_prefix}member users {', '.join(grants.member_user_ids)}",
                NamedGrants(member_user_ids=grants.member_user_ids),
                add_users([], grants.member_user_ids, membership_ending_at),
            )
        )
    result += [
        Grant(f"{label_prefix}owner role {r}", NamedGrants(owner_role_ids=[r]), add_role(r, True, ownership_ending_at))
        for r in grants.owner_role_ids
    ]
    result += [
        Grant(
            f"{label_prefix}member role {r}", NamedGrants(member_role_ids=[r]), add_role(r, False, membership_ending_at)
        )
        for r in grants.member_role_ids
    ]
    return result


async def carry_out_grants(grants: Sequence[Grant], request_label: str) -> GrantOutcome:
    """Make each grant, continuing past failures.

    The group or app the grants are on already exists by now, so one failed grant
    (for example, a role deleted concurrently) must not leave the request pending
    with a name that can never be approved again. A failed grant is rolled back
    and logged; the ones before it stay committed.

    Args:
        grants: The grants to make, in order.
        request_label: Names the request in log messages, such as "group request abc".

    Returns:
        What was granted and which grants failed.
    """
    outcome = GrantOutcome()
    for grant in grants:
        try:
            await grant.make()
        except Exception:
            await db.session.rollback()
            logger.exception("Granting %s for %s failed", grant.label, request_label)
            outcome.failed.append(grant)
            continue
        outcome.granted.owner_user_ids += grant.grants.owner_user_ids
        outcome.granted.owner_role_ids += grant.grants.owner_role_ids
        outcome.granted.member_user_ids += grant.grants.member_user_ids
        outcome.granted.member_role_ids += grant.grants.member_role_ids
    return outcome
