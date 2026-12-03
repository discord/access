"""Named owners and members on group requests."""

import json
import logging
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from faker import Faker
from httpx import AsyncClient
from okta.models import Group
from pytest_mock import MockerFixture
from sqlalchemy import func, or_, select

from api.config import settings
from api.exceptions import InvalidRequestError
from api.extensions import Db
from api.models import (
    AccessRequestStatus,
    App,
    AppGroup,
    GroupRequest,
    NamedGrants,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
    Tag,
)
from api.operations import ApproveGroupRequest, CreateGroupRequest
from api.plugins import ConditionalAccessResponse
from api.services import okta
from tests.factories import (
    AppFactory,
    AppGroupFactory,
    AppTagMapFactory,
    OktaUserFactory,
    OktaUserGroupMemberFactory,
    RoleGroupFactory,
    TagFactory,
)

GR_URL = "/api/group-requests"
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def _okta(mocker: MockerFixture, faker: Faker) -> None:  # type: ignore[type-arg]
    mocker.patch.object(
        okta, "create_group", side_effect=lambda name, desc: Group.from_dict({"id": faker.pystr(20, 20)})
    )
    mocker.patch.object(okta, "add_owner_to_group")
    mocker.patch.object(okta, "add_user_to_group")


async def _admin(db: Db) -> OktaUser:
    return (await db.session.scalars(select(OktaUser).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))).one()


async def _grants(db: Db, group_id: str) -> dict[str, Any]:
    """The active direct user grants and role grants on a group."""
    active_user = or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now())
    active_role = or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now())
    users = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(OktaUserGroupMember.group_id == group_id)
            .where(OktaUserGroupMember.role_group_map_id.is_(None))
            .where(active_user)
        )
    ).all()
    roles = (
        await db.session.scalars(select(RoleGroupMap).where(RoleGroupMap.group_id == group_id).where(active_role))
    ).all()
    return {
        "owner_users": {m.user_id: m.ended_at for m in users if m.is_owner},
        "member_users": {m.user_id: m.ended_at for m in users if not m.is_owner},
        "owner_roles": {m.role_group_id: m.ended_at for m in roles if m.is_owner},
        "member_roles": {m.role_group_id: m.ended_at for m in roles if not m.is_owner},
    }


def _close(actual: datetime | None, expected: datetime) -> bool:
    assert actual is not None
    return abs(actual.replace(tzinfo=UTC) - expected) < timedelta(minutes=5)


async def test_request_without_owners_defaults_to_requester(db: Db) -> None:
    requester = await OktaUserFactory.create_async()
    gr = await CreateGroupRequest(
        requester=requester, requested_group_name="Plain", requested_group_type="okta_group"
    ).execute()
    assert gr is not None
    assert gr.requested_grants.owner_user_ids == [requester.id]
    assert gr.requested_grants.owner_role_ids == []


async def test_approval_grants_named_owners_and_members(db: Db, client: AsyncClient) -> None:
    requester = await OktaUserFactory.create_async()
    owner = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    owner_role = await RoleGroupFactory.create_async()
    member_role = await RoleGroupFactory.create_async()
    ids = {
        "requester": requester.id,
        "owner": owner.id,
        "member": member.id,
        "owner_role": owner_role.id,
        "member_role": member_role.id,
    }
    owner_end = datetime.now(UTC) + 30 * DAY
    member_end = datetime.now(UTC) + 10 * DAY

    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Named",
        requested_group_type="okta_group",
        request_reason="bootstrap",
        requested_grants=NamedGrants(
            owner_user_ids=[owner.id],
            owner_role_ids=[owner_role.id],
            member_user_ids=[member.id],
            member_role_ids=[member_role.id],
        ),
        requested_ownership_ending_at=owner_end,
        requested_membership_ending_at=member_end,
    ).execute()
    assert gr is not None
    gr_id = gr.id

    rep = await client.put(f"{GR_URL}/{gr_id}", json={"approved": True, "reason": "ok"})
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert data["status"] == AccessRequestStatus.APPROVED
    assert data["resolved_grants"]["owner_user_ids"] == [ids["owner"]]
    assert data["resolved_grants"]["owner_role_ids"] == [ids["owner_role"]]
    assert data["resolved_grants"]["member_user_ids"] == [ids["member"]]
    assert data["resolved_grants"]["member_role_ids"] == [ids["member_role"]]
    assert {u["id"] for u in data["named_users"]} == {ids["owner"], ids["member"]}
    assert {r["id"] for r in data["named_roles"]} == {ids["owner_role"], ids["member_role"]}

    grants = await _grants(db, data["approved_group_id"])
    # The requester named other owners, so it is not made an owner.
    assert set(grants["owner_users"]) == {ids["owner"]}
    assert _close(grants["owner_users"][ids["owner"]], owner_end)
    assert _close(grants["member_users"][ids["member"]], member_end)
    assert _close(grants["owner_roles"][ids["owner_role"]], owner_end)
    assert _close(grants["member_roles"][ids["member_role"]], member_end)
    assert set(grants["member_roles"]) == {ids["member_role"]}


