"""Spec tests for the approve/reject stale-state bug.

Today the approve/reject operations *silently no-op* when they hit a guard
(already-resolved request, deleted requester/target, unmanaged group): they
return the request object unchanged with no error and, for several guards, no
status flip. This both confuses callers and (under concurrency) lets a stale
approval slip a second grant past the router's pre-check.

These tests encode the contract for the fix. Operations raise `AccessException`
subclasses (decoupled from FastAPI; mapped to HTTP by api.exception_handlers):
  - already-resolved approve/reject  -> ConflictError (409)
  - deleted requester / deleted-or-unmanaged target -> 410 / 400
  - a stale approval (request resolved between load and execute) must conflict
    and must NOT create a grant.

The true two-connection duplicate-row race can only be reproduced against
Postgres; the single-connection sqlite harness shares one connection, so
the same-session tests simulate that overlap. `test_postgres_overlapping_*`
runs the two-connection race when the dialect is Postgres and skips on sqlite.
"""

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable

import pytest
from fastapi import FastAPI
from okta.models import Group
from pytest_mock import MockerFixture
from sqlalchemy import func, or_, select, text, update
from starlette.requests import Request

from api.config import settings
from api.exception_handlers import access_exception_handler
from api.exceptions import AccessException, ConflictError, InvalidRequestError, ResourceGoneError
from api.extensions import Db, _session_scope
from api.models import (
    AccessRequest,
    AccessRequestStatus,
    GroupRequest,
    OktaGroup,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
    RoleRequest,
)
from api.operations import (
    ApproveAccessRequest,
    ApproveGroupRequest,
    ApproveRoleRequest,
    CreateAccessRequest,
    CreateGroupRequest,
    CreateRoleRequest,
    ModifyGroupUsers,
    ModifyRoleGroups,
    RejectAccessRequest,
    RejectGroupRequest,
    RejectRoleRequest,
)
from api.services import okta
from tests.helpers import db_count


@pytest.fixture(autouse=True)
def _mock_okta(mocker: MockerFixture) -> None:
    # The approve path pushes membership to Okta via ModifyGroupUsers; stub it
    # so these tests never hit the network. patch.object auto-detects the async
    # functions and substitutes AsyncMocks.
    mocker.patch.object(okta, "add_user_to_group")
    mocker.patch.object(okta, "add_owner_to_group")
    # Group-request approval creates a group in Okta; stub it.
    mocker.patch.object(okta, "create_group", side_effect=lambda name, desc: Group.from_dict({"id": uuid.uuid4().hex}))


async def _access_owner(db: Db) -> OktaUser:
    owner = (
        await db.session.scalars(select(OktaUser).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))
    ).first()
    assert owner is not None
    return owner


async def _active_direct_member_count(db: Db, *, user_id: str, group_id: str, is_owner: bool = False) -> int:
    return await db_count(
        db.session,
        select(OktaUserGroupMember)
        .where(OktaUserGroupMember.user_id == user_id)
        .where(OktaUserGroupMember.group_id == group_id)
        .where(OktaUserGroupMember.is_owner.is_(is_owner))
        .where(OktaUserGroupMember.role_group_map_id.is_(None))
        .where(or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now())),
    )


# ---------------------------------------------------------------------------
# Access requests
# ---------------------------------------------------------------------------


async def test_approve_already_resolved_access_request_conflicts(db: Db, user: OktaUser, okta_group: OktaGroup) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)

    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="ok").execute()
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 1

    # A second approval of the now-APPROVED request must conflict, not no-op.
    with pytest.raises(AccessException) as exc:
        await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="again").execute()
    assert exc.value.status_code == 409

    # And it must not have created a duplicate grant.
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 1


async def test_reject_already_resolved_access_request_conflicts(db: Db, user: OktaUser, okta_group: OktaGroup) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)

    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="ok").execute()

    # Rejecting an already-approved request must conflict, not silently no-op.
    with pytest.raises(AccessException) as exc:
        await RejectAccessRequest(
            access_request=request.id,
            rejection_reason="too late",
            current_user_id=owner.id,
        ).execute()
    assert exc.value.status_code == 409


