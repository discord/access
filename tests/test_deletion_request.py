"""Requests to delete groups and apps."""

from typing import Any

import pytest
from httpx import AsyncClient
from pytest_mock import MockerFixture
from sqlalchemy import func, select, update

from api.config import settings
from api.exceptions import ConflictError
from api.extensions import Db
from api.models import (
    AccessRequestStatus,
    App,
    AppGroup,
    DeletionRequest,
    OktaGroup,
    OktaUser,
    ServicePrincipal,
    ServicePrincipalOwner,
)
from api.operations import ApproveDeletionRequest, CreateDeletionRequest, DeleteApp, RejectDeletionRequest
from api.plugins import ConditionalAccessResponse, get_notification_hook
from api.services import okta
from tests.factories import (
    AppFactory,
    AppGroupFactory,
    OktaGroupFactory,
    OktaUserFactory,
    OktaUserGroupMemberFactory,
    ServicePrincipalFactory,
)

DR_URL = "/api/deletion-requests"


@pytest.fixture(autouse=True)
def _okta(mocker: MockerFixture) -> None:
    mocker.patch.object(okta, "delete_group")


@pytest.fixture
def notifications(mocker: MockerFixture) -> dict[str, Any]:
    hook = get_notification_hook()
    return {
        "created": mocker.patch.object(hook, "access_deletion_request_created"),
        "completed": mocker.patch.object(hook, "access_deletion_request_completed"),
    }


def _assert_completed_for_principal(
    notifications: dict[str, Any], sp_id: str, *approver_ids: str, calls: int = 1
) -> None:
    """Check the completed hook fired, naming the principal, without notifying it."""
    assert notifications["completed"].call_count == calls
    kwargs = notifications["completed"].call_args.kwargs
    assert isinstance(kwargs["requester"], ServicePrincipal)
    assert kwargs["requester"].id == sp_id
    assert kwargs["notify_requester"] is False
    # The plugin may read the principal's owners from the detached requester.
    assert [o.user_id for o in kwargs["requester"].owners]
    for approver_id in approver_ids:
        assert approver_id in [a.id for a in kwargs["approvers"]]


async def _admin_id(db: Db) -> str:
    return (
        await db.session.scalars(select(OktaUser.id).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))
    ).one()


async def _owned_group(db: Db) -> tuple[str, str]:
    """A plain group with one direct owner, as (group id, owner id)."""
    group = await OktaGroupFactory.create_async()
    owner = await OktaUserFactory.create_async()
    await OktaUserGroupMemberFactory.create_async(user_id=owner.id, group_id=group.id, is_owner=True)
    return group.id, owner.id


async def _app_with_owner(db: Db) -> tuple[str, str, str]:
    """An app with an owner, as (app id, app name, owner id)."""
    app = await AppFactory.create_async()
    owners_group = await AppGroupFactory.create_async(
        app_id=app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"
        f"{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
    )
    owner = await OktaUserFactory.create_async()
    await OktaUserGroupMemberFactory.create_async(user_id=owner.id, group_id=owners_group.id, is_owner=True)
    return app.id, app.name, owner.id


async def _deleted(db: Db, model: type[OktaGroup] | type[App], id_: str) -> bool:
    db.session.expire_all()
    row = await db.session.get(model, id_)
    return row is not None and row.deleted_at is not None


@pytest.mark.parametrize("approve", [True, False])
async def test_resolving_reads_the_locked_row_not_a_loaded_copy(db: Db, approve: bool) -> None:
    group_id, owner_id = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    # Loaded in full, as the resolve route loads it, then rejected by another session.
    await db.session.refresh(dr)
    await db.session.execute(
        update(DeletionRequest)
        .where(DeletionRequest.id == dr.id)
        .values(status=AccessRequestStatus.REJECTED, resolved_at=func.now())
        .execution_options(synchronize_session=False)
    )
    assert dr.status == AccessRequestStatus.PENDING

    with pytest.raises(ConflictError, match="no longer pending"):
        if approve:
            await ApproveDeletionRequest(deletion_request=dr.id, approver_user=owner_id, notify=False).execute()
        else:
            await RejectDeletionRequest(deletion_request=dr.id, current_user_id=requester.id, notify=False).execute()
    assert not await _deleted(db, OktaGroup, group_id)