async def test_approver_can_replace_named_grants(db: Db, client: AsyncClient) -> None:
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    replacement = await OktaUserFactory.create_async()
    replacement_id = replacement.id
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Replace",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id]),
    ).execute()
    assert gr is not None

    rep = await client.put(
        f"{GR_URL}/{gr.id}",
        json={"approved": True, "resolved_grants": {"owner_user_ids": [replacement_id]}},
    )
    assert rep.status_code == 200, rep.text
    grants = await _grants(db, rep.json()["approved_group_id"])
    assert set(grants["owner_users"]) == {replacement_id}
    assert grants["member_users"] == {}


async def test_approver_cannot_remove_every_owner(db: Db, client: AsyncClient) -> None:
    gr = await CreateGroupRequest(
        requester=await OktaUserFactory.create_async(),
        requested_group_name="Ownerless",
        requested_group_type="okta_group",
    ).execute()
    assert gr is not None
    gr_id = gr.id

    rep = await client.put(
        f"{GR_URL}/{gr_id}",
        json={"approved": True, "resolved_grants": {}},
    )
    assert rep.status_code == 400
    assert (await client.get(f"{GR_URL}/{gr_id}")).json()["status"] == AccessRequestStatus.PENDING


async def test_create_validates_named_grants(db: Db, client: AsyncClient) -> None:
    role = await RoleGroupFactory.create_async()
    role_id = role.id

    rep = await client.post(
        GR_URL,
        json={
            "requested_group_name": "Bad",
            "requested_group_type": "okta_group",
            "requested_grants": {"owner_user_ids": ["x"]},
        },
    )
    assert rep.status_code == 400
    assert "Unknown owner user ids: x" in rep.json()["detail"]

    rep = await client.post(
        GR_URL,
        json={
            "requested_group_name": "Bad",
            "requested_group_type": "okta_group",
            "requested_grants": {"member_role_ids": ["y"]},
        },
    )
    assert rep.status_code == 400
    assert "Unknown member role ids: y" in rep.json()["detail"]

    rep = await client.post(
        GR_URL,
        json={
            "requested_group_name": "Role-Nested",
            "requested_group_type": "role_group",
            "requested_grants": {"member_role_ids": [role_id]},
        },
    )
    assert rep.status_code == 400
    assert "Roles cannot be added to other Roles" in rep.json()["detail"]


async def test_member_tag_time_limit_caps_member_grants(db: Db) -> None:
    app = await AppFactory.create_async()
    tag = await TagFactory.create_async(constraints={Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY: 7 * 86400})
    await AppTagMapFactory.create_async(app_id=app.id, tag_id=tag.id)
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    member_id = member.id
    admin = await _admin(db)

    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name=f"App-{app.name}-Capped",
        requested_group_type="app_group",
        requested_app_id=app.id,
        requested_grants=NamedGrants(member_user_ids=[member.id]),
        requested_membership_ending_at=datetime.now(UTC) + 30 * DAY,
    ).execute()
    assert gr is not None
    # The request carries no tags of its own, so the app's limit applies at approval.
    await ApproveGroupRequest(group_request=gr, approver_user=admin).execute()
    await db.session.refresh(gr)

    expected = datetime.now(UTC) + 7 * DAY
    assert _close(gr.resolved_membership_ending_at, expected)
    # Ownership carries no limit, so the requester's ownership stays indefinite.
    assert gr.resolved_ownership_ending_at is None
    assert gr.approved_group_id is not None
    grants = await _grants(db, gr.approved_group_id)
    assert _close(grants["member_users"][member_id], expected)


