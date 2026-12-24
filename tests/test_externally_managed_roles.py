"""Owners of externally managed roles.

Access manages who owns a role whose membership is external, so its owners can
make role requests on its behalf. Nothing else about the role, and nothing about
other unmanaged groups, is managed in Access.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from pytest_mock import MockerFixture
from sqlalchemy import select

from api.config import settings
from api.extensions import Db
from api.integrity import verify_and_fix_unmanaged_groups
from api.models import (
    AccessRequest,
    AccessRequestStatus,
    OktaGroup,
    OktaGroupTagMap,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleRequest,
    Tag,
)
from api.models.tag import constraint_applies, effective_constraint, effective_ended_at
from api.operations import ApproveAccessRequest, CreateAccessRequest, ModifyGroupsTimeLimit
from api.routers._eager import effective_constraint_options
from api.services import okta
from tests.factories import (
    AccessRequestFactory,
    OktaGroupFactory,
    OktaGroupTagMapFactory,
    OktaUserFactory,
    OktaUserGroupMemberFactory,
    RoleGroupFactory,
    RoleRequestFactory,
    TagFactory,
)


async def _access_admin(db: Db) -> OktaUser:
    admin = (await db.session.scalars(select(OktaUser).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))).one()
    return admin


async def _active_owner_ids(db: Db, group_id: str) -> set[str]:
    rows = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(OktaUserGroupMember.group_id == group_id)
            .where(OktaUserGroupMember.is_owner.is_(True))
            .where(OktaUserGroupMember.ended_at.is_(None))
        )
    ).all()
    return {r.user_id for r in rows}


async def _load(db: Db, group_id: str) -> OktaGroup:
    db.session.expire_all()
    return (
        await db.session.scalars(
            select(RoleGroup).options(*effective_constraint_options()).where(RoleGroup.id == group_id)
        )
    ).one()


async def _seed(db: Db, *rows: Any) -> None:
    db.session.add_all(rows)
    await db.session.commit()


def _members(**changes: list[str] | str) -> dict[str, Any]:
    """A members PUT body; the endpoint requires all four lists."""
    return {"members_to_add": [], "members_to_remove": [], "owners_to_add": [], "owners_to_remove": [], **changes}


# --- Owner changes -----------------------------------------------------------
# Routes and operations expire the session, so tests capture ids before calling them.


async def test_admin_adds_owner_to_externally_managed_role(client: AsyncClient, db: Db, mocker: MockerFixture) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    user = OktaUserFactory.build()
    await _seed(db, role, user)
    role_id, user_id = role.id, user.id
    add_owner_spy = mocker.patch.object(okta, "add_owner_to_group")

    rep = await client.put(f"/api/groups/{role_id}/members", json=_members(owners_to_add=[user_id]))

    assert rep.status_code == 200, rep.text
    assert user_id in await _active_owner_ids(db, role_id)
    # Owners of an externally managed role live only in Access.
    assert add_owner_spy.call_count == 0


async def test_role_owner_adds_and_removes_owners(client: AsyncClient, db: Db, mock_user: Any) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    owner = OktaUserFactory.build()
    other = OktaUserFactory.build()
    await _seed(db, role, owner, other)
    role_id, owner_id, other_id = role.id, owner.id, other.id
    await OktaUserGroupMemberFactory.create_async(user_id=owner_id, group_id=role_id, is_owner=True)
    mock_user(owner)

    rep = await client.put(f"/api/groups/{role_id}/members", json=_members(owners_to_add=[other_id]))
    assert rep.status_code == 200, rep.text
    assert await _active_owner_ids(db, role_id) == {owner_id, other_id}

    rep = await client.put(f"/api/groups/{role_id}/members", json=_members(owners_to_remove=[other_id]))
    assert rep.status_code == 200, rep.text
    assert await _active_owner_ids(db, role_id) == {owner_id}


async def test_non_owner_cannot_add_owners(client: AsyncClient, db: Db, mock_user: Any) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    outsider = OktaUserFactory.build()
    await _seed(db, role, outsider)
    role_id, outsider_id = role.id, outsider.id
    mock_user(outsider)

    rep = await client.put(f"/api/groups/{role_id}/members", json=_members(owners_to_add=[outsider_id]))

    assert rep.status_code == 403


async def test_members_of_externally_managed_role_cannot_change(client: AsyncClient, db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    user = OktaUserFactory.build()
    await _seed(db, role, user)
    role_id, user_id = role.id, user.id

    for body in (
        _members(members_to_add=[user_id]),
        _members(members_to_remove=[user_id]),
        _members(owners_to_add=[user_id], members_to_add=[user_id]),
    ):
        rep = await client.put(f"/api/groups/{role_id}/members", json=body)
        assert rep.status_code == 400, body
    assert await _active_owner_ids(db, role_id) == set()


async def test_leftover_owner_of_unmanaged_group_gains_nothing(client: AsyncClient, db: Db, mock_user: Any) -> None:
    group = OktaGroupFactory.build(is_managed=False)
    owner = OktaUserFactory.build()
    other = OktaUserFactory.build()
    await _seed(db, group, owner, other)
    group_id, owner_id, other_id = group.id, owner.id, other.id
    await OktaUserGroupMemberFactory.create_async(user_id=owner_id, group_id=group_id, is_owner=True)
    mock_user(owner)

    rep = await client.put(f"/api/groups/{group_id}/members", json=_members(owners_to_add=[other_id]))
    assert rep.status_code == 400

    rep = await client.post("/api/requests", json={"group_id": group_id, "group_owner": True})
    assert rep.status_code == 400


# --- Ownership requests ------------------------------------------------------


async def test_ownership_request_for_externally_managed_role(client: AsyncClient, db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    await _seed(db, role)

    rep = await client.post("/api/requests", json={"group_id": role.id, "group_owner": True, "reason": "x"})

    assert rep.status_code == 201, rep.text
    assert rep.json()["request_ownership"] is True


async def test_membership_request_for_externally_managed_role_rejected(client: AsyncClient, db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    await _seed(db, role)

    rep = await client.post("/api/requests", json={"group_id": role.id, "group_owner": False, "reason": "x"})

    assert rep.status_code == 400


async def test_approve_ownership_request_for_externally_managed_role(db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    requester = OktaUserFactory.build()
    await _seed(db, role, requester)
    role_id, requester_id = role.id, requester.id
    admin = await _access_admin(db)

    request = await CreateAccessRequest(
        requester_user=requester, requested_group=role, request_ownership=True, request_reason="x"
    ).execute()
    assert request is not None
    request_id = request.id
    await ApproveAccessRequest(access_request=request_id, approver_user=admin, approval_reason="ok").execute()

    assert requester_id in await _active_owner_ids(db, role_id)
    db.session.expire_all()
    refreshed = await db.session.get(AccessRequest, request_id)
    assert refreshed is not None
    assert refreshed.status == AccessRequestStatus.APPROVED


async def test_create_membership_request_operation_returns_none(db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    requester = OktaUserFactory.build()
    await _seed(db, role, requester)

    request = await CreateAccessRequest(
        requester_user=requester, requested_group=role, request_ownership=False, request_reason="x"
    ).execute()

    assert request is None


# --- Unmanaging --------------------------------------------------------------


async def _status(db: Db, model: type[AccessRequest] | type[RoleRequest], request_id: str) -> AccessRequestStatus:
    row = await db.session.get(model, request_id)
    assert row is not None
    return row.status


async def test_integrity_pass_keeps_role_made_and_ownership_requests(db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    target = OktaGroupFactory.build()
    requester = OktaUserFactory.build()
    await _seed(db, role, target, requester)
    role_request = RoleRequestFactory.build(
        requester_user_id=requester.id, requester_role_id=role.id, requested_group_id=target.id
    )
    ownership_request = AccessRequestFactory.build(
        requester_user_id=requester.id, requested_group_id=role.id, request_ownership=True
    )
    membership_request = AccessRequestFactory.build(
        requester_user_id=requester.id, requested_group_id=role.id, request_ownership=False
    )
    await _seed(db, role_request, ownership_request, membership_request)
    role_request_id, ownership_id, membership_id = role_request.id, ownership_request.id, membership_request.id

    await verify_and_fix_unmanaged_groups()

    db.session.expire_all()
    assert await _status(db, RoleRequest, role_request_id) == AccessRequestStatus.PENDING
    assert await _status(db, AccessRequest, ownership_id) == AccessRequestStatus.PENDING
    assert await _status(db, AccessRequest, membership_id) == AccessRequestStatus.REJECTED


async def test_integrity_pass_still_rejects_requests_for_unmanaged_group(db: Db) -> None:
    group = OktaGroupFactory.build(is_managed=False)
    requester = OktaUserFactory.build()
    await _seed(db, group, requester)
    ownership_request = AccessRequestFactory.build(
        requester_user_id=requester.id, requested_group_id=group.id, request_ownership=True
    )
    await _seed(db, ownership_request)
    ownership_id = ownership_request.id

    await verify_and_fix_unmanaged_groups()

    db.session.expire_all()
    assert await _status(db, AccessRequest, ownership_id) == AccessRequestStatus.REJECTED


async def test_role_request_from_externally_managed_role(client: AsyncClient, db: Db, mock_user: Any) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    target = OktaGroupFactory.build()
    owner = OktaUserFactory.build()
    await _seed(db, role, target, owner)
    role_id, target_id = role.id, target.id
    await OktaUserGroupMemberFactory.create_async(user_id=owner.id, group_id=role_id, is_owner=True)
    mock_user(owner)

    rep = await client.post("/api/role-requests", json={"role_id": role_id, "group_id": target_id, "reason": "x"})
    assert rep.status_code == 201, rep.text

    await verify_and_fix_unmanaged_groups()

    db.session.expire_all()
    assert await _status(db, RoleRequest, rep.json()["id"]) == AccessRequestStatus.PENDING


# --- Tags --------------------------------------------------------------------


async def _tagged_role(db: Db, constraints: dict[str, Any], *, is_managed: bool = False) -> RoleGroup:
    role = RoleGroupFactory.build(is_managed=is_managed)
    tag = TagFactory.build(constraints=constraints)
    await _seed(db, role, tag)
    await _seed(db, OktaGroupTagMapFactory.build(group_id=role.id, tag_id=tag.id))
    return role


async def test_only_owner_constraints_apply_to_externally_managed_role(db: Db) -> None:
    role = await _tagged_role(
        db,
        {
            Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY: 86400,
            Tag.REQUIRE_OWNER_REASON_CONSTRAINT_KEY: True,
            Tag.DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY: True,
            Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY: 86400,
            Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY: True,
        },
    )
    loaded = await _load(db, role.id)

    assert effective_constraint(Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY, loaded) == 86400
    assert effective_constraint(Tag.REQUIRE_OWNER_REASON_CONSTRAINT_KEY, loaded) is True
    assert effective_constraint(Tag.DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY, loaded) is True
    assert effective_constraint(Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY, loaded) is None
    assert effective_constraint(Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY, loaded) is None
    assert effective_ended_at(Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY, loaded, None) is not None
    assert effective_ended_at(Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY, loaded, None) is None


async def test_no_constraints_apply_to_other_unmanaged_groups(db: Db) -> None:
    group = OktaGroupFactory.build(is_managed=False)
    await _seed(db, group)

    for key in Tag.CONSTRAINTS:
        assert constraint_applies(key, group) is False


async def test_owner_time_limit_caps_added_owner(client: AsyncClient, db: Db) -> None:
    role = await _tagged_role(db, {Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY: 86400})
    user = OktaUserFactory.build()
    await _seed(db, user)
    role_id, user_id = role.id, user.id

    rep = await client.put(f"/api/groups/{role_id}/members", json=_members(owners_to_add=[user_id]))
    assert rep.status_code == 200, rep.text

    db.session.expire_all()
    ownership = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(OktaUserGroupMember.group_id == role_id)
            .where(OktaUserGroupMember.user_id == user_id)
        )
    ).one()
    assert ownership.ended_at is not None
    assert ownership.ended_at.replace(tzinfo=UTC) <= datetime.now(UTC) + timedelta(days=1, minutes=1)


async def test_owner_reason_required(client: AsyncClient, db: Db) -> None:
    role = await _tagged_role(db, {Tag.REQUIRE_OWNER_REASON_CONSTRAINT_KEY: True})
    user = OktaUserFactory.build()
    await _seed(db, user)
    role_id, user_id = role.id, user.id

    rep = await client.put(f"/api/groups/{role_id}/members", json=_members(owners_to_add=[user_id]))
    assert rep.status_code == 400

    rep = await client.put(
        f"/api/groups/{role_id}/members",
        json=_members(owners_to_add=[user_id], created_reason="needs to make role requests"),
    )
    assert rep.status_code == 200, rep.text


async def test_owner_self_add_disallowed(client: AsyncClient, db: Db, mock_user: Any) -> None:
    role = await _tagged_role(db, {Tag.DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY: True})
    owner = OktaUserFactory.build()
    await _seed(db, owner)
    role_id, owner_id = role.id, owner.id
    await OktaUserGroupMemberFactory.create_async(
        user_id=owner_id, group_id=role_id, is_owner=True, ended_at=datetime.now() + timedelta(days=1)
    )
    mock_user(owner)

    rep = await client.put(f"/api/groups/{role_id}/members", json=_members(owners_to_add=[owner_id]))

    assert rep.status_code == 400


async def test_attaching_owner_time_limit_caps_existing_owners(db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    owner = OktaUserFactory.build()
    tag = TagFactory.build(constraints={Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY: 86400})
    await _seed(db, role, owner, tag)
    role_id, tag_id = role.id, tag.id
    await OktaUserGroupMemberFactory.create_async(user_id=owner.id, group_id=role_id, is_owner=True)

    await ModifyGroupsTimeLimit(groups=[role_id], tags=[tag_id]).execute()

    db.session.expire_all()
    ownership = (
        await db.session.scalars(select(OktaUserGroupMember).where(OktaUserGroupMember.group_id == role_id))
    ).one()
    assert ownership.ended_at is not None


async def test_tags_only_edit_of_externally_managed_role(client: AsyncClient, db: Db) -> None:
    role = RoleGroupFactory.build(is_managed=False)
    tag = TagFactory.build(constraints={Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY: 86400})
    await _seed(db, role, tag)
    role_id, tag_id = role.id, tag.id
    body = {"type": "role_group", "name": role.name, "description": role.description}

    rep = await client.put(f"/api/groups/{role_id}", json={**body, "tags_to_add": [tag_id]})
    assert rep.status_code == 200, rep.text
    tag_ids = (
        await db.session.scalars(select(OktaGroupTagMap.tag_id).where(OktaGroupTagMap.group_id == role_id))
    ).all()
    assert list(tag_ids) == [tag_id]

    for change in (
        {"name": RoleGroup.ROLE_GROUP_NAME_PREFIX + "Renamed"},
        {"description": "changed"},
        {"type": "okta_group"},
    ):
        rep = await client.put(f"/api/groups/{role_id}", json={**body, **change})
        assert rep.status_code == 400, change


async def test_tags_cannot_be_added_to_other_unmanaged_groups(client: AsyncClient, db: Db) -> None:
    group = OktaGroupFactory.build(is_managed=False)
    tag = TagFactory.build()
    await _seed(db, group, tag)

    rep = await client.put(
        f"/api/groups/{group.id}",
        json={"type": "okta_group", "name": group.name, "description": group.description, "tags_to_add": [tag.id]},
    )

    assert rep.status_code == 400


async def test_non_admin_owner_cannot_remove_tags(client: AsyncClient, db: Db, mock_user: Any) -> None:
    role = await _tagged_role(db, {Tag.OWNER_TIME_LIMIT_CONSTRAINT_KEY: 86400})
    owner = OktaUserFactory.build()
    await _seed(db, owner)
    role_id = role.id
    body = {"type": "role_group", "name": role.name, "description": role.description}
    await OktaUserGroupMemberFactory.create_async(user_id=owner.id, group_id=role_id, is_owner=True)
    tag_id = (await db.session.scalars(select(OktaGroupTagMap.tag_id).where(OktaGroupTagMap.group_id == role_id))).one()
    mock_user(owner)

    rep = await client.put(f"/api/groups/{role_id}", json={**body, "tags_to_remove": [tag_id]})

    assert rep.status_code == 403