async def test_approve_access_request_with_deleted_requester_errors(
    db: Db, user: OktaUser, okta_group: OktaGroup
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)

    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    # Requester is soft-deleted before the approval is processed.
    user.deleted_at = func.now()
    await db.session.commit()
    # The server-generated deleted_at is expired by the flush; reload it on
    # the async session so the operation's plain attribute read doesn't
    # trigger a sync lazy-load.
    await db.session.refresh(user)

    with pytest.raises(AccessException) as exc:
        await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="ok").execute()
    assert exc.value.status_code in (400, 410)

    # The error is surfaced (not a silent success) and no grant is created.
    # The request stays PENDING — the approver gets a clear 4xx rather than the
    # operation quietly resolving a request it can't fulfil.
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 0
    refreshed = await db.session.get(AccessRequest, request.id)
    assert refreshed is not None
    assert refreshed.status == AccessRequestStatus.PENDING


async def test_approve_access_request_with_unmanaged_group_errors(
    db: Db, user: OktaUser, okta_group: OktaGroup
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)

    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    # Target group becomes externally managed before the approval is processed.
    okta_group.is_managed = False
    await db.session.commit()

    with pytest.raises(AccessException) as exc:
        await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="ok").execute()
    assert exc.value.status_code in (400, 410)
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 0


async def test_stale_resolution_then_approve_conflicts_without_granting(
    db: Db, user: OktaUser, okta_group: OktaGroup
) -> None:
    """Approver loads a PENDING request; another actor resolves it; the
    approver's execute() must conflict (409) and grant nothing."""
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)

    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    # Operation loads the request while it is still PENDING.
    op = ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="ok")

    # A concurrent actor resolves the request out from under it (direct DB flip
    # mirrors the row another approver's transaction would have committed).
    await db.session.execute(
        update(AccessRequest)
        .where(AccessRequest.id == request.id)
        .values(status=AccessRequestStatus.APPROVED, resolved_at=func.now())
        .execution_options(synchronize_session=False)
    )
    await db.session.commit()

    # drop identity-map state staled by the ops above (expire_on_commit=False)
    db.session.expire_all()
    # expire_all also expired the objects this test still reads directly;
    # reload them on the async session so plain attribute access works.
    for obj in (owner, user, okta_group):
        await db.session.refresh(obj)

    with pytest.raises(AccessException) as exc:
        await op.execute()
    assert exc.value.status_code == 409

    # The stale approver must not have slipped in a grant.
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 0


# ---------------------------------------------------------------------------
# Role requests
# ---------------------------------------------------------------------------


async def test_approve_already_resolved_role_request_conflicts(
    db: Db, user: OktaUser, okta_group: OktaGroup, role_group: RoleGroup
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    db.session.add(role_group)
    await db.session.commit()
    owner = await _access_owner(db)

    # Requester must own the role to file a role request for it.
    await ModifyGroupUsers(
        group=role_group, members_to_add=[user.id], owners_to_add=[user.id], sync_to_okta=False
    ).execute()

    request = await CreateRoleRequest(
        requester_user=user,
        requester_role=role_group,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="role needs this group",
    ).execute()
    assert request is not None

    await ApproveRoleRequest(role_request=request.id, approver_user=owner, approval_reason="ok").execute()

    active_maps = await db_count(
        db.session,
        select(RoleGroupMap)
        .where(RoleGroupMap.role_group_id == role_group.id)
        .where(RoleGroupMap.group_id == okta_group.id)
        .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now())),
    )
    assert active_maps == 1

    with pytest.raises(AccessException) as exc:
        await ApproveRoleRequest(role_request=request.id, approver_user=owner, approval_reason="again").execute()
    assert exc.value.status_code == 409


# ---------------------------------------------------------------------------
# Group requests
# ---------------------------------------------------------------------------