async def test_group_owner_approves_group_deletion(
    db: Db, client: AsyncClient, mock_user: Any, notifications: dict[str, Any]
) -> None:
    group_id, owner_id = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    requester_id = requester.id

    mock_user(requester_id)
    rep = await client.post(DR_URL, json={"group_id": group_id, "request_reason": "unused"})
    assert rep.status_code == 201, rep.text
    dr = rep.json()
    assert dr["status"] == AccessRequestStatus.PENDING
    assert dr["group"]["id"] == group_id
    # Routed to the group's owner, not to Access admins.
    assert [a.id for a in notifications["created"].call_args.kwargs["approvers"]] == [owner_id]

    assert (await client.put(f"{DR_URL}/{dr['id']}", json={"approved": True})).status_code == 403
    mock_user(await OktaUserFactory.create_async())
    assert (await client.put(f"{DR_URL}/{dr['id']}", json={"approved": True})).status_code == 403

    mock_user(owner_id)
    rep = await client.put(f"{DR_URL}/{dr['id']}", json={"approved": True, "reason": "ok"})
    assert rep.status_code == 200, rep.text
    assert rep.json()["status"] == AccessRequestStatus.APPROVED
    assert rep.json()["resolver"]["id"] == owner_id
    assert await _deleted(db, OktaGroup, group_id)
    assert notifications["completed"].call_count == 1


async def test_app_group_deletion_routes_to_app_owner(
    db: Db, client: AsyncClient, notifications: dict[str, Any]
) -> None:
    app_id, app_name, app_owner_id = await _app_with_owner(db)
    group = await AppGroupFactory.create_async(app_id=app_id, is_owner=False, name=f"App-{app_name}-Ownerless")

    rep = await client.post(DR_URL, json={"group_id": group.id})
    assert rep.status_code == 201
    assert [a.id for a in notifications["created"].call_args.kwargs["approvers"]] == [app_owner_id]


async def test_app_owner_approves_app_deletion(db: Db, client: AsyncClient, mock_user: Any) -> None:
    app_id, _, app_owner_id = await _app_with_owner(db)

    rep = await client.post(DR_URL, json={"app_id": app_id})
    assert rep.status_code == 201
    mock_user(app_owner_id)
    rep = await client.put(f"{DR_URL}/{rep.json()['id']}", json={"approved": True})
    assert rep.status_code == 200, rep.text
    assert await _deleted(db, App, app_id)


async def test_target_validation(db: Db, client: AsyncClient) -> None:
    access_app = (await db.session.scalars(select(App).where(App.name == App.ACCESS_APP_RESERVED_NAME))).one()
    owners_group = (
        await db.session.scalars(select(AppGroup).where(AppGroup.app_id == access_app.id).where(AppGroup.is_owner))
    ).one()
    unmanaged = await OktaGroupFactory.create_async(is_managed=False)
    access_app_id, owners_group_id, unmanaged_id = access_app.id, owners_group.id, unmanaged.id

    cases: list[tuple[dict[str, Any], int]] = [
        ({"app_id": access_app_id}, 400),
        ({"group_id": owners_group_id}, 400),
        ({"group_id": unmanaged_id}, 400),
        ({"group_id": "missing"}, 410),
        ({}, 400),
        ({"group_id": unmanaged_id, "app_id": access_app_id}, 400),
    ]
    for body, status in cases:
        assert (await client.post(DR_URL, json=body)).status_code == status, body


async def test_approval_after_target_deleted(db: Db, client: AsyncClient, mock_user: Any) -> None:
    group_id, owner_id = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    dr_id = dr.id
    group = await db.session.get(OktaGroup, group_id)
    assert group is not None
    group.deleted_at = group.created_at
    await db.session.commit()

    mock_user(owner_id)
    assert (await client.put(f"{DR_URL}/{dr_id}", json={"approved": True})).status_code == 410
    # It can still be rejected.
    rep = await client.put(f"{DR_URL}/{dr_id}", json={"approved": False})
    assert rep.status_code == 200
    assert rep.json()["status"] == AccessRequestStatus.REJECTED


async def test_plugin_approval_after_target_deleted_leaves_it_pending(
    db: Db, mocker: MockerFixture, notifications: dict[str, Any]
) -> None:
    group_id, _ = await _owned_group(db)

    # The target goes away while the plugin decides.
    async def rule(hook: Any, **kwargs: Any) -> list[ConditionalAccessResponse | None]:
        group = await db.session.get(OktaGroup, group_id)
        assert group is not None
        group.deleted_at = group.created_at
        await db.session.commit()
        return [ConditionalAccessResponse(approved=True, reason="rule")]

    mocker.patch("api.operations.create_deletion_request.evaluate_conditional_access", side_effect=rule)

    dr = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    dr_id = dr.id
    db.session.expire_all()
    stored = await db.session.get(DeletionRequest, dr_id)
    assert stored is not None
    assert stored.status == AccessRequestStatus.PENDING


