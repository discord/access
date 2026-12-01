"""Shared helpers for the service principal operations."""

from __future__ import annotations

import secrets
import string
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from api.context import get_request_context
from api.exceptions import ConflictError, InvalidRequestError
from api.extensions import db
from api.models import OktaUser, RoleGroup, ServicePrincipal, ServicePrincipalOwner, ServicePrincipalProvider
from api.routers._eager import service_principal_options
from api.schemas import AuditLogSchema, EventType

_ID_ALPHABET = string.ascii_letters + string.digits
_ID_RANDOM_LENGTH = 17
_SUBJECT_TAKEN = "A service principal with this provider and subject already exists"


def generate_service_principal_id() -> str:
    """Return a new service principal id: `ServicePrincipal.ID_PREFIX` plus random characters."""
    return ServicePrincipal.ID_PREFIX + "".join(secrets.choice(_ID_ALPHABET) for _ in range(_ID_RANDOM_LENGTH))


async def load_active_service_principal(service_principal_id: str) -> ServicePrincipal | None:
    """Load an active service principal with its owners and the users and roles they name.

    Args:
        service_principal_id: The service principal's id.

    Returns:
        The service principal, or None if it doesn't exist or was deleted.
    """
    return (
        await db.session.scalars(
            select(ServicePrincipal)
            .options(*service_principal_options())
            .where(ServicePrincipal.id == service_principal_id)
            .where(ServicePrincipal.deleted_at.is_(None))
        )
    ).first()


async def ensure_subject_available(
    provider: ServicePrincipalProvider, subject: str, *, exclude_id: str | None = None
) -> None:
    """Check that no other active service principal uses `(provider, subject)`.

    Args:
        provider: The identity provider.
        subject: The provider's identifier for the caller.
        exclude_id: A service principal to ignore, such as the one being changed.

    Raises:
        ConflictError: Another active service principal uses the subject.
    """
    stmt = (
        select(ServicePrincipal.id)
        .where(ServicePrincipal.provider == provider)
        .where(ServicePrincipal.subject == subject)
        .where(ServicePrincipal.deleted_at.is_(None))
    )
    if exclude_id is not None:
        stmt = stmt.where(ServicePrincipal.id != exclude_id)
    if (await db.session.scalars(stmt)).first() is not None:
        raise ConflictError(_SUBJECT_TAKEN)


def require_owners(user_ids: list[str], role_ids: list[str]) -> None:
    """Check that a service principal names at least one owner.

    Raises:
        InvalidRequestError: Neither a user nor a role is named.
    """
    if not user_ids and not role_ids:
        raise InvalidRequestError("A service principal needs at least one owning user or role")


async def require_role_owns_no_service_principal(role: RoleGroup) -> None:
    """Check that no active service principal names `role` as an owner.

    A role's owner rows reference its role row, which changing the role's type
    removes, so the role must be replaced as each principal's owner first.

    Args:
        role: The role whose type is changing.

    Raises:
        ConflictError: An active service principal names the role as an owner.
    """
    names = (
        await db.session.scalars(
            select(ServicePrincipal.display_name)
            .join(ServicePrincipalOwner, ServicePrincipalOwner.service_principal_id == ServicePrincipal.id)
            .where(ServicePrincipalOwner.role_group_id == role.id)
            .where(ServicePrincipal.deleted_at.is_(None))
            .order_by(ServicePrincipal.display_name)
        )
    ).all()
    if not names:
        return
    owned = (
        f"the service principal {names[0]}"
        if len(names) == 1
        else f"the service principals {', '.join(names[:-1])} and {names[-1]}"
    )
    raise ConflictError(
        f"{role.name} owns {owned}. Replace it as their owner on each principal's page, then change its type."
    )


async def remove_deleted_service_principal_owners(role: RoleGroup) -> None:
    """Delete the owner rows naming `role` on deleted service principals, so its role row can be removed.

    Args:
        role: The role whose type is changing.
    """
    deleted = select(ServicePrincipal.id).where(ServicePrincipal.deleted_at.is_not(None))
    await db.session.execute(
        delete(ServicePrincipalOwner)
        .where(ServicePrincipalOwner.role_group_id == role.id)
        .where(ServicePrincipalOwner.service_principal_id.in_(deleted))
    )


async def commit_service_principal() -> None:
    """Commit a created or changed service principal.

    Raises:
        ConflictError: Another active service principal took the subject concurrently.
    """
    try:
        await db.session.commit()
    except IntegrityError as e:
        # The partial unique index on (provider, subject) settles a race that
        # `ensure_subject_available` can't.
        await db.session.rollback()
        raise ConflictError(_SUBJECT_TAKEN) from e


def owner_rows(user_ids: list[str], role_ids: list[str]) -> list[ServicePrincipalOwner]:
    """Build `ServicePrincipalOwner` rows for the given users and roles.

    Args:
        user_ids: The owning users' ids.
        role_ids: The owning roles' ids.

    Returns:
        One unsaved row per owner, users first.
    """
    return [ServicePrincipalOwner(user_id=u) for u in user_ids] + [
        ServicePrincipalOwner(role_group_id=r) for r in role_ids
    ]


def audit_snapshot(service_principal: ServicePrincipal) -> dict[str, Any]:
    """Project a service principal into its audit-log shape.

    Args:
        service_principal: The service principal, with its owners loaded.

    Returns:
        Its id, display name, description, provider, subject, and owner ids.
    """
    return {
        "id": service_principal.id,
        "display_name": service_principal.display_name,
        "description": service_principal.description,
        "provider": service_principal.provider,
        "subject": service_principal.subject,
        "owner_user_ids": [o.user_id for o in service_principal.owners if o.user_id is not None],
        "owner_role_ids": [o.role_group_id for o in service_principal.owners if o.role_group_id is not None],
    }


def audit_ref(service_principal: ServicePrincipal | None) -> dict[str, Any] | None:
    """Identify a service principal acting as a requester in an audit-log entry."""
    if service_principal is None:
        return None
    return {"id": service_principal.id, "display_name": service_principal.display_name}


async def audit_log_entry(
    event_type: EventType,
    current_user_id: str | None,
    service_principal: dict[str, Any],
    old_service_principal: dict[str, Any] | None = None,
) -> str:
    """Build the serialized audit log entry for a service principal change.

    Each operation writes the entry to the `access.audit` logger itself.

    Args:
        event_type: The change being logged.
        current_user_id: The actor's id, logged as given.
        service_principal: The principal's snapshot after the change.
        old_service_principal: Its snapshot before the change, for modifications.

    Returns:
        The entry, serialized by `AuditLogSchema`.
    """
    actor = (
        (
            await db.session.scalars(
                select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == current_user_id)
            )
        ).first()
        if current_user_id is not None
        else None
    )
    _ctx = get_request_context()
    payload: dict[str, Any] = {
        "event_type": event_type,
        "user_agent": _ctx.user_agent if _ctx else None,
        "ip": _ctx.ip if _ctx else None,
        "current_user_id": current_user_id,
        "current_user_email": actor.email if actor else None,
        "service_principal": service_principal,
    }
    if old_service_principal is not None:
        payload["old_service_principal"] = old_service_principal
    return AuditLogSchema().dumps(payload)