async def test_approve_already_resolved_group_request_conflicts(db: Db, user: OktaUser) -> None:
    db.session.add(user)
    await db.session.commit()
    owner = await _access_owner(db)

    request = await CreateGroupRequest(
        requester=user,
        requested_group_name="Test Group",
        requested_group_description="Test Description",
        requested_group_type="okta_group",
        request_reason="need a group",
    ).execute()
    assert request is not None

    await ApproveGroupRequest(group_request=request.id, approver_user=owner, approval_reason="ok").execute()

    with pytest.raises(AccessException) as exc:
        await ApproveGroupRequest(group_request=request.id, approver_user=owner, approval_reason="again").execute()
    assert exc.value.status_code == 409


# ---------------------------------------------------------------------------
# AccessException -> HTTP mapping
# ---------------------------------------------------------------------------


async def test_access_exception_handler_maps_status_and_envelope() -> None:
    req = Request({"type": "http", "method": "GET", "path": "/api/x", "headers": [], "query_string": b""})
    cases = [
        (ConflictError("nope"), 409),
        (ResourceGoneError("gone"), 410),
        (InvalidRequestError("bad"), 400),
        (AccessException("teapot", status_code=418), 418),  # constructor override
    ]
    for exc, expected in cases:
        resp = await access_exception_handler(req, exc)
        assert resp.status_code == expected
        assert resp.media_type == "application/problem+json"


def test_access_exception_handler_is_registered(app: FastAPI) -> None:
    # Guards against the handler silently falling through to the 500 catch-all.
    assert app.exception_handlers.get(AccessException) is access_exception_handler


# ---------------------------------------------------------------------------
# Overlapping approvals
#
# A second owner (or a double-submitted Approve) waits on the request row
# lock. The wait ends at the first commit. If that commit leaves the request
# PENDING, the waiter grants again. These tests start that second approval
# at the moment the first transaction commits, or while Okta group creation
# is still in flight, and require a single grant.
# ---------------------------------------------------------------------------


async def test_overlapping_access_approval_grants_once(db: Db, user: OktaUser, okta_group: OktaGroup) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)
    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    started = False
    conflicted = False
    session = db.session
    original_commit = session.commit

    async def commit_then_second_approval() -> None:
        nonlocal started, conflicted
        await original_commit()
        if started:
            return
        started = True
        try:
            await ApproveAccessRequest(
                access_request=request.id,
                approver_user=owner,
                approval_reason="second owner",
            ).execute()
        except ConflictError:
            conflicted = True

    session.commit = commit_then_second_approval  # type: ignore[method-assign]
    await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="first").execute()

    assert conflicted
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 1


async def test_overlapping_role_approval_grants_once(
    db: Db, user: OktaUser, okta_group: OktaGroup, role_group: RoleGroup
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    db.session.add(role_group)
    await db.session.commit()
    owner = await _access_owner(db)
    await ModifyGroupUsers(
        group=role_group, members_to_add=[user.id], owners_to_add=[user.id], sync_to_okta=False
    ).execute()
    request = await CreateRoleRequest(
        requester_user=user,
        requester_role=role_group,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="role needs this group",
    ).execute()
    assert request is not None

    started = False
    conflicted = False
    session = db.session
    original_commit = session.commit

    async def commit_then_second_approval() -> None:
        nonlocal started, conflicted
        await original_commit()
        if started:
            return
        started = True
        try:
            await ApproveRoleRequest(
                role_request=request.id,
                approver_user=owner,
                approval_reason="second owner",
            ).execute()
        except ConflictError:
            conflicted = True

    session.commit = commit_then_second_approval  # type: ignore[method-assign]
    await ApproveRoleRequest(role_request=request.id, approver_user=owner, approval_reason="first").execute()

    assert conflicted
    assert (
        await db_count(
            db.session,
            select(RoleGroupMap)
            .where(RoleGroupMap.role_group_id == role_group.id)
            .where(RoleGroupMap.group_id == okta_group.id)
            .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now())),
        )
        == 1
    )