@pytest.mark.parametrize(
    ("requested_days", "plugin_days", "expected_days"),
    [(None, 7, 7), (3, 7, 3), (7, 3, 3)],
)
async def test_plugin_membership_ending_at_caps_members(
    db: Db, mocker: MockerFixture, requested_days: int | None, plugin_days: int, expected_days: int
) -> None:
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    member_id = member.id
    mocker.patch(
        "api.operations.create_group_request.evaluate_conditional_access",
        return_value=[
            ConditionalAccessResponse(
                approved=True,
                membership_ending_at=datetime.now(UTC) + plugin_days * DAY,
            )
        ],
    )

    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Plugin",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id]),
        requested_membership_ending_at=(
            datetime.now(UTC) + requested_days * DAY if requested_days is not None else None
        ),
    ).execute()
    assert gr is not None
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.APPROVED
    assert gr.approved_group_id is not None
    grants = await _grants(db, gr.approved_group_id)
    assert _close(grants["member_users"][member_id], datetime.now(UTC) + expected_days * DAY)
    # `membership_ending_at` leaves the owner grants alone.
    assert grants["owner_users"] == {gr.requester_user_id: None}


async def test_past_membership_window_blocks_approval(db: Db) -> None:
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Lapsed",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id]),
    ).execute()
    assert gr is not None
    gr.requested_membership_ending_at = datetime.now(UTC) - DAY
    await db.session.commit()

    with pytest.raises(InvalidRequestError, match="membership window"):
        await ApproveGroupRequest(group_request=gr, approver_user=await _admin(db)).execute()


async def _app_owner(db: Db, app: App) -> OktaUser:
    owner_group = await AppGroupFactory.create_async(
        app_id=app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"
        f"{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
    )
    owner = await OktaUserFactory.create_async()
    await OktaUserGroupMemberFactory.create_async(user_id=owner.id, group_id=owner_group.id, is_owner=True)
    return owner


async def _self_add_tagged_app(db: Db, key: str) -> App:
    app = await AppFactory.create_async()
    tag = await TagFactory.create_async(constraints={key: True})
    await AppTagMapFactory.create_async(app_id=app.id, tag_id=tag.id)
    return app


async def test_approver_cannot_approve_own_ownership_against_self_add_constraint(db: Db) -> None:
    app = await _self_add_tagged_app(db, Tag.DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY)
    approver = await _app_owner(db, app)
    requester = await OktaUserFactory.create_async()

    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name=f"App-{app.name}-SelfOwner",
        requested_group_type="app_group",
        requested_app_id=app.id,
        requested_grants=NamedGrants(owner_user_ids=[approver.id]),
    ).execute()
    assert gr is not None

    with pytest.raises(InvalidRequestError, match="restricted from re-adding themself as owner"):
        await ApproveGroupRequest(group_request=gr, approver_user=approver).execute()
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.PENDING
    assert gr.approved_group_id is None


async def test_approver_cannot_add_own_role_as_member_against_self_add_constraint(db: Db) -> None:
    app = await _self_add_tagged_app(db, Tag.DISALLOW_SELF_ADD_MEMBERSHIP_CONSTRAINT_KEY)
    approver = await _app_owner(db, app)
    role: RoleGroup = await RoleGroupFactory.create_async()
    await OktaUserGroupMemberFactory.create_async(user_id=approver.id, group_id=role.id, is_owner=False)
    requester = await OktaUserFactory.create_async()

    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name=f"App-{app.name}-SelfRole",
        requested_group_type="app_group",
        requested_app_id=app.id,
        requested_grants=NamedGrants(member_role_ids=[role.id]),
    ).execute()
    assert gr is not None

    with pytest.raises(InvalidRequestError, match="restricted from adding .* as a member"):
        await ApproveGroupRequest(group_request=gr, approver_user=approver).execute()


async def test_app_owner_auto_approval_skips_blocked_self_grant(db: Db) -> None:
    app = await _self_add_tagged_app(db, Tag.DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY)
    app_owner = await _app_owner(db, app)
    other_owner = await OktaUserFactory.create_async()
    app_owner_id, other_owner_id = app_owner.id, other_owner.id

    gr = await CreateGroupRequest(
        requester=app_owner,
        requested_group_name=f"App-{app.name}-Auto",
        requested_group_type="app_group",
        requested_app_id=app.id,
        requested_grants=NamedGrants(owner_user_ids=[app_owner.id, other_owner.id]),
    ).execute()
    assert gr is not None
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.APPROVED
    assert gr.resolved_grants.owner_user_ids == [other_owner_id]
    assert gr.approved_group_id is not None
    grants = await _grants(db, gr.approved_group_id)
    assert app_owner_id not in grants["owner_users"]
    assert other_owner_id in grants["owner_users"]