async def test_approving_for_a_departed_requester_fails(db: Db, client: AsyncClient, mock_user: Any) -> None:
    group_id, owner_id = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    dr_id = dr.id
    requester.deleted_at = requester.created_at
    await db.session.commit()

    mock_user(owner_id)
    assert (await client.put(f"{DR_URL}/{dr_id}", json={"approved": True})).status_code == 409
    assert (await client.get(f"{DR_URL}/{dr_id}")).json()["status"] == AccessRequestStatus.PENDING
    assert not await _deleted(db, OktaGroup, group_id)


async def test_requester_withdraws_and_retry_replaces(db: Db, client: AsyncClient, mock_user: Any) -> None:
    group_id, _ = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    mock_user(requester.id)

    first = (await client.post(DR_URL, json={"group_id": group_id})).json()["id"]
    second = (await client.post(DR_URL, json={"group_id": group_id})).json()["id"]
    assert (await client.get(f"{DR_URL}/{first}")).json()["status"] == AccessRequestStatus.REJECTED
    mine = (await client.get(DR_URL, params={"requester_user_id": "@me", "status": "PENDING"})).json()["items"]
    assert [i["id"] for i in mine] == [second]

    rep = await client.put(f"{DR_URL}/{second}", json={"approved": False})
    assert rep.status_code == 200
    assert rep.json()["status"] == AccessRequestStatus.REJECTED
    assert not await _deleted(db, OktaGroup, group_id)


@pytest.mark.parametrize("created_by_requester", [True, False])
async def test_plugin_can_limit_service_to_what_it_created(
    db: Db, mocker: MockerFixture, notifications: dict[str, Any], created_by_requester: bool
) -> None:
    owner = await OktaUserFactory.create_async()
    sp = ServicePrincipalFactory.build()
    sp.owners = [ServicePrincipalOwner(user_id=owner.id)]
    db.session.add(sp)
    await db.session.commit()
    sp_id = sp.id
    group = await OktaGroupFactory.create_async(created_by_service_principal_id=sp_id if created_by_requester else None)
    group_id = group.id

    async def rule(hook: Any, **kwargs: Any) -> list[ConditionalAccessResponse | None]:
        requester, target = kwargs["requester"], kwargs["group"]
        if isinstance(requester, ServicePrincipal) and target.created_by_service_principal_id == requester.id:
            return [ConditionalAccessResponse(approved=True, reason="created it")]
        return [None]

    mocker.patch("api.operations.create_deletion_request.evaluate_conditional_access", side_effect=rule)

    dr = await CreateDeletionRequest(requester=sp_id, group_id=group_id).execute()
    await db.session.refresh(dr)
    if created_by_requester:
        assert dr.status == AccessRequestStatus.APPROVED
        assert dr.resolver_user_id is None
        assert await _deleted(db, OktaGroup, group_id)
        assert notifications["created"].call_count == 0
    else:
        assert dr.status == AccessRequestStatus.PENDING
        assert notifications["created"].call_count == 1
    assert notifications["completed"].call_count == 0


@pytest.mark.parametrize("person_added_a_group", [True, False])
async def test_plugin_can_check_who_created_each_group_of_an_app(
    db: Db, mocker: MockerFixture, notifications: dict[str, Any], person_added_a_group: bool
) -> None:
    sp = ServicePrincipalFactory.build()
    db.session.add(sp)
    await db.session.commit()
    sp_id = sp.id
    app = await AppFactory.create_async(created_by_service_principal_id=sp_id)
    app_id = app.id
    owners_group = await AppGroupFactory.create_async(
        app_id=app_id, is_owner=True, created_by_service_principal_id=sp_id
    )
    added_group = await AppGroupFactory.create_async(
        app_id=app_id, created_by_service_principal_id=None if person_added_a_group else sp_id
    )
    await AppGroupFactory.create_async(app_id=app_id, deleted_at=added_group.created_at)
    expected_group_ids = {owners_group.id, added_group.id}
    seen_group_ids: set[str] = set()

    async def rule(hook: Any, **kwargs: Any) -> list[ConditionalAccessResponse | None]:
        requester, app, groups = kwargs["requester"], kwargs["app"], kwargs["groups"]
        seen_group_ids.update(g.id for g in groups)
        created = [app.created_by_service_principal_id, *(g.created_by_service_principal_id for g in groups)]
        if all(creator == requester.id for creator in created):
            return [ConditionalAccessResponse(approved=True, reason="created all of it")]
        return [None]

    mocker.patch("api.operations.create_deletion_request.evaluate_conditional_access", side_effect=rule)

    dr = await CreateDeletionRequest(requester=sp_id, app_id=app_id).execute()
    await db.session.refresh(dr)
    assert seen_group_ids == expected_group_ids
    if person_added_a_group:
        assert dr.status == AccessRequestStatus.PENDING
        assert not await _deleted(db, App, app_id)
    else:
        assert dr.status == AccessRequestStatus.APPROVED
        assert await _deleted(db, App, app_id)