async def test_overlapping_group_approval_during_okta_create_grants_once(
    db: Db, user: OktaUser, mocker: MockerFixture
) -> None:
    db.session.add(user)
    await db.session.commit()
    owner = await _access_owner(db)
    request = await CreateGroupRequest(
        requester=user,
        requested_group_name="Overlap Group",
        requested_group_description="created once",
        requested_group_type="okta_group",
        request_reason="need a group",
    ).execute()
    assert request is not None

    entered = False
    conflicted = False

    async def create_group(name: str, description: str) -> Group:
        nonlocal entered, conflicted
        if not entered:
            entered = True
            try:
                await ApproveGroupRequest(
                    group_request=request.id,
                    approver_user=owner,
                    approval_reason="second owner",
                ).execute()
            except ConflictError:
                conflicted = True
        return Group.from_dict({"id": uuid.uuid4().hex})

    mocker.patch.object(okta, "create_group", side_effect=create_group)
    await ApproveGroupRequest(group_request=request.id, approver_user=owner, approval_reason="first").execute()

    assert conflicted
    assert (
        await db_count(
            db.session,
            select(OktaGroup).where(OktaGroup.name == "Overlap Group").where(OktaGroup.deleted_at.is_(None)),
        )
        == 1
    )


async def test_group_approval_fits_reason_before_the_group_commit(
    db: Db, user: OktaUser, mocker: MockerFixture
) -> None:
    """The group commit writes the reason before grants run, so it must already fit."""
    db.session.add(user)
    await db.session.commit()
    owner = await _access_owner(db)
    request = await CreateGroupRequest(
        requester=user,
        requested_group_name="Long Reason Group",
        requested_group_description="reason fits the column",
        requested_group_type="okta_group",
        request_reason="need a group",
    ).execute()
    assert request is not None

    reason = "r" * 2000
    seen: list[str] = []

    async def create_group(name: str, description: str) -> Group:
        row = await db.session.get(GroupRequest, request.id)
        assert row is not None
        seen.append(row.resolution_reason or "")
        return Group.from_dict({"id": uuid.uuid4().hex})

    mocker.patch.object(okta, "create_group", side_effect=create_group)
    approved = await ApproveGroupRequest(
        group_request=request.id, approver_user=owner, approval_reason=reason
    ).execute()

    assert seen == ["r" * 1024]
    assert approved is not None
    assert approved.resolution_reason == "r" * 1024


# ---------------------------------------------------------------------------
# Two connections on Postgres
#
# The tests above inject the second approval into the same session, which is
# what CI can run on sqlite. Production is Postgres: the second approver is
# another connection blocked on FOR UPDATE, and it reads the committed row
# when the lock is released. These tests skip on sqlite.
# ---------------------------------------------------------------------------


async def _assert_second_connection_waits(
    db: Db,
    *,
    holding: asyncio.Event,
    release: asyncio.Event,
    first: Callable[[], Awaitable[object]],
    second: Callable[[], Awaitable[None]],
) -> None:
    """Run `first` and `second` on two sessions.

    `first` must set `holding` and await `release` while it still holds the
    request-row lock. `second` approves or rejects on another `_session_scope`.
    """
    if db.session.get_bind().dialect.name != "postgresql":
        pytest.skip("sqlite treats FOR UPDATE as a no-op, so a second connection cannot block on the request row")

    saw_lock = asyncio.Event()

    async def watch() -> None:
        await holding.wait()
        deadline = time.monotonic() + 5
        autocommit = db.engine.execution_options(isolation_level="AUTOCOMMIT")
        async with autocommit.connect() as conn:
            while time.monotonic() < deadline:
                waiting = await conn.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted"))
                if waiting:
                    saw_lock.set()
                    release.set()
                    return
                await asyncio.sleep(0.02)
        release.set()

    watcher = asyncio.create_task(watch())
    other = asyncio.create_task(second())
    try:
        await asyncio.wait_for(first(), timeout=15)
        await asyncio.wait_for(other, timeout=15)
    finally:
        release.set()
        for task in (watcher, other):
            if not task.done():
                task.cancel()
        await asyncio.gather(watcher, other, return_exceptions=True)

    assert saw_lock.is_set(), "the second connection never waited on the request row lock"


