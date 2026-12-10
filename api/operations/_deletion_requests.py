"""Shared helpers for the deletion request operations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import ColumnElement, ColumnExpressionArgument, select
from sqlalchemy.orm import joinedload, with_polymorphic

from api.exceptions import InvalidRequestError, ResourceGoneError
from api.extensions import db
from api.models import AccessRequestStatus, App, AppGroup, DeletionRequest, OktaGroup, OktaUser, RoleGroup


@dataclass
class DeletionTarget:
    """The group or app a deletion request is for; exactly one is set.

    Attributes:
        group: The group, with its app loaded for an app group.
        app: The app.
    """

    group: OktaGroup | None = None
    app: App | None = None

    @property
    def kind(self) -> Literal["group", "app"]:
        """Whether the target is a group or an app."""
        return "group" if self.group is not None else "app"


def targets(*, group_id: str | None = None, app_id: str | None = None) -> ColumnElement[bool]:
    """SQL condition: the deletion request is for the given group, or else the given app."""
    return DeletionRequest.group_id == group_id if group_id is not None else DeletionRequest.app_id == app_id


async def load_deletion_target(
    *, group_id: str | None = None, app_id: str | None = None, active_only: bool = True
) -> DeletionTarget:
    """Load the group or app a deletion request names.

    Args:
        group_id: The group's id. Exactly one of `group_id` and `app_id` is given.
        app_id: The app's id.
        active_only: Leave out a target that was deleted.

    Returns:
        The target; its group or app is None when not found.
    """
    if group_id is not None:
        poly_group = with_polymorphic(OktaGroup, [AppGroup, RoleGroup])
        stmt = select(poly_group).options(joinedload(poly_group.AppGroup.app)).where(poly_group.id == group_id)
        if active_only:
            stmt = stmt.where(poly_group.deleted_at.is_(None))
        return DeletionTarget(group=(await db.session.scalars(stmt)).first())
    stmt_app = select(App).where(App.id == app_id)
    if active_only:
        stmt_app = stmt_app.where(App.deleted_at.is_(None))
    return DeletionTarget(app=(await db.session.scalars(stmt_app)).first())


async def load_users(user_ids: list[str]) -> list[OktaUser]:
    """Load the users with these ids, in the same order, replacing any expired instances in the session."""
    users = {
        user.id: user
        for user in await db.session.scalars(
            select(OktaUser).where(OktaUser.id.in_(user_ids)).execution_options(populate_existing=True)
        )
    }
    return [users[user_id] for user_id in user_ids if user_id in users]


async def active_app_groups(app_id: str) -> list[AppGroup]:
    """Return the app's active groups, including its owners group, by name."""
    return list(
        (
            await db.session.scalars(
                select(AppGroup)
                .where(AppGroup.app_id == app_id)
                .where(AppGroup.deleted_at.is_(None))
                .order_by(AppGroup.name)
            )
        ).all()
    )


async def lock_active_target(*, group_id: str | None = None, app_id: str | None = None) -> bool:
    """Lock the group's or app's row until the transaction ends, so deletes of it run one at a time.

    Args:
        group_id: The group's id. Exactly one of `group_id` and `app_id` is given.
        app_id: The app's id.

    Returns:
        Whether the target is still active once the lock is held. A delete that waited on
        another one finds the target deleted and must not delete it again.
    """
    if group_id is not None:
        stmt = select(OktaGroup.id).where(OktaGroup.id == group_id).where(OktaGroup.deleted_at.is_(None))
    else:
        stmt = select(App.id).where(App.id == app_id).where(App.deleted_at.is_(None))
    return (await db.session.scalars(stmt.with_for_update())).first() is not None


async def load_deletable_target(*, group_id: str | None = None, app_id: str | None = None) -> DeletionTarget:
    """Load the active group or app a deletion request targets and check it may be deleted.

    Args:
        group_id: The group's id. Exactly one of `group_id` and `app_id` is given.
        app_id: The app's id.

    Returns:
        The target.

    Raises:
        ResourceGoneError: The target doesn't exist or was deleted.
        InvalidRequestError: The target can't be deleted: an unmanaged group, an app's
            owners group, or the Access app.
    """
    target = await load_deletion_target(group_id=group_id, app_id=app_id)
    if group_id is not None:
        group = target.group
        if group is None:
            raise ResourceGoneError("Group not found")
        if not group.is_managed:
            raise InvalidRequestError("Groups not managed by Access cannot be modified")
        if type(group) is AppGroup and group.is_owner:
            raise InvalidRequestError(
                "Application owner groups cannot be deleted without first deleting the application"
            )
        return target
    if target.app is None:
        raise ResourceGoneError("App not found")
    if target.app.name == App.ACCESS_APP_RESERVED_NAME:
        raise InvalidRequestError("The Access Application cannot be deleted")
    return target


async def lock_deletion_request(deletion_request_id: str) -> DeletionRequest | None:
    """Lock and return the deletion request, whatever its status, or None if it doesn't exist."""
    return (
        await db.session.scalars(
            select(DeletionRequest)
            .where(DeletionRequest.id == deletion_request_id)
            .with_for_update()
            # The caller may have loaded the request already; read the locked row, not that copy.
            .execution_options(populate_existing=True)
        )
    ).first()


async def pending_deletion_requests(*conditions: ColumnExpressionArgument[bool]) -> list[DeletionRequest]:
    """Return the pending deletion requests matching `conditions`.

    Args:
        conditions: Filters on `DeletionRequest`, such as `targets(...)` or `DeletionRequest.is_requested_by(...)`.

    Returns:
        The matching pending requests.
    """
    return list(
        (
            await db.session.scalars(
                select(DeletionRequest)
                .where(*conditions)
                .where(DeletionRequest.status == AccessRequestStatus.PENDING)
                .where(DeletionRequest.resolved_at.is_(None))
            )
        ).all()
    )