async def test_admin_is_exempt_from_self_add_constraint(db: Db) -> None:
    app = await _self_add_tagged_app(db, Tag.DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY)
    admin = await _admin(db)
    requester = await OktaUserFactory.create_async()

    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name=f"App-{app.name}-Admin",
        requested_group_type="app_group",
        requested_app_id=app.id,
        requested_grants=NamedGrants(owner_user_ids=[admin.id]),
    ).execute()
    assert gr is not None
    await ApproveGroupRequest(group_request=gr, approver_user=admin).execute()
    refreshed = await db.session.get(GroupRequest, gr.id)
    assert refreshed is not None
    await db.session.refresh(refreshed)
    assert refreshed.status == AccessRequestStatus.APPROVED


async def test_plugin_approval_grants_what_the_request_names(db: Db, mocker: MockerFixture) -> None:
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    member_id = member.id
    mocker.patch(
        "api.operations.create_group_request.evaluate_conditional_access",
        return_value=[ConditionalAccessResponse(approved=True, reason="rule")],
    )

    named = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Named-Approved",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id]),
    ).execute()
    assert named is not None
    await db.session.refresh(named)
    assert named.status == AccessRequestStatus.APPROVED
    assert named.approved_group_id is not None
    assert set((await _grants(db, named.approved_group_id))["member_users"]) == {member_id}


async def test_no_membership_window_without_members(db: Db) -> None:
    tag = await TagFactory.create_async(constraints={Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY: 86400})
    requester = await OktaUserFactory.create_async()
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Ownerly",
        requested_group_type="okta_group",
        requested_group_tags=[tag.id],
    ).execute()
    assert gr is not None
    assert gr.requested_membership_ending_at is None

    # Even a stale membership date doesn't block a request that grants no membership.
    gr.requested_membership_ending_at = datetime.now(UTC) - DAY
    await db.session.commit()
    await ApproveGroupRequest(group_request=gr, approver_user=await _admin(db)).execute()
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.APPROVED
    assert gr.resolved_membership_ending_at is None


async def test_approver_sets_membership_end_date(db: Db, client: AsyncClient) -> None:
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    member_id = member.id
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Approver-Dates",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id]),
        requested_membership_ending_at=datetime.now(UTC) + 10 * DAY,
    ).execute()
    assert gr is not None
    chosen = datetime.now(UTC) + 3 * DAY

    # Like the ownership end date, a sent membership end date replaces the requested one.
    rep = await client.put(
        f"{GR_URL}/{gr.id}", json={"approved": True, "resolved_membership_ending_at": chosen.isoformat()}
    )
    assert rep.status_code == 200, rep.text
    grants = await _grants(db, rep.json()["approved_group_id"])
    assert _close(grants["member_users"][member_id], chosen)


async def test_app_owner_auto_approval_failure_leaves_request_pending(db: Db) -> None:
    app = await AppFactory.create_async()
    app_owner = await _app_owner(db, app)
    member = await OktaUserFactory.create_async()

    # An already-passed membership window makes the auto-approval fail; the request
    # is saved, so it goes to reviewers instead of the caller getting an error.
    gr = await CreateGroupRequest(
        requester=app_owner,
        requested_group_name=f"App-{app.name}-Lapsed",
        requested_group_type="app_group",
        requested_app_id=app.id,
        requested_grants=NamedGrants(member_user_ids=[member.id]),
        requested_membership_ending_at=datetime.now(UTC) - DAY,
    ).execute()
    assert gr is not None
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.PENDING