async def test_plugins_can_read_a_service_principal_requesters_owners(
    db: Db, client: AsyncClient, mock_user: Any, mocker: MockerFixture, notifications: dict[str, Any]
) -> None:
    owner = await OktaUserFactory.create_async()
    sp = ServicePrincipalFactory.build()
    sp.owners = [ServicePrincipalOwner(user_id=owner.id)]
    db.session.add(sp)
    await db.session.commit()
    sp_id, owner_id = sp.id, owner.id
    group_id = (await OktaGroupFactory.create_async()).id
    mock_user(sp_id)
    seen: list[str] = []

    def read_owners(*_: Any, **kwargs: Any) -> list[ConditionalAccessResponse]:
        seen.extend(o.active_user.id for o in kwargs["requester"].owners)
        return []

    mocker.patch("api.operations.create_deletion_request.evaluate_conditional_access", side_effect=read_owners)
    notifications["created"].side_effect = read_owners

    rep = await client.post(DR_URL, json={"group_id": group_id, "request_reason": "retired"})
    assert rep.status_code == 201, rep.text
    assert notifications["created"].call_count == 1
    assert seen == [owner_id, owner_id]


async def test_service_principal_cannot_approve_deletions(db: Db, client: AsyncClient, mock_user: Any) -> None:
    group_id, _ = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    dr_id = dr.id
    owner = await OktaUserFactory.create_async()
    sp = ServicePrincipalFactory.build()
    sp.owners = [ServicePrincipalOwner(user_id=owner.id)]
    db.session.add(sp)
    await db.session.commit()

    mock_user(sp.id)
    assert (await client.put(f"{DR_URL}/{dr_id}", json={"approved": True})).status_code == 403
    assert (await client.put(f"{DR_URL}/{dr_id}", json={"approved": False})).status_code == 403


async def test_admin_can_approve_any_deletion(db: Db, client: AsyncClient) -> None:
    group_id, _ = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    rep = await client.put(f"{DR_URL}/{dr.id}", json={"approved": True})
    assert rep.status_code == 200
    assert rep.json()["resolver"]["id"] == await _admin_id(db)


async def test_deleting_a_target_closes_its_other_requests(db: Db, client: AsyncClient, mock_user: Any) -> None:
    group_id, owner_id = await _owned_group(db)
    first = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    second = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    first_id, second_id = first.id, second.id

    mock_user(owner_id)
    rep = await client.put(f"{DR_URL}/{first_id}", json={"approved": True})
    assert rep.json()["status"] == AccessRequestStatus.APPROVED
    rep = await client.get(f"{DR_URL}/{second_id}")
    assert rep.json()["status"] == AccessRequestStatus.REJECTED
    assert rep.json()["resolution_reason"] == "Closed because the group was deleted"


async def test_a_request_resolved_during_the_sweep_does_not_fail_the_delete(
    db: Db, client: AsyncClient, mock_user: Any, mocker: MockerFixture
) -> None:
    group_id, owner_id = await _owned_group(db)
    resolved = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    pending = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    resolved_id, pending_id = resolved.id, pending.id
    await RejectDeletionRequest(deletion_request=resolved_id, rejection_reason="withdrawn").execute()

    # The sweep listed the request before it was resolved.
    from api.operations import reject_deletion_request

    real_pending = reject_deletion_request.pending_deletion_requests

    async def stale_listing(*args: Any, **kwargs: Any) -> list[DeletionRequest]:
        stale = await db.session.get(DeletionRequest, resolved_id)
        assert stale is not None
        return [stale, *await real_pending(*args, **kwargs)]

    mocker.patch.object(reject_deletion_request, "pending_deletion_requests", side_effect=stale_listing)

    mock_user(owner_id)
    assert (await client.delete(f"/api/groups/{group_id}")).status_code == 200
    assert await _deleted(db, OktaGroup, group_id)
    rep = await client.get(f"{DR_URL}/{pending_id}")
    assert rep.json()["status"] == AccessRequestStatus.REJECTED


