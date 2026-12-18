from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from api.config import settings
from api.extensions import Db
from api.models import App, AppGroup, OktaGroup, OktaUser, RoleGroup
from api.operations import ModifyGroupUsers, ModifyRoleGroups
from api.schemas import OktaUserSummary
from tests.factories import OktaUserFactory


async def test_get_user_at_me_includes_group_memberships(
    client: AsyncClient,
    db: Db,
    okta_group: OktaGroup,
    url_for: Any,
) -> None:
    """The /users/@me page reads active_group_memberships and
    active_group_ownerships to render the user's groups. The migrated
    OktaUserDetail originally dropped these lists."""
    db.session.add(okta_group)
    await db.session.commit()
    access_user = (
        await db.session.scalars(select(OktaUser).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))
    ).first()
    await ModifyGroupUsers(
        group=okta_group,
        members_to_add=[access_user.id],
        owners_to_add=[access_user.id],
        sync_to_okta=False,
    ).execute()

    rep = await client.get(url_for("api-users.user_by_id", user_id="@me"))
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert "active_group_memberships" in data
    assert "active_group_ownerships" in data
    member_group_ids = [m["active_group"]["id"] for m in data["active_group_memberships"] if m.get("active_group")]
    owner_group_ids = [m["active_group"]["id"] for m in data["active_group_ownerships"] if m.get("active_group")]
    assert okta_group.id in member_group_ids
    assert okta_group.id in owner_group_ids


async def test_get_user_profile_filtered_by_allowlist(
    client: AsyncClient,
    db: Db,
    user: OktaUser,
    url_for: Any,
) -> None:
    """`OktaUser.profile` should be filtered to the keys in
    `USER_DISPLAY_CUSTOM_ATTRIBUTES`. Anything else must be stripped."""
    user.profile = {"Title": "Engineer", "Manager": "boss@example.com", "Secret": "shh"}
    db.session.add(user)
    await db.session.commit()

    rep = await client.get(url_for("api-users.user_by_id", user_id=user.id))
    assert rep.status_code == 200, rep.text
    profile = rep.json()["profile"]
    # Defaults are "Title,Manager"
    assert "Title" in profile
    assert "Manager" in profile
    assert "Secret" not in profile


async def test_get_user(
    client: AsyncClient,
    db: Db,
    user: OktaUser,
    access_app: App,
    app_group: AppGroup,
    role_group: RoleGroup,
    okta_group: OktaGroup,
    url_for: Any,
) -> None:
    # test 404
    user_url = url_for("api-users.user_by_id", user_id="randomid")
    rep = await client.get(user_url)
    assert rep.status_code == 404

    db.session.add(access_app)
    db.session.add(okta_group)
    db.session.add(user)
    db.session.add(role_group)
    await db.session.commit()
    app_group.app_id = access_app.id
    db.session.add(app_group)
    await db.session.commit()

    await ModifyGroupUsers(
        group=okta_group, members_to_add=[user.id], owners_to_add=[user.id], sync_to_okta=False
    ).execute()
    await ModifyGroupUsers(
        group=role_group, members_to_add=[user.id], owners_to_add=[user.id], sync_to_okta=False
    ).execute()
    await ModifyGroupUsers(
        group=app_group, members_to_add=[user.id], owners_to_add=[user.id], sync_to_okta=False
    ).execute()
    await ModifyRoleGroups(
        role_group=role_group,
        groups_to_add=[okta_group.id, app_group.id],
        owner_groups_to_add=[okta_group.id, app_group.id],
        sync_to_okta=False,
    ).execute()

    user_id = user.id
    user_name = user.display_name
    user_email = user.email

    db.session.expunge_all()

    # test get user
    user_url = url_for("api-users.user_by_id", user_id=user_id)
    rep = await client.get(user_url)
    assert rep.status_code == 200

    data = rep.json()
    assert data["display_name"] == user_name
    assert data["email"] == user_email


async def test_put_user(client: AsyncClient, db: Db, user: OktaUser, url_for: Any) -> None:
    db.session.add(user)
    await db.session.commit()

    # test 405
    user_url = url_for("api-users.user_by_id", user_id=user.id)
    rep = await client.put(user_url)
    assert rep.status_code == 405


async def test_delete_user(client: AsyncClient, db: Db, user: OktaUser, url_for: Any) -> None:
    db.session.add(user)
    await db.session.commit()

    # test 405
    user_url = url_for("api-users.user_by_id", user_id=user.id)
    rep = await client.delete(user_url)
    assert rep.status_code == 405


async def test_create_user(client: AsyncClient, db: Db, user: OktaUser, url_for: Any) -> None:
    # test 405 (POST not allowed on /api/users)
    users_url = url_for("api-users.users")
    rep = await client.post(users_url, json={"id": user.id, "email": user.email})
    assert rep.status_code == 405


async def test_get_all_user(client: AsyncClient, db: Db, url_for: Any) -> None:
    users_url = url_for("api-users.users")
    users = await OktaUserFactory.create_batch_async(10)

    rep = await client.get(users_url)
    assert rep.status_code == 200

    results = rep.json()
    for user in users:
        assert any(u["id"] == user.id for u in results["items"])

    rep = await client.get(users_url, params={"q": "a"})
    assert rep.status_code == 200

    results = rep.json()
    for user in users:
        assert any(u["id"] == user.id for u in results["items"])