async def test_failed_grant_still_approves_with_the_rest(db: Db, mocker: MockerFixture) -> None:
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    good_role = await RoleGroupFactory.create_async()
    bad_role = await RoleGroupFactory.create_async()
    ids = {"member": member.id, "good": good_role.id, "bad": bad_role.id}
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Partial",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id], member_role_ids=[good_role.id, bad_role.id]),
    ).execute()
    assert gr is not None
    gr_id = gr.id

    from api.operations import modify_role_groups

    real_execute = modify_role_groups.ModifyRoleGroups.execute

    async def flaky(self: Any) -> Any:
        if self.role_group_id == ids["bad"]:
            raise RuntimeError("role vanished")
        return await real_execute(self)

    mocker.patch.object(modify_role_groups.ModifyRoleGroups, "execute", flaky)
    await ApproveGroupRequest(group_request=gr_id, approver_user=await _admin(db)).execute()

    reloaded = await db.session.get(GroupRequest, gr_id)
    assert reloaded is not None
    await db.session.refresh(reloaded)
    assert reloaded.status == AccessRequestStatus.APPROVED
    assert reloaded.resolved_grants.member_role_ids == [ids["good"]]
    assert f"member role {ids['bad']}" in reloaded.resolution_reason
    assert reloaded.approved_group_id is not None
    grants = await _grants(db, reloaded.approved_group_id)
    assert set(grants["member_roles"]) == {ids["good"]}
    assert set(grants["member_users"]) == {ids["member"]}


async def test_approval_audit_records_what_was_granted(
    db: Db, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    requester = await OktaUserFactory.create_async()
    member = await OktaUserFactory.create_async()
    requester_id, member_id = requester.id, member.id
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Audited",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id]),
        requested_membership_ending_at=datetime.now(UTC) + 5 * DAY,
    ).execute()
    assert gr is not None

    with caplog.at_level(logging.INFO, logger="access.audit"):
        rep = await client.put(f"{GR_URL}/{gr.id}", json={"approved": True})
    assert rep.status_code == 200, rep.text
    entry = next(
        json.loads(r.getMessage())
        for r in caplog.records
        if r.name == "access.audit" and json.loads(r.getMessage())["event_type"] == "GROUP_REQUEST_APPROVE"
    )
    granted = entry["group_request"]["resolved_grants"]
    assert granted["owner_user_ids"] == [requester_id]
    assert granted["member_user_ids"] == [member_id]
    assert entry["group_request"]["resolved_membership_ending_at"] is not None


async def test_named_grants_need_the_justification_the_tags_require(db: Db, client: AsyncClient) -> None:
    tag = await TagFactory.create_async(constraints={Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY: True})
    member = await OktaUserFactory.create_async()
    tag_id, member_id = tag.id, member.id
    body = {
        "requested_group_name": "Justified",
        "requested_group_type": "okta_group",
        "requested_group_tags": [tag_id],
        "request_reason": "a home for the team",
        "requested_grants": {"member_user_ids": [member_id]},
    }

    # The request reason says why the group should exist, not why its members need it.
    rep = await client.post(GR_URL, json=body)
    assert rep.status_code == 400
    assert "access justification" in rep.json()["detail"]

    gr = await CreateGroupRequest(
        requester=await OktaUserFactory.create_async(),
        requested_group_name="Justified",
        requested_group_type="okta_group",
        requested_group_tags=[tag_id],
        requested_grants=NamedGrants(member_user_ids=[member_id]),
        access_reason="On call for the service",
    ).execute()
    assert gr is not None
    rep = await client.put(f"{GR_URL}/{gr.id}", json={"approved": True})
    assert rep.status_code == 200, rep.text
    membership = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(OktaUserGroupMember.group_id == rep.json()["approved_group_id"])
            .where(OktaUserGroupMember.user_id == member_id)
        )
    ).one()
    assert membership.created_reason == "On call for the service"


async def test_requesters_own_ownership_needs_no_justification(db: Db) -> None:
    tag = await TagFactory.create_async(constraints={Tag.REQUIRE_OWNER_REASON_CONSTRAINT_KEY: True})
    gr = await CreateGroupRequest(
        requester=await OktaUserFactory.create_async(),
        requested_group_name="Self-Owned",
        requested_group_type="okta_group",
        requested_group_tags=[tag.id],
        request_reason="a home for the team",
    ).execute()
    assert gr is not None
    await ApproveGroupRequest(group_request=gr, approver_user=await _admin(db)).execute()
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.APPROVED


async def test_a_grant_its_constraints_block_counts_as_failed(db: Db, mocker: MockerFixture) -> None:
    member = await OktaUserFactory.create_async()
    member_id = member.id
    gr = await CreateGroupRequest(
        requester=await OktaUserFactory.create_async(),
        requested_group_name="Blocked",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[member.id]),
    ).execute()
    assert gr is not None
    gr_id = gr.id

    # The grant's own self-add check refuses it, as a change since the pre-check could.
    class Refuse:
        def __init__(self, **kwargs: Any) -> None:
            pass

        async def execute_for_group(self) -> tuple[bool, str]:
            return False, "blocked"

    mocker.patch("api.operations.modify_group_users.CheckForSelfAdd", Refuse)
    await ApproveGroupRequest(group_request=gr_id, approver_user=await _admin(db)).execute()

    reloaded = await db.session.get(GroupRequest, gr_id)
    assert reloaded is not None
    await db.session.refresh(reloaded)
    assert reloaded.status == AccessRequestStatus.APPROVED
    assert reloaded.resolved_grants.member_user_ids == []
    assert f"member users {member_id}" in reloaded.resolution_reason