async def test_deleting_an_app_directly_closes_requests_for_it_and_its_groups(
    db: Db, client: AsyncClient, mock_user: Any
) -> None:
    app_id, app_name, app_owner_id = await _app_with_owner(db)
    group = await AppGroupFactory.create_async(app_id=app_id, is_owner=False, name=f"App-{app_name}-Child")
    requester = await OktaUserFactory.create_async()
    for_app = await CreateDeletionRequest(requester=requester, app_id=app_id).execute()
    for_group = await CreateDeletionRequest(requester=requester, group_id=group.id).execute()
    ids = [for_app.id, for_group.id]

    mock_user(app_owner_id)
    assert (await client.delete(f"/api/apps/{app_id}")).status_code == 200
    for dr_id in ids:
        assert (await client.get(f"{DR_URL}/{dr_id}")).json()["status"] == AccessRequestStatus.REJECTED


async def test_deleting_the_requester_closes_its_requests(
    db: Db, client: AsyncClient, mock_user: Any, notifications: dict[str, Any]
) -> None:
    group_id, group_owner_id = await _owned_group(db)
    user = await OktaUserFactory.create_async()
    user_request = await CreateDeletionRequest(requester=user, group_id=group_id).execute()
    owner = await OktaUserFactory.create_async()
    sp = ServicePrincipalFactory.build()
    sp.owners = [ServicePrincipalOwner(user_id=owner.id)]
    db.session.add(sp)
    await db.session.commit()
    sp_id = sp.id
    sp_request = await CreateDeletionRequest(requester=sp_id, group_id=group_id).execute()
    user_id, ids = user.id, [user_request.id, sp_request.id]

    from api.operations import DeleteServicePrincipal, DeleteUser

    await DeleteUser(user=user_id, sync_to_okta=False).execute()
    # The group's owner hears each request closed, though its requester is gone.
    assert notifications["completed"].call_args.kwargs["requester"].id == user_id
    await DeleteServicePrincipal(service_principal=sp_id).execute()
    _assert_completed_for_principal(notifications, sp_id, group_owner_id, calls=2)
    for dr_id in ids:
        assert (await client.get(f"{DR_URL}/{dr_id}")).json()["status"] == AccessRequestStatus.REJECTED


async def test_service_principal_withdrawal_is_recorded(
    db: Db, client: AsyncClient, mock_user: Any, notifications: dict[str, Any]
) -> None:
    group_id, group_owner_id = await _owned_group(db)
    owner = await OktaUserFactory.create_async()
    sp = ServicePrincipalFactory.build(display_name="Cleanup bot")
    sp.owners = [ServicePrincipalOwner(user_id=owner.id)]
    db.session.add(sp)
    await db.session.commit()
    sp_id = sp.id
    mock_user(sp_id)

    dr_id = (await client.post(DR_URL, json={"group_id": group_id})).json()["id"]
    rep = await client.put(f"{DR_URL}/{dr_id}", json={"approved": False})
    assert rep.json()["resolver"] is None
    assert rep.json()["resolver_service_principal"]["id"] == sp_id
    _assert_completed_for_principal(notifications, sp_id, group_owner_id)

    found = (await client.get(DR_URL, params={"requester_user_id": "Cleanup bot"})).json()["items"]
    assert [i["id"] for i in found] == [dr_id]
    found = (await client.get(DR_URL, params={"q": "cleanup"})).json()["items"]
    assert [i["id"] for i in found] == [dr_id]


async def test_audit_names_requester_service_principal(
    db: Db, client: AsyncClient, mock_user: Any, caplog: pytest.LogCaptureFixture
) -> None:
    import json
    import logging

    group_id, _ = await _owned_group(db)
    owner = await OktaUserFactory.create_async()
    sp = ServicePrincipalFactory.build()
    sp.owners = [ServicePrincipalOwner(user_id=owner.id)]
    db.session.add(sp)
    await db.session.commit()
    sp_id = sp.id
    mock_user(sp_id)

    with caplog.at_level(logging.INFO, logger="access.audit"):
        await client.post(DR_URL, json={"group_id": group_id})
    entry = next(
        json.loads(r.getMessage())
        for r in caplog.records
        if r.name == "access.audit" and "DELETION_REQUEST_CREATE" in r.getMessage()
    )
    assert entry["requester_service_principal"]["id"] == sp_id
    assert "service_principal" not in entry


async def _principal(db: Db) -> tuple[str, str]:
    """A registered service principal and one of its owners, as (principal id, owner id)."""
    owner = await OktaUserFactory.create_async()
    sp = ServicePrincipalFactory.build()
    sp.owners = [ServicePrincipalOwner(user_id=owner.id)]
    db.session.add(sp)
    await db.session.commit()
    return sp.id, owner.id