async def _committed_status(
    db: Db,
    model: type[AccessRequest] | type[RoleRequest] | type[GroupRequest],
    request_id: str,
) -> AccessRequestStatus:
    """Read status on a session that has not seen the approver's identity map."""
    token = _session_scope.set(f"overlap-read-{request_id}")
    try:
        row = await db.session.get(model, request_id)
        assert row is not None
        return row.status
    finally:
        await db.remove()
        _session_scope.reset(token)


async def test_postgres_overlapping_access_approval_grants_once(
    db: Db, user: OktaUser, okta_group: OktaGroup, mocker: MockerFixture
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)
    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    holding = asyncio.Event()
    release = asyncio.Event()
    conflicted = asyncio.Event()
    original_execute = ModifyGroupUsers.execute

    async def pause_while_locked(self: ModifyGroupUsers) -> OktaGroup:
        # ApproveAccessRequest already holds FOR UPDATE. Pausing here keeps
        # that transaction open so the other connection can block on it.
        if not holding.is_set():
            holding.set()
            await release.wait()
        return await original_execute(self)

    mocker.patch.object(ModifyGroupUsers, "execute", pause_while_locked)

    async def first() -> None:
        await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="first").execute()

    async def second() -> None:
        # create_task copies the caller's session scope. A second scope is a
        # second connection; the copied one would use the lock holder's session.
        token = _session_scope.set("overlap-access")
        try:
            await holding.wait()
            # The route loads the request, then approves it on that session.
            loaded = await db.session.get(AccessRequest, request.id)
            assert loaded is not None
            assert loaded.status == AccessRequestStatus.PENDING
            try:
                await ApproveAccessRequest(
                    access_request=request.id,
                    approver_user=owner,
                    approval_reason="second owner",
                ).execute()
            except ConflictError:
                conflicted.set()
        finally:
            await db.remove()
            _session_scope.reset(token)

    await _assert_second_connection_waits(db, holding=holding, release=release, first=first, second=second)
    assert conflicted.is_set()
    assert await _committed_status(db, AccessRequest, request.id) == AccessRequestStatus.APPROVED
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 1


async def test_postgres_overlapping_role_approval_grants_once(
    db: Db, user: OktaUser, okta_group: OktaGroup, role_group: RoleGroup, mocker: MockerFixture
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    db.session.add(role_group)
    await db.session.commit()
    owner = await _access_owner(db)
    await ModifyGroupUsers(
        group=role_group, members_to_add=[user.id], owners_to_add=[user.id], sync_to_okta=False
    ).execute()
    request = await CreateRoleRequest(
        requester_user=user,
        requester_role=role_group,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="role needs this group",
    ).execute()
    assert request is not None

    holding = asyncio.Event()
    release = asyncio.Event()
    conflicted = asyncio.Event()
    original_execute = ModifyRoleGroups.execute

    async def pause_while_locked(self: ModifyRoleGroups) -> RoleGroup:
        if not holding.is_set():
            holding.set()
            await release.wait()
        return await original_execute(self)

    mocker.patch.object(ModifyRoleGroups, "execute", pause_while_locked)

    async def first() -> None:
        await ApproveRoleRequest(role_request=request.id, approver_user=owner, approval_reason="first").execute()

    async def second() -> None:
        token = _session_scope.set("overlap-role")
        try:
            await holding.wait()
            # The route loads the request, then approves it on that session.
            loaded = await db.session.get(RoleRequest, request.id)
            assert loaded is not None
            assert loaded.status == AccessRequestStatus.PENDING
            try:
                await ApproveRoleRequest(
                    role_request=request.id,
                    approver_user=owner,
                    approval_reason="second owner",
                ).execute()
            except ConflictError:
                conflicted.set()
        finally:
            await db.remove()
            _session_scope.reset(token)

    await _assert_second_connection_waits(db, holding=holding, release=release, first=first, second=second)
    assert conflicted.is_set()
    assert await _committed_status(db, RoleRequest, request.id) == AccessRequestStatus.APPROVED
    assert (
        await db_count(
            db.session,
            select(RoleGroupMap)
            .where(RoleGroupMap.role_group_id == role_group.id)
            .where(RoleGroupMap.group_id == okta_group.id)
            .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now())),
        )
        == 1
    )