@pytest.mark.parametrize("send_null", [True, False])
async def test_indefinite_is_sent_as_null(db: Db, client: AsyncClient, send_null: bool) -> None:
    requester = await OktaUserFactory.create_async()
    requester_id = requester.id
    requested = datetime.now(UTC) + 5 * DAY
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name=f"Indefinite-{send_null}",
        requested_group_type="okta_group",
        requested_ownership_ending_at=requested,
    ).execute()
    assert gr is not None

    body: dict[str, Any] = {"approved": True}
    if send_null:
        body["resolved_ownership_ending_at"] = None
    rep = await client.put(f"{GR_URL}/{gr.id}", json=body)
    assert rep.status_code == 200, rep.text
    owners = (await _grants(db, rep.json()["approved_group_id"]))["owner_users"]
    if send_null:
        assert owners[requester_id] is None
    else:
        # Leaving the end date out keeps the requested one.
        assert _close(owners[requester_id], requested)


def test_migration_keeps_existing_requesters_as_owners(tmp_path: Any) -> None:
    db_file = tmp_path / "migration.db"
    env = {**os.environ, "DATABASE_URI": f"sqlite:///{db_file}"}

    def alembic(revision: str) -> None:
        subprocess.run(  # noqa: S603 -- fixed arguments
            [sys.executable, "-m", "alembic", "upgrade", revision], env=env, check=True, capture_output=True
        )

    alembic("c76de18489a8")
    with sqlite3.connect(db_file) as conn:
        columns = conn.execute("PRAGMA table_info(group_request)").fetchall()
        for request_id, status in (("pending", "PENDING"), ("approved", "APPROVED")):
            values = {"id": request_id, "status": status, "requester_user_id": f"user-{request_id}"}
            for _, name, kind, notnull, default, _ in columns:
                if notnull and default is None and name not in values:
                    values[name] = (
                        "2026-01-01 00:00:00" if "DATETIME" in kind.upper() else "[]" if "JSON" in kind.upper() else ""
                    )
            conn.execute(
                f"INSERT INTO group_request ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",  # noqa: S608
                list(values.values()),
            )
    alembic("67b4bef3d40f")

    with sqlite3.connect(db_file) as conn:
        rows = {
            row[0]: (json.loads(row[1]), json.loads(row[2]))
            for row in conn.execute("SELECT id, requested_grants, resolved_grants FROM group_request")
        }
    empty = {"owner_user_ids": [], "owner_role_ids": [], "member_user_ids": [], "member_role_ids": []}
    assert rows["pending"] == ({**empty, "owner_user_ids": ["user-pending"]}, empty)
    assert rows["approved"] == (
        {**empty, "owner_user_ids": ["user-approved"]},
        {**empty, "owner_user_ids": ["user-approved"]},
    )


async def test_plugin_approval_that_finds_something_gone_leaves_the_request_pending(
    db: Db, mocker: MockerFixture
) -> None:
    from api.exceptions import ResourceGoneError

    mocker.patch(
        "api.operations.create_group_request.evaluate_conditional_access",
        return_value=[ConditionalAccessResponse(approved=True, reason="rule")],
    )
    mocker.patch.object(ApproveGroupRequest, "execute", side_effect=ResourceGoneError("gone"))
    gr = await CreateGroupRequest(
        requester=await OktaUserFactory.create_async(),
        requested_group_name="Vanished",
        requested_group_type="okta_group",
    ).execute()
    assert gr is not None
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.PENDING


async def test_request_saved_without_owners_makes_its_requester_the_owner(db: Db) -> None:
    requester = await OktaUserFactory.create_async()
    requester_id = requester.id
    gr = await CreateGroupRequest(
        requester=requester, requested_group_name="Legacy-Row", requested_group_type="okta_group"
    ).execute()
    assert gr is not None
    # As an older release, which knows no grants, would have saved it.
    gr.requested_grants = NamedGrants()
    await db.session.commit()

    await ApproveGroupRequest(group_request=gr, approver_user=await _admin(db)).execute()
    await db.session.refresh(gr)
    assert gr.status == AccessRequestStatus.APPROVED
    assert gr.approved_group_id is not None
    assert set((await _grants(db, gr.approved_group_id))["owner_users"]) == {requester_id}