async def test_plugin_can_deny_a_deletion(db: Db, mocker: MockerFixture, notifications: dict[str, Any]) -> None:
    group_id, _ = await _owned_group(db)
    mocker.patch(
        "api.operations.create_deletion_request.evaluate_conditional_access",
        return_value=[ConditionalAccessResponse(approved=False, reason="not yours")],
    )
    dr = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    await db.session.refresh(dr)
    assert dr.status == AccessRequestStatus.REJECTED
    assert dr.resolution_reason == "not yours"
    assert not await _deleted(db, OktaGroup, group_id)
    assert notifications["created"].call_count == 0


async def test_approval_fires_group_deleted(db: Db, client: AsyncClient, mock_user: Any, mocker: MockerFixture) -> None:
    from api.plugins.app_group_lifecycle import AppGroupLifecycleHook

    hook = mocker.patch("api.operations.delete_group.invoke_app_group_lifecycle_hook")
    app_id, _, app_owner_id = await _app_with_owner(db)
    group = await AppGroupFactory.create_async(app_id=app_id, is_owner=False)
    group_id = group.id
    dr = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()

    mock_user(app_owner_id)
    assert (await client.put(f"{DR_URL}/{dr.id}", json={"approved": True})).status_code == 200
    assert await _deleted(db, OktaGroup, group_id)
    assert hook.call_args.args[0] == AppGroupLifecycleHook.GROUP_DELETED


def _expire_all_in_lifecycle_hook(db: Db, mocker: MockerFixture) -> None:
    """Make group_deleted expire every instance in the session, as a host rollback does."""

    async def roll_back(*args: Any, **kwargs: Any) -> list[BaseException]:
        db.session.expire_all()
        return [RuntimeError("plugin failed")]

    mocker.patch("api.operations.delete_group.invoke_app_group_lifecycle_hook", side_effect=roll_back)


async def test_approval_survives_a_rollback_in_the_lifecycle_hook(
    db: Db, client: AsyncClient, mock_user: Any, mocker: MockerFixture, notifications: dict[str, Any]
) -> None:
    group_id, owner_id = await _owned_group(db)
    group_name = (await db.session.get(OktaGroup, group_id)).name  # type: ignore[union-attr]
    dr = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    dr_id = dr.id
    _expire_all_in_lifecycle_hook(db, mocker)

    mock_user(owner_id)
    rep = await client.put(f"{DR_URL}/{dr_id}", json={"approved": True})
    assert rep.status_code == 200, rep.text
    assert await _deleted(db, OktaGroup, group_id)
    kwargs = notifications["completed"].call_args.kwargs
    assert kwargs["deletion_request"].status == AccessRequestStatus.APPROVED
    assert kwargs["group"].name == group_name
    assert [a.id for a in kwargs["approvers"]] == [owner_id]
    assert kwargs["requester"].email


async def test_closing_requests_survives_a_rollback_in_the_lifecycle_hook(
    db: Db, client: AsyncClient, mocker: MockerFixture, notifications: dict[str, Any]
) -> None:
    group_id, owner_id = await _owned_group(db)
    owner_email = (await db.session.get(OktaUser, owner_id)).email  # type: ignore[union-attr]
    dr = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    dr_id = dr.id
    _expire_all_in_lifecycle_hook(db, mocker)

    assert (await client.delete(f"/api/groups/{group_id}")).status_code == 200
    kwargs = notifications["completed"].call_args.kwargs
    assert kwargs["deletion_request"].id == dr_id
    assert kwargs["deletion_request"].status == AccessRequestStatus.REJECTED
    assert [a.email for a in kwargs["approvers"]] == [owner_email]


async def test_plugin_approval_survives_a_rollback_in_the_lifecycle_hook(
    db: Db, client: AsyncClient, mock_user: Any, mocker: MockerFixture
) -> None:
    sp_id, _ = await _principal(db)
    group_id, _ = await _owned_group(db)
    mocker.patch(
        "api.operations.create_deletion_request.evaluate_conditional_access",
        return_value=[ConditionalAccessResponse(approved=True, reason="created it")],
    )
    _expire_all_in_lifecycle_hook(db, mocker)

    mock_user(sp_id)
    rep = await client.post(DR_URL, json={"group_id": group_id})
    assert rep.status_code == 201, rep.text
    assert rep.json()["status"] == AccessRequestStatus.APPROVED
    assert await _deleted(db, OktaGroup, group_id)


