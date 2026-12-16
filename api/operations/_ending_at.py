"""Resolve the end date an approval grants access until."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum


class Keep(Enum):
    """The approver chose no end date, so the requested one stands."""

    REQUESTED = "requested"


KEEP = Keep.REQUESTED


def as_utc(value: datetime) -> datetime:
    """Return `value` as an aware UTC datetime, reading a naive one as UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def resolve_ending_at(
    chosen: datetime | None | Keep, requested: datetime | None, cap: datetime | None
) -> datetime | None:
    """Return the end date an approval grants access until, before tag limits.

    Args:
        chosen: The approver's end date, None for indefinite, or `KEEP` for the requested one.
        requested: The end date the request asked for, or None for indefinite.
        cap: A conditional-access plugin's end date, which shortens the result and never extends it.

    Returns:
        The end date as an aware UTC datetime, or None for indefinite.
    """
    ending_at = requested if isinstance(chosen, Keep) else chosen
    if ending_at is not None:
        ending_at = as_utc(ending_at)
    if cap is None:
        return ending_at
    cap = as_utc(cap)
    return cap if ending_at is None else min(ending_at, cap)