async def test_get_all_user_omits_profile_by_default(client: AsyncClient, db: Db, user: OktaUser, url_for: Any) -> None:
    """Without `include_profile`, list rows carry exactly the
    `OktaUserSummary` fields, so clients that don't opt in get the same
    response as before the parameter existed."""
    user.profile = {"Title": "Engineer", "Manager": "boss@example.com", "Secret": "shh"}
    db.session.add(user)
    await db.session.commit()

    for params in ({}, {"include_profile": "false"}):
        rep = await client.get(url_for("api-users.users"), params=params)
        assert rep.status_code == 200, rep.text
        row = next(r for r in rep.json()["items"] if r["id"] == user.id)
        assert set(row) == set(OktaUserSummary.model_fields)


async def test_get_all_user_include_profile_matches_detail(
    client: AsyncClient, db: Db, user: OktaUser, url_for: Any
) -> None:
    """`include_profile=true` adds `profile` with the same
    `USER_DISPLAY_CUSTOM_ATTRIBUTES` filter as the detail endpoint, so the
    list never exposes an attribute the detail endpoint hides."""
    user.profile = {"Title": "Engineer", "Manager": "boss@example.com", "Secret": "shh"}
    db.session.add(user)
    await db.session.commit()

    rep = await client.get(url_for("api-users.users"), params={"include_profile": "true"})
    assert rep.status_code == 200, rep.text
    row = next(r for r in rep.json()["items"] if r["id"] == user.id)
    # Defaults are "Title,Manager"
    assert row["profile"] == {"Title": "Engineer", "Manager": "boss@example.com"}

    detail = await client.get(url_for("api-users.user_by_id", user_id=user.id))
    assert detail.status_code == 200, detail.text
    assert row["profile"] == detail.json()["profile"]


async def test_get_all_user_include_profile_adds_no_queries(client: AsyncClient, db: Db, url_for: Any) -> None:
    """`profile` is a column on the rows the list query already selects. A
    per-row load would add one query per user, which the response assertions
    above cannot see."""
    await OktaUserFactory.create_batch_async(10)

    async def _count_queries(params: dict[str, str]) -> int:
        queries: list[str] = []

        def _record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
            queries.append(statement)

        event.listen(db.engine.sync_engine, "before_cursor_execute", _record)
        try:
            rep = await client.get(url_for("api-users.users"), params=params)
        finally:
            event.remove(db.engine.sync_engine, "before_cursor_execute", _record)
        assert rep.status_code == 200, rep.text
        return len(queries)

    assert await _count_queries({"include_profile": "true"}) == await _count_queries({})


async def test_user_email_uniqueness(client: AsyncClient, db: Db) -> None:
    known_email = "test@email.com"

    # Create a user with a unique email
    user1 = OktaUserFactory.build()

    user1.email = known_email

    db.session.add(user1)
    await db.session.commit()

    # Trying to insert a user with the same email should fail
    user2 = OktaUserFactory.build()
    user2.email = known_email
    db.session.add(user2)
    with pytest.raises(IntegrityError, match="constraint"):
        await db.session.commit()
    await db.session.rollback()

    # Verify another user with the same email can be inserted if its state is deleted
    user2.deleted_at = datetime.now(UTC)
    db.session.add(user2)
    await db.session.commit()  # This should not raise an exception


async def test_user_summary_includes_timestamps(client: AsyncClient, db: Db, user: OktaUser, url_for: Any) -> None:
    """`OktaUserSummary` exposes `created_at` and `updated_at` so the
    React user list can sort by creation time. Flask's Marshmallow
    UserList included these in `only=(...)`; the FastAPI summary
    schema must keep parity."""
    db.session.add(user)
    await db.session.commit()

    rep = await client.get(url_for("api-users.users"))
    assert rep.status_code == 200
    results = rep.json()["items"]
    assert results, "expected at least one user in the list"
    sample = next(r for r in results if r["id"] == user.id)
    assert "created_at" in sample
    assert "updated_at" in sample
    assert sample["created_at"] is not None


async def test_get_user_manager_includes_profile(client: AsyncClient, db: Db, user: OktaUser, url_for: Any) -> None:
    """Flask's nested manager schema retained `profile` (filtered to
    `USER_DISPLAY_CUSTOM_ATTRIBUTES`). The FastAPI `OktaUserDetail.manager`
    must expose the same dict so the React user-detail page can render the
    manager's title alongside their name."""
    manager = OktaUserFactory.build()
    manager.profile = {"Title": "Director", "Manager": "ceo@example.com"}
    db.session.add(manager)
    await db.session.commit()

    user.manager_id = manager.id
    db.session.add(user)
    await db.session.commit()

    rep = await client.get(url_for("api-users.user_by_id", user_id=user.id))
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert data["manager"] is not None
    assert "profile" in data["manager"]
    profile = data["manager"]["profile"]
    # Defaults are "Title,Manager"; both should round-trip from the manager
    # row's profile column.
    assert profile.get("Title") == "Director"
    assert profile.get("Manager") == "ceo@example.com"


async def test_get_user_excludes_aggregated_membership_lists(
    client: AsyncClient, db: Db, user: OktaUser, url_for: Any
) -> None:
    """Flask's `UserResource.get()` excluded `all_group_memberships_and_ownerships`
    and `active_group_memberships_and_ownerships`. The FastAPI `OktaUserDetail`
    must drop them too — they're large nested lists that would otherwise
    duplicate the data already in `active_group_memberships` /
    `active_group_ownerships`."""
    db.session.add(user)
    await db.session.commit()

    rep = await client.get(url_for("api-users.user_by_id", user_id=user.id))
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert "all_group_memberships_and_ownerships" not in data
    assert "active_group_memberships_and_ownerships" not in data
    # Sanity — the slimmer pair is still emitted.
    assert "active_group_memberships" in data
    assert "active_group_ownerships" in data