async def test_a_reject_during_the_delete_finds_the_request_approved(
    db: Db, client: AsyncClient, mock_user: Any, mocker: MockerFixture
) -> None:
    """The approval commits with the delete, so a reject racing the rest of the delete can't overwrite it."""

    group_id, owner_id = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    dr_id, requester_id = dr.id, requester.id
    withdrawal: list[str] = []

    async def withdraw(*args: Any, **kwargs: Any) -> None:
        # The lifecycle hook runs after the delete commits, while the approval is still in progress.
        try:
            await RejectDeletionRequest(
                deletion_request=dr_id, rejection_reason="never mind", current_user_id=requester_id
            ).execute()
            withdrawal.append("rejected")
        except ConflictError:
            withdrawal.append("conflict")

    mocker.patch("api.operations.delete_group.invoke_app_group_lifecycle_hook", side_effect=withdraw)

    mock_user(owner_id)
    rep = await client.put(f"{DR_URL}/{dr_id}", json={"approved": True, "reason": "cleanup"})
    assert rep.status_code == 200, rep.text
    assert withdrawal == ["conflict"]
    assert rep.json()["status"] == AccessRequestStatus.APPROVED
    assert rep.json()["resolution_reason"] == "cleanup"
    assert await _deleted(db, OktaGroup, group_id)


@pytest.mark.parametrize("approved", [True, False])
async def test_resolving_is_forbidden_when_permission_ends_before_the_lock(
    db: Db, client: AsyncClient, mock_user: Any, mocker: MockerFixture, approved: bool
) -> None:
    group_id, owner_id = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr_id = (await CreateDeletionRequest(requester=requester, group_id=group_id).execute()).id
    # The route's check passes; the owner loses the right before the operation checks again.
    operation = "approve_deletion_request" if approved else "reject_deletion_request"
    mocker.patch(f"api.operations.{operation}.can_approve_deletion", return_value=False)

    mock_user(owner_id)
    rep = await client.put(f"{DR_URL}/{dr_id}", json={"approved": approved})
    assert rep.status_code == 403, rep.text
    assert (await client.get(f"{DR_URL}/{dr_id}")).json()["status"] == AccessRequestStatus.PENDING
    assert not await _deleted(db, OktaGroup, group_id)


async def test_deleting_an_app_skips_a_group_an_approval_deleted_meanwhile(db: Db, mocker: MockerFixture) -> None:
    app_id, _, owner_id = await _app_with_owner(db)
    group_ids = [(await AppGroupFactory.create_async(app_id=app_id, is_owner=False)).id for _ in range(2)]
    requester = await OktaUserFactory.create_async()
    pending = {
        group_id: (await CreateDeletionRequest(requester=requester, group_id=group_id).execute()).id
        for group_id in group_ids
    }
    approved: list[str] = []

    async def approve_the_other_group(*args: Any, group: OktaGroup, **kwargs: Any) -> None:
        # The app's first group is deleted; meanwhile a request to delete its second is approved.
        if approved or group.id not in pending:
            return
        (other_id,) = [group_id for group_id in group_ids if group_id != group.id]
        approved.append(other_id)
        await ApproveDeletionRequest(deletion_request=pending[other_id], notify=False).execute()

    mocker.patch("api.operations.delete_group.invoke_app_group_lifecycle_hook", side_effect=approve_the_other_group)

    okta_delete = mocker.patch.object(okta, "delete_group")

    await DeleteApp(app=app_id, current_user_id=owner_id).execute()

    deleted = [call.args[0] for call in okta_delete.call_args_list]
    assert len(deleted) == len(set(deleted)), "a group was deleted twice"
    assert set(group_ids) <= set(deleted)
    assert await _deleted(db, App, app_id)
    db.session.expire_all()
    request = await db.session.get(DeletionRequest, pending[approved[0]])
    assert request is not None and request.status == AccessRequestStatus.APPROVED


async def test_principal_files_and_retries_through_the_api(
    db: Db, client: AsyncClient, mock_user: Any, notifications: dict[str, Any]
) -> None:
    sp_id, _ = await _principal(db)
    group_id, owner_id = await _owned_group(db)
    mock_user(sp_id)

    first = await client.post(DR_URL, json={"group_id": group_id, "request_reason": "cleanup"})
    assert first.status_code == 201, first.text
    assert first.json()["requester_service_principal"]["id"] == sp_id
    second = await client.post(DR_URL, json={"group_id": group_id, "request_reason": "cleanup"})
    assert second.status_code == 201
    assert (await client.get(f"{DR_URL}/{first.json()['id']}")).json()["status"] == AccessRequestStatus.REJECTED

    # A person approves the principal's request; its approvers hear, the principal doesn't.
    notifications["completed"].reset_mock()
    mock_user(owner_id)
    rep = await client.put(f"{DR_URL}/{second.json()['id']}", json={"approved": True})
    assert rep.status_code == 200, rep.text
    assert rep.json()["status"] == AccessRequestStatus.APPROVED
    _assert_completed_for_principal(notifications, sp_id, owner_id)