async def test_approver_supplies_the_justification_added_grants_need(
    db: Db, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    tag = await TagFactory.create_async(constraints={Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY: True})
    member = await OktaUserFactory.create_async()
    requester = await OktaUserFactory.create_async()
    tag_id, member_id, requester_id = tag.id, member.id, requester.id
    gr = await CreateGroupRequest(
        requester=requester,
        requested_group_name="Approver-Justified",
        requested_group_type="okta_group",
        requested_group_tags=[tag_id],
        request_reason="a home for the team",
    ).execute()
    assert gr is not None
    gr_id = gr.id
    body: dict[str, Any] = {
        "approved": True,
        "resolved_grants": {"owner_user_ids": [requester_id], "member_user_ids": [member_id]},
    }

    # The approver adds a member the tag requires a reason for; the request has none to give.
    rep = await client.put(f"{GR_URL}/{gr_id}", json=body)
    assert rep.status_code == 400
    assert "access justification" in rep.json()["detail"]

    with caplog.at_level(logging.INFO, logger="access.audit"):
        rep = await client.put(f"{GR_URL}/{gr_id}", json={**body, "access_reason": "Joins the on-call rotation"})
    assert rep.status_code == 200, rep.text
    assert rep.json()["access_reason"] == ""
    assert rep.json()["resolved_access_reason"] == "Joins the on-call rotation"
    entry = next(
        json.loads(r.getMessage())
        for r in caplog.records
        if r.name == "access.audit" and json.loads(r.getMessage())["event_type"] == "GROUP_REQUEST_APPROVE"
    )
    assert entry["group_request"]["resolved_access_reason"] == "Joins the on-call rotation"
    membership = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(OktaUserGroupMember.group_id == rep.json()["approved_group_id"])
            .where(OktaUserGroupMember.user_id == member_id)
        )
    ).one()
    assert membership.created_reason == "Joins the on-call rotation"


async def test_many_failed_grants_still_fit_the_resolution_reason(db: Db, mocker: MockerFixture) -> None:
    members = [await OktaUserFactory.create_async() for _ in range(3)]
    gr = await CreateGroupRequest(
        requester=await OktaUserFactory.create_async(),
        requested_group_name="Overflow",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(member_user_ids=[m.id for m in members]),
    ).execute()
    assert gr is not None
    gr_id = gr.id

    from api.operations import modify_group_users

    real_execute = modify_group_users.ModifyGroupUsers.execute

    async def fail_members(self: Any) -> Any:
        if self.member_ids_to_add:
            raise RuntimeError("Okta unavailable")
        return await real_execute(self)

    mocker.patch.object(modify_group_users.ModifyGroupUsers, "execute", fail_members)
    await ApproveGroupRequest(group_request=gr_id, approver_user=await _admin(db), approval_reason="x" * 1020).execute()

    reloaded = await db.session.get(GroupRequest, gr_id)
    assert reloaded is not None
    await db.session.refresh(reloaded)
    assert reloaded.status == AccessRequestStatus.APPROVED
    assert len(reloaded.resolution_reason) <= 1024
    assert reloaded.resolution_reason.endswith("(1 grants not made, see logs)")


async def test_a_resubmission_that_fails_leaves_the_pending_request(db: Db, client: AsyncClient) -> None:
    tag = await TagFactory.create_async(constraints={Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY: True})
    member = await OktaUserFactory.create_async()
    tag_id, member_id = tag.id, member.id
    body = {
        "requested_group_name": "Resubmitted",
        "requested_group_type": "okta_group",
        "requested_group_tags": [tag_id],
        "request_reason": "a home for the team",
    }
    first = await client.post(GR_URL, json=body)
    assert first.status_code == 201, first.text

    # The retry adds a member but no justification, which the tag requires.
    rep = await client.post(GR_URL, json={**body, "requested_grants": {"member_user_ids": [member_id]}})
    assert rep.status_code == 400
    assert (await client.get(f"{GR_URL}/{first.json()['id']}")).json()["status"] == AccessRequestStatus.PENDING