async def test_postgres_overlapping_group_approval_grants_once(db: Db, user: OktaUser, mocker: MockerFixture) -> None:
    db.session.add(user)
    await db.session.commit()
    owner = await _access_owner(db)
    request = await CreateGroupRequest(
        requester=user,
        requested_group_name="Overlap Group Postgres",
        requested_group_description="created once",
        requested_group_type="okta_group",
        request_reason="need a group",
    ).execute()
    assert request is not None

    holding = asyncio.Event()
    release = asyncio.Event()
    conflicted = asyncio.Event()

    async def create_group(name: str, description: str) -> Group:
        # CreateGroup commits when this returns. Waiting here is the Okta
        # round-trip, and the request row lock has to still be held.
        if not holding.is_set():
            holding.set()
            await release.wait()
        return Group.from_dict({"id": uuid.uuid4().hex})

    mocker.patch.object(okta, "create_group", side_effect=create_group)

    async def first() -> None:
        await ApproveGroupRequest(group_request=request.id, approver_user=owner, approval_reason="first").execute()

    async def second() -> None:
        token = _session_scope.set("overlap-group")
        try:
            await holding.wait()
            try:
                await ApproveGroupRequest(
                    group_request=request.id,
                    approver_user=owner,
                    approval_reason="second owner",
                ).execute()
            except ConflictError:
                conflicted.set()
        finally:
            await db.remove()
            _session_scope.reset(token)

    await _assert_second_connection_waits(db, holding=holding, release=release, first=first, second=second)
    assert conflicted.is_set()
    assert await _committed_status(db, GroupRequest, request.id) == AccessRequestStatus.APPROVED
    assert (
        await db_count(
            db.session,
            select(OktaGroup).where(OktaGroup.name == "Overlap Group Postgres").where(OktaGroup.deleted_at.is_(None)),
        )
        == 1
    )


# A reject that waits on the lock an approval holds. The resolve routes load
# the request before rejecting, so the reject has to read the locked row again
# and conflict, or it marks an approved request REJECTED while the grant stands.


async def test_postgres_reject_overlapping_access_approval_conflicts(
    db: Db, user: OktaUser, okta_group: OktaGroup, mocker: MockerFixture
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    await db.session.commit()
    owner = await _access_owner(db)
    request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="need access",
    ).execute()
    assert request is not None

    holding = asyncio.Event()
    release = asyncio.Event()
    conflicted = asyncio.Event()
    original_execute = ModifyGroupUsers.execute

    async def pause_while_locked(self: ModifyGroupUsers) -> OktaGroup:
        if not holding.is_set():
            holding.set()
            await release.wait()
        return await original_execute(self)

    mocker.patch.object(ModifyGroupUsers, "execute", pause_while_locked)

    async def first() -> None:
        await ApproveAccessRequest(access_request=request.id, approver_user=owner, approval_reason="first").execute()

    async def second() -> None:
        token = _session_scope.set("overlap-access-reject")
        try:
            await holding.wait()
            # The route loads the request, then rejects that instance.
            loaded = await db.session.get(AccessRequest, request.id)
            assert loaded is not None
            assert loaded.status == AccessRequestStatus.PENDING
            try:
                await RejectAccessRequest(
                    access_request=loaded,
                    rejection_reason="requester withdraws",
                    current_user_id=user.id,
                ).execute()
            except ConflictError:
                conflicted.set()
        finally:
            await db.remove()
            _session_scope.reset(token)

    await _assert_second_connection_waits(db, holding=holding, release=release, first=first, second=second)
    assert conflicted.is_set()
    assert await _committed_status(db, AccessRequest, request.id) == AccessRequestStatus.APPROVED
    assert await _active_direct_member_count(db, user_id=user.id, group_id=okta_group.id) == 1