async def test_reviewers_exclude_the_requester(db: Db, client: AsyncClient, mock_user: Any) -> None:
    group = await OktaGroupFactory.create_async()
    owner = await OktaUserFactory.create_async()
    other_owner = await OktaUserFactory.create_async()
    for user in (owner, other_owner):
        await OktaUserGroupMemberFactory.create_async(user_id=user.id, group_id=group.id, is_owner=True)
    owner_id, other_owner_id = owner.id, other_owner.id
    dr = await CreateDeletionRequest(requester=owner_id, group_id=group.id).execute()
    dr_id = dr.id

    levels = (await client.get(f"{DR_URL}/{dr_id}/reviewers")).json()["reviewers_by_level"]
    assert levels[0]["owner_level"] == "group_owners"
    assert [u["id"] for u in levels[0]["reviewers"]] == [other_owner_id]
    mock_user(other_owner_id)
    assert [i["id"] for i in (await client.get(DR_URL, params={"assignee_user_id": "@me"})).json()["items"]] == [dr_id]


async def test_deleting_the_target_tells_its_former_owners(
    db: Db, client: AsyncClient, mock_user: Any, notifications: dict[str, Any]
) -> None:
    group_id, owner_id = await _owned_group(db)
    requester = await OktaUserFactory.create_async()
    dr = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    dr_id = dr.id

    mock_user(owner_id)
    assert (await client.delete(f"/api/groups/{group_id}")).status_code == 200
    stored = (await client.get(f"{DR_URL}/{dr_id}")).json()
    assert stored["status"] == AccessRequestStatus.REJECTED
    assert stored["resolver"]["id"] == owner_id
    # Reviewers come from before the delete ended the group's ownerships.
    assert [u.id for u in notifications["completed"].call_args.kwargs["approvers"]] == [owner_id]


async def test_unmanaging_the_group_closes_its_deletion_requests(db: Db) -> None:
    from api.operations import UnmanageGroup

    group_id, _ = await _owned_group(db)
    dr = await CreateDeletionRequest(requester=await OktaUserFactory.create_async(), group_id=group_id).execute()
    dr_id = dr.id
    group = await db.session.get(OktaGroup, group_id)
    assert group is not None
    group.is_managed = False
    await db.session.commit()

    await UnmanageGroup(group=group_id).execute()
    stored = await db.session.get(DeletionRequest, dr_id)
    assert stored is not None
    await db.session.refresh(stored)
    assert stored.status == AccessRequestStatus.REJECTED
    assert "no longer managed" in stored.resolution_reason


async def test_search_matches_the_target_name(db: Db, client: AsyncClient, mock_user: Any) -> None:
    """`q` matches the target group's or app's name, case-insensitively, including a deleted target."""
    group = await OktaGroupFactory.create_async(name="Engineering-Tools")
    owner = await OktaUserFactory.create_async()
    await OktaUserGroupMemberFactory.create_async(user_id=owner.id, group_id=group.id, is_owner=True)
    app = await AppFactory.create_async(name="Spreadsheets")
    unrelated = await OktaGroupFactory.create_async(name="Marketing-Site")
    group_id, owner_id, app_id = group.id, owner.id, app.id
    requester = await OktaUserFactory.create_async()
    group_request = await CreateDeletionRequest(requester=requester, group_id=group_id).execute()
    app_request = await CreateDeletionRequest(requester=requester, app_id=app_id).execute()
    await CreateDeletionRequest(requester=requester, group_id=unrelated.id).execute()
    group_request_id, app_request_id = group_request.id, app_request.id

    mock_user(owner_id)
    assert (await client.put(f"{DR_URL}/{group_request_id}", json={"approved": True})).status_code == 200
    assert await _deleted(db, OktaGroup, group_id)

    found = (await client.get(DR_URL, params={"q": "engineering-TOOLS"})).json()
    assert [i["id"] for i in found["items"]] == [group_request_id]
    assert found["total"] == 1
    found = (await client.get(DR_URL, params={"q": "spreadsheet"})).json()
    assert [i["id"] for i in found["items"]] == [app_request_id]
    assert found["total"] == 1