async def test_postgres_reject_overlapping_role_approval_conflicts(
    db: Db, user: OktaUser, okta_group: OktaGroup, role_group: RoleGroup, mocker: MockerFixture
) -> None:
    db.session.add(user)
    db.session.add(okta_group)
    db.session.add(role_group)
    await db.session.commit()
    owner = await _access_owner(db)
    await ModifyGroupUsers(
        group=role_group, members_to_add=[user.id], owners_to_add=[user.id], sync_to_okta=False
    ).execute()
    request = await CreateRoleRequest(
        requester_user=user,
        requester_role=role_group,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="role needs this group",
    ).execute()
    assert request is not None

    holding = asyncio.Event()
    release = asyncio.Event()
    conflicted = asyncio.Event()
    original_execute = ModifyRoleGroups.execute

    async def pause_while_locked(self: ModifyRoleGroups) -> RoleGroup:
        if not holding.is_set():
            holding.set()
            await release.wait()
        return await original_execute(self)

    mocker.patch.object(ModifyRoleGroups, "execute", pause_while_locked)

    async def first() -> None:
        await ApproveRoleRequest(role_request=request.id, approver_user=owner, approval_reason="first").execute()

    async def second() -> None:
        token = _session_scope.set("overlap-role-reject")
        try:
            await holding.wait()
            # The route loads the request, then rejects that instance.
            loaded = await db.session.get(RoleRequest, request.id)
            assert loaded is not None
            assert loaded.status == AccessRequestStatus.PENDING
            try:
                await RejectRoleRequest(
                    role_request=loaded,
                    rejection_reason="second owner rejects",
                    current_user_id=owner.id,
                ).execute()
            except ConflictError:
                conflicted.set()
        finally:
            await db.remove()
            _session_scope.reset(token)

    await _assert_second_connection_waits(db, holding=holding, release=release, first=first, second=second)
    assert conflicted.is_set()
    assert await _committed_status(db, RoleRequest, request.id) == AccessRequestStatus.APPROVED
    assert (
        await db_count(
            db.session,
            select(RoleGroupMap)
            .where(RoleGroupMap.role_group_id == role_group.id)
            .where(RoleGroupMap.group_id == okta_group.id)
            .where(or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now())),
        )
        == 1
    )


async def test_postgres_reject_overlapping_group_approval_conflicts(
    db: Db, user: OktaUser, mocker: MockerFixture
) -> None:
    db.session.add(user)
    await db.session.commit()
    owner = await _access_owner(db)
    request = await CreateGroupRequest(
        requester=user,
        requested_group_name="Overlap Reject Group",
        requested_group_description="created once",
        requested_group_type="okta_group",
        request_reason="need a group",
    ).execute()
    assert request is not None

    holding = asyncio.Event()
    release = asyncio.Event()
    conflicted = asyncio.Event()

    async def create_group(name: str, description: str) -> Group:
        if not holding.is_set():
            holding.set()
            await release.wait()
        return Group.from_dict({"id": uuid.uuid4().hex})

    mocker.patch.object(okta, "create_group", side_effect=create_group)

    async def first() -> None:
        await ApproveGroupRequest(group_request=request.id, approver_user=owner, approval_reason="first").execute()

    async def second() -> None:
        token = _session_scope.set("overlap-group-reject")
        try:
            await holding.wait()
            # The route loads the request, then rejects that instance.
            loaded = await db.session.get(GroupRequest, request.id)
            assert loaded is not None
            assert loaded.status == AccessRequestStatus.PENDING
            try:
                await RejectGroupRequest(
                    group_request=loaded,
                    rejection_reason="requester withdraws",
                    current_user_id=user.id,
                ).execute()
            except ConflictError:
                conflicted.set()
        finally:
            await db.remove()
            _session_scope.reset(token)

    await _assert_second_connection_waits(db, holding=holding, release=release, first=first, second=second)
    assert conflicted.is_set()
    assert await _committed_status(db, GroupRequest, request.id) == AccessRequestStatus.APPROVED
    assert (
        await db_count(
            db.session,
            select(OktaGroup).where(OktaGroup.name == "Overlap Reject Group").where(OktaGroup.deleted_at.is_(None)),
        )
        == 1
    )
