import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Protocol, cast
from unittest.mock import Mock

import pytest
from faker import Faker
from fastapi import FastAPI
from httpx import AsyncClient
from okta.models.group import Group
from pytest_mock import MockerFixture
from sqlalchemy import event, func, or_, select

from api.auth import permissions as AuthorizationHelpers
from api.config import settings
from api.exceptions import InvalidRequestError
from api.extensions import Db, db
from api.models import (
    AccessRequest,
    AccessRequestStatus,
    App,
    AppGroup,
    AppTagMap,
    OktaGroup,
    OktaGroupTagMap,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    Tag,
)
from api.models.app_group import app_owners_group_description
from api.operations import (
    CreateAccessRequest,
    ModifyGroupApp,
    ModifyGroupsTimeLimit,
    ModifyGroupUsers,
    ModifyRoleGroups,
)
from api.routers.groups import _owner_group_plugin_config_changing
from api.schemas import EventType
from api.services import okta
from tests.factories import (
    AppFactory,
    AppGroupFactory,
    AppTagMapFactory,
    OktaGroupFactory,
    OktaGroupTagMapFactory,
    OktaUserFactory,
    OktaUserGroupMemberFactory,
    RoleGroupFactory,
    TagFactory,
)
from tests.helpers import db_count
from tests.request_factories import (
    AppGroupCreateBodyFactory,
    AppGroupUpdateBodyFactory,
    GroupMemberFactory,
    OktaGroupCreateBodyFactory,
    OktaGroupUpdateBodyFactory,
)


# Define a Protocol that includes the pystr method
class FakerWithPyStr(Protocol):
    def pystr(self) -> str: ...


async def test_get_group(
    client: AsyncClient,
    db: Db,
    access_app: App,
    app_group: AppGroup,
    role_group: RoleGroup,
    okta_group: OktaGroup,
    user: OktaUser,
    url_for: Any,
) -> None:
    # test 404
    group_url = url_for("api-groups.group_by_id", group_id="randomid")
    rep = await client.get(group_url)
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

    # test get group
    group_url = url_for("api-groups.group_by_id", group_id=okta_group.id)
    rep = await client.get(group_url)
    assert rep.status_code == 200

    data = rep.json()
    assert data["name"] == okta_group.name

    group_url = url_for("api-groups.group_by_id", group_id=role_group.id)
    rep = await client.get(group_url)
    assert rep.status_code == 200

    data = rep.json()
    assert data["name"] == role_group.name

    group_url = url_for("api-groups.group_by_id", group_id=app_group.id)
    rep = await client.get(group_url)
    assert rep.status_code == 200

    data = rep.json()
    assert data["name"] == app_group.name


async def test_get_group_role_grants_do_not_reload_own_group(
    client: AsyncClient,
    db: Db,
    access_app: App,
    app_group: AppGroup,
    url_for: Any,
) -> None:
    # Regression test: a group granted by several different roles was
    # re-fetching its own app_group/app row once per role's membership/
    # ownership mapping instead
    # of reusing the copy already loaded for the group itself.
    db.session.add(access_app)
    await db.session.commit()
    app_group.app_id = access_app.id
    db.session.add(app_group)
    await db.session.commit()

    for _ in range(5):
        granting_role = await RoleGroupFactory.create_async()
        await ModifyRoleGroups(
            role_group=granting_role,
            groups_to_add=[app_group.id],
            owner_groups_to_add=[],
            sync_to_okta=False,
        ).execute()

    queries: list[str] = []

    def _record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        queries.append(statement)

    # `db.engine` is an AsyncEngine; Core cursor events attach to the wrapped
    # sync engine, which async queries still flow through via the greenlet bridge.
    event.listen(db.engine.sync_engine, "before_cursor_execute", _record)
    try:
        group_url = url_for("api-groups.group_by_id", group_id=app_group.id)
        rep = await client.get(group_url)
    finally:
        event.remove(db.engine.sync_engine, "before_cursor_execute", _record)

    assert rep.status_code == 200
    # Exactly one such query is expected: loading the group's own polymorphic
    # (AppGroup + App) identity. Each additional occurrence is a re-fetch of
    # that same row triggered by one of the five role mappings above.
    own_group_reloads = [q for q in queries if "FROM okta_group JOIN app_group" in q]
    assert len(own_group_reloads) == 1, (
        f"expected exactly one app_group/app load, got {len(own_group_reloads)} -- "
        "a group granted by multiple roles is re-fetching its own row once per "
        "role mapping instead of reusing the already-loaded group"
    )


async def test_get_group_members(
    client: AsyncClient, db: Db, okta_group: OktaGroup, user: OktaUser, url_for: Any
) -> None:
    # test 404
    group_url = url_for("api-groups.group_members_by_id", group_id="randomid")
    rep = await client.get(group_url)
    assert rep.status_code == 404

    db.session.add(okta_group)
    db.session.add(user)
    await db.session.commit()

    # test get group members
    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.get(group_url)
    assert rep.status_code == 200

    data = rep.json()
    assert len(data["members"]) == 0
    assert len(data["owners"]) == 0

    await OktaUserGroupMemberFactory.create_async(user_id=user.id, group_id=okta_group.id)

    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.get(group_url)
    assert rep.status_code == 200

    data = rep.json()
    assert len(data["members"]) == 1
    assert data["members"][0] == user.id
    assert len(data["owners"]) == 0

    await OktaUserGroupMemberFactory.create_async(user_id=user.id, group_id=okta_group.id, is_owner=True)

    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.get(group_url)
    assert rep.status_code == 200

    data = rep.json()
    assert len(data["members"]) == 1
    assert data["members"][0] == user.id
    assert len(data["owners"]) == 1
    assert data["owners"][0] == user.id


async def test_put_group(
    client: AsyncClient, db: Db, mocker: MockerFixture, okta_group: OktaGroup, access_app: App, tag: Tag, url_for: Any
) -> None:
    # test 404 — PUT against a non-existent group_id with a valid body shape
    # returns 404. UpdateGroupBody is a discriminated union on `type`, so the
    # body must include the discriminator for the schema to parse; missing or
    # empty bodies fail validation with a 400 instead.
    group_url = url_for("api-groups.group_by_id", group_id="randomid")
    rep = await client.put(group_url, json={"type": "okta_group"})
    assert rep.status_code == 404

    db.session.add(okta_group)
    db.session.add(access_app)
    db.session.add(tag)
    await db.session.commit()

    # Store IDs before requests — expunge_all() in ModifyGroupType can
    # detach fixture objects, causing DetachedInstanceError on access.
    tag_id = tag.id
    app_id = access_app.id
    app_name = access_app.name

    app_tag_map = AppTagMap(app_id=app_id, tag_id=tag_id)
    db.session.add(app_tag_map)

    # test update group
    update_group_spy = mocker.patch.object(okta, "update_group")

    await _update_group_type(
        client, okta_group, update_group_spy, "okta_group", {"tags_to_add": [tag_id]}, 1, url_for=url_for
    )
    await _update_group_type(
        client,
        okta_group,
        update_group_spy,
        "app_group",
        {
            "name": f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Updated",
            "app_id": app_id,
            "tags_to_remove": [tag_id],
        },
        1,
        url_for=url_for,
    )
    await _update_group_type(
        client,
        okta_group,
        update_group_spy,
        "role_group",
        {
            "name": f"{RoleGroup.ROLE_GROUP_NAME_PREFIX}Updated",
            "tags_to_add": [tag_id],
            "tags_to_remove": [tag_id],
        },
        url_for=url_for,
    )
    await _update_group_type(client, okta_group, update_group_spy, "okta_group", url_for=url_for)
    await _update_group_type(
        client,
        okta_group,
        update_group_spy,
        "role_group",
        {
            "name": f"{RoleGroup.ROLE_GROUP_NAME_PREFIX}Updated",
            "tags_to_add": [tag_id],
            "tags_to_remove": [],
        },
        1,
        url_for=url_for,
    )
    await _update_group_type(
        client,
        okta_group,
        update_group_spy,
        "app_group",
        {
            "name": f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Updated",
            "app_id": app_id,
            "tags_to_add": [tag_id],
        },
        2,
        url_for=url_for,
    )
    await _update_group_type(
        client,
        okta_group,
        update_group_spy,
        "okta_group",
        {
            "tags_to_add": [],
            "tags_to_remove": [tag_id],
        },
        url_for=url_for,
    )

    # Updating the name of the built-in app owners group should fail
    builtin_access_owners_group_name = (
        f"{AppGroup.APP_GROUP_NAME_PREFIX}{App.ACCESS_APP_RESERVED_NAME}"
        + f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}"
    )
    builtin_access_owners_group = (
        await db.session.scalars(
            select(AppGroup).where(AppGroup.name == builtin_access_owners_group_name, AppGroup.is_owner)
        )
    ).first()
    update_group_spy.reset_mock()

    data: dict[str, Any] = OktaGroupUpdateBodyFactory.json(name="Updated", description="new description")
    # Capture the id once before any requests — the failed PUT below rolls back
    # the shared session and expires the fixture-loaded object.
    group_id = builtin_access_owners_group.id
    group_url = url_for("api-groups.group_by_id", group_id=group_id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 400

    # Tags may be updated. The payload has to be type-correct and free of a rename: an
    # owner group's type, name and app binding are structural, and a request carrying any
    # of them is rejected outright rather than having them quietly ignored.
    update_group_spy.reset_mock()
    tags_only: dict[str, Any] = AppGroupUpdateBodyFactory.json(tags_to_add=[tag_id])
    rep = await client.put(group_url, json=tags_only)
    assert rep.status_code == 200
    assert update_group_spy.call_count == 0

    ret_data = rep.json()
    assert ret_data["type"] == "app_group"
    assert ret_data["name"] == builtin_access_owners_group_name
    assert ret_data["description"] != "new description"
    assert ret_data["id"] == group_id
    assert await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None))) == 1

    update_group_spy.reset_mock()
    tags_only = AppGroupUpdateBodyFactory.json(tags_to_remove=[tag_id])
    rep = await client.put(group_url, json=tags_only)
    assert rep.status_code == 200
    assert update_group_spy.call_count == 0

    ret_data = rep.json()
    assert ret_data["type"] == "app_group"
    assert ret_data["name"] == builtin_access_owners_group_name
    assert ret_data["description"] != "new description"
    assert ret_data["id"] == group_id
    assert await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None))) == 0


async def _update_group_type(
    client: AsyncClient,
    okta_group: OktaGroup,
    update_group_spy: Mock,
    group_type: str,
    extra_data: dict[str, Any] | None = None,
    expected_tags_count: int = 0,
    url_for: Any = None,
) -> None:
    update_group_spy.reset_mock()

    data = {
        "type": group_type,
        "name": "Updated",
        "description": f"new description {group_type}",
    }
    data.update(extra_data or {})

    group_id = okta_group.id
    assert url_for is not None, "_update_group_type requires the url_for fixture"
    group_url = url_for("api-groups.group_by_id", group_id=group_id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert update_group_spy.call_count == 1

    ret_data = rep.json()
    assert ret_data["type"] == group_type
    assert ret_data["name"] == data["name"]
    assert ret_data["description"] == f"new description {group_type}"
    assert ret_data["id"] == group_id
    assert await db_count(db.session, select(AppTagMap).where(AppTagMap.ended_at.is_(None))) == 1
    assert (
        await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None)))
        == expected_tags_count
    )


async def test_put_app_group_rebind_authorization(
    app: FastAPI,
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    app_group: AppGroup,
    url_for: Any,
) -> None:
    source_app = AppFactory.build()
    target_app = AppFactory.build()
    source_app_owner_group = AppGroupFactory.build(
        app_id=source_app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{source_app.name}"
        f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
    )
    target_app_owner_group = AppGroupFactory.build(
        app_id=target_app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{target_app.name}"
        f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
    )
    app_group.app_id = source_app.id
    db.session.add_all([source_app, target_app, source_app_owner_group, target_app_owner_group, app_group])
    await db.session.commit()

    # Store IDs before requests — expunge_all() in ModifyGroupType can
    # detach fixture objects, causing DetachedInstanceError on access.
    app_group_id = app_group.id
    source_app_id = source_app.id
    target_app_id = target_app.id
    target_app_name = target_app.name
    target_app_owner_group_id = target_app_owner_group.id

    access_owner = (
        await db.session.scalars(select(OktaUser).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))
    ).first()
    # Captured because the rebind PUTs below commit/expire the shared session;
    # re-reading access_owner.id afterward would emit SQL synchronously.
    access_owner_id = access_owner.id
    await ModifyGroupUsers(group=app_group, owners_to_add=[access_owner_id], sync_to_okta=False).execute()

    mocker.patch.object(okta, "update_group")
    group_url = url_for("api-groups.group_by_id", group_id=app_group_id)
    rebind_data: dict[str, Any] = {
        "type": "app_group",
        "name": f"{AppGroup.APP_GROUP_NAME_PREFIX}{target_app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Prod",
        "app_id": target_app_id,
    }

    # A group owner who does not own the target app cannot rebind the group
    mocker.patch.object(AuthorizationHelpers, "is_access_admin", return_value=False)
    rep = await client.put(group_url, json=rebind_data)
    assert rep.status_code == 403, rep.text
    assert (await db.session.get(AppGroup, app_group_id)).app_id == source_app_id

    # An Access admin can rebind the group to a different app
    mocker.patch.object(AuthorizationHelpers, "is_access_admin", return_value=True)
    rep = await client.put(group_url, json=rebind_data)
    assert rep.status_code == 200
    assert rep.json()["app_id"] == target_app_id

    # Reset group back to source app for the next case
    group_obj = await db.session.get(AppGroup, app_group_id)
    group_obj.app_id = source_app_id
    await db.session.commit()

    # An owner of the target app can also rebind the group
    mocker.patch.object(AuthorizationHelpers, "is_access_admin", return_value=False)
    target_app_owner_group_obj = await db.session.get(AppGroup, target_app_owner_group_id)
    await ModifyGroupUsers(
        group=target_app_owner_group_obj, owners_to_add=[access_owner_id], sync_to_okta=False
    ).execute()
    rep = await client.put(group_url, json=rebind_data)
    assert rep.status_code == 200
    assert rep.json()["app_id"] == target_app_id


async def test_put_app_group_rebind_dropping_tags_requires_admin(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    app_group: AppGroup,
    url_for: Any,
) -> None:
    """Only an Access admin can move an app group to an app that lacks a tag it inherits."""
    source_app = AppFactory.build()
    target_app = AppFactory.build()
    tag = TagFactory.build()
    app_group.app_id = source_app.id
    app_group.name = f"{AppGroup.APP_GROUP_NAME_PREFIX}{source_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Thing"
    db.session.add_all([source_app, target_app, tag, app_group])
    await db.session.commit()
    source_app_tag_map = AppTagMapFactory.build(app_id=source_app.id, tag_id=tag.id)
    db.session.add(source_app_tag_map)
    await db.session.commit()
    db.session.add(
        OktaGroupTagMapFactory.build(group_id=app_group.id, tag_id=tag.id, app_tag_map_id=source_app_tag_map.id)
    )
    await db.session.commit()

    # Captured because the PUTs below commit and expire the shared session.
    app_group_id = app_group.id
    source_app_id = source_app.id
    target_app_id = target_app.id
    tag_id = tag.id
    group_url = url_for("api-groups.group_by_id", group_id=app_group_id)
    rebind_data = {
        "type": "app_group",
        "name": f"{AppGroup.APP_GROUP_NAME_PREFIX}{target_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Thing",
        "app_id": target_app_id,
    }

    # An owner of both apps who is not an Access admin.
    mocker.patch.object(okta, "update_group")
    mocker.patch.object(AuthorizationHelpers, "is_access_admin", return_value=False)
    mocker.patch.object(AuthorizationHelpers, "is_app_owner_group_owner", return_value=True)

    rep = await client.put(group_url, json=rebind_data)
    assert rep.status_code == 403, rep.text
    db.session.expire_all()
    assert (await db.session.get(AppGroup, app_group_id)).app_id == source_app_id

    # Once the target app carries the same tag, the move drops nothing and is allowed.
    db.session.add(AppTagMapFactory.build(app_id=target_app_id, tag_id=tag_id))
    await db.session.commit()
    rep = await client.put(group_url, json=rebind_data)
    assert rep.status_code == 200, rep.text
    assert rep.json()["app_id"] == target_app_id


async def test_put_app_group_rebind_replaces_app_tags(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    app_group: AppGroup,
    user: OktaUser,
    url_for: Any,
) -> None:
    """Rebinding an app group swaps its app-inherited tags and leaves group-level tags alone."""
    member_time_limit = 86400
    source_app = AppFactory.build()
    target_app = AppFactory.build()
    source_tag = TagFactory.build()
    target_tag = TagFactory.build(constraints={Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY: member_time_limit})
    group_tag = TagFactory.build()
    app_group.app_id = source_app.id
    app_group.name = f"{AppGroup.APP_GROUP_NAME_PREFIX}{source_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Thing"
    db.session.add_all([source_app, target_app, source_tag, target_tag, group_tag, app_group, user])
    await db.session.commit()

    source_app_tag_map = AppTagMapFactory.build(app_id=source_app.id, tag_id=source_tag.id)
    target_app_tag_map = AppTagMapFactory.build(app_id=target_app.id, tag_id=target_tag.id)
    db.session.add_all([source_app_tag_map, target_app_tag_map])
    await db.session.commit()
    db.session.add_all(
        [
            OktaGroupTagMapFactory.build(
                group_id=app_group.id, tag_id=source_tag.id, app_tag_map_id=source_app_tag_map.id
            ),
            OktaGroupTagMapFactory.build(group_id=app_group.id, tag_id=group_tag.id),
        ]
    )
    await db.session.commit()

    # Captured because the PUT below commits and expires the shared session.
    app_group_id = app_group.id
    user_id = user.id
    source_tag_id = source_tag.id
    target_tag_id = target_tag.id
    group_tag_id = group_tag.id
    target_app_id = target_app.id
    target_app_tag_map_id = target_app_tag_map.id
    target_app_name = target_app.name

    await ModifyGroupUsers(group=app_group_id, members_to_add=[user_id], sync_to_okta=False).execute()

    mocker.patch.object(okta, "update_group")
    group_url = url_for("api-groups.group_by_id", group_id=app_group_id)
    rep = await client.put(
        group_url,
        json={
            "type": "app_group",
            "name": f"{AppGroup.APP_GROUP_NAME_PREFIX}{target_app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Thing",
            "app_id": target_app_id,
        },
    )
    assert rep.status_code == 200, rep.text
    assert rep.json()["app_id"] == target_app_id

    active_tag_maps = (
        await db.session.scalars(
            select(OktaGroupTagMap)
            .where(OktaGroupTagMap.group_id == app_group_id)
            .where(or_(OktaGroupTagMap.ended_at.is_(None), OktaGroupTagMap.ended_at > func.now()))
        )
    ).all()
    tag_map_ids_by_tag = {m.tag_id: m.app_tag_map_id for m in active_tag_maps}
    assert tag_map_ids_by_tag == {target_tag_id: target_app_tag_map_id, group_tag_id: None}
    assert source_tag_id not in tag_map_ids_by_tag

    # The new app's member time limit caps the membership granted before the rebind.
    membership = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(OktaUserGroupMember.group_id == app_group_id)
            .where(OktaUserGroupMember.user_id == user_id)
            .where(OktaUserGroupMember.is_owner.is_(False))
            .where(or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))
        )
    ).one()
    assert membership.ended_at is not None
    assert membership.ended_at <= datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=member_time_limit)


def _audit_events(caplog: pytest.LogCaptureFixture, event_type: EventType) -> list[dict[str, Any]]:
    """The audit log entries of one event type captured so far."""
    entries = [json.loads(r.getMessage()) for r in caplog.records if r.name == "access.audit"]
    return [entry for entry in entries if entry["event_type"] == event_type.value]


async def test_put_group_rename_audit_log_names_the_actor(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
    okta_group: OktaGroup,
    url_for: Any,
) -> None:
    """Renaming a group logs who renamed it and its previous name."""
    db.session.add(okta_group)
    await db.session.commit()
    old_name = okta_group.name
    actor_id = (
        await db.session.scalars(select(OktaUser.id).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))
    ).one()

    mocker.patch.object(okta, "update_group")
    with caplog.at_level(logging.INFO, logger="access.audit"):
        rep = await client.put(
            url_for("api-groups.group_by_id", group_id=okta_group.id),
            json={"type": "okta_group", "name": "Renamed-Group"},
        )
    assert rep.status_code == 200, rep.text

    [entry] = _audit_events(caplog, EventType.group_modify_name)
    assert entry["current_user_id"] == actor_id
    assert entry["current_user_email"] == settings.CURRENT_OKTA_USER_EMAIL
    assert entry["group"]["name"] == "Renamed-Group"
    assert entry["old_group_name"] == old_name


async def test_put_app_group_rebind_is_audit_logged(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
    app_group: AppGroup,
    url_for: Any,
) -> None:
    """Moving an app group logs who moved it and both apps; an update that keeps the app logs no move."""
    source_app = AppFactory.build()
    target_app = AppFactory.build()
    app_group.app_id = source_app.id
    app_group.name = f"{AppGroup.prefix_for(source_app.name)}Thing"
    db.session.add_all([source_app, target_app, app_group])
    await db.session.commit()
    actor_id = (
        await db.session.scalars(select(OktaUser.id).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))
    ).one()

    # Captured because the PUTs below commit and expire the shared session.
    app_group_id = app_group.id
    source_app_ref = {"id": source_app.id, "name": source_app.name}
    target_app_ref = {"id": target_app.id, "name": target_app.name}

    mocker.patch.object(okta, "update_group")
    group_url = url_for("api-groups.group_by_id", group_id=app_group_id)
    new_name = f"{AppGroup.prefix_for(target_app.name)}Thing"
    rebind_data = {"type": "app_group", "name": new_name, "app_id": target_app.id}

    with caplog.at_level(logging.INFO, logger="access.audit"):
        rep = await client.put(group_url, json=rebind_data)
        assert rep.status_code == 200, rep.text

        [entry] = _audit_events(caplog, EventType.group_modify_app)
        assert entry["current_user_id"] == actor_id
        assert entry["current_user_email"] == settings.CURRENT_OKTA_USER_EMAIL
        assert entry["group"]["id"] == app_group_id
        assert entry["group"]["name"] == new_name
        assert entry["group"]["app"] == target_app_ref
        assert entry["old_app"] == source_app_ref

        caplog.clear()
        rep = await client.put(group_url, json={**rebind_data, "description": "Same app"})
        assert rep.status_code == 200, rep.text
        assert _audit_events(caplog, EventType.group_modify_app) == []


async def test_put_app_group_rebind_rejects_name_without_target_app_prefix(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
    app_group: AppGroup,
    url_for: Any,
) -> None:
    """A move that renames the group must use the target app's prefix; otherwise nothing changes."""
    source_app = AppFactory.build()
    target_app = AppFactory.build()
    app_group.app_id = source_app.id
    app_group.name = f"{AppGroup.prefix_for(source_app.name)}Thing"
    db.session.add_all([source_app, target_app, app_group])
    await db.session.commit()
    app_group_id, old_name, source_app_id = app_group.id, app_group.name, source_app.id
    target_prefix = AppGroup.prefix_for(target_app.name)

    update_group = mocker.patch.object(okta, "update_group")
    with caplog.at_level(logging.INFO, logger="access.audit"):
        rep = await client.put(
            url_for("api-groups.group_by_id", group_id=app_group_id),
            json={
                "type": "app_group",
                "name": f"{AppGroup.prefix_for(source_app.name)}Renamed",
                "app_id": target_app.id,
            },
        )
    assert rep.status_code == 400, rep.text
    assert target_prefix in rep.json()["detail"]
    update_group.assert_not_called()
    assert _audit_events(caplog, EventType.group_modify_app) == []

    db.session.expire_all()
    group = await db.session.get(AppGroup, app_group_id)
    assert (group.name, group.app_id) == (old_name, source_app_id)


async def test_modify_group_app_moves_group_and_tags_together(
    db: Db,
    mocker: MockerFixture,
    caplog: pytest.LogCaptureFixture,
    app_group: AppGroup,
) -> None:
    """If applying the new app's tags fails, the group stays in its old app and no move is logged."""
    source_app = AppFactory.build()
    target_app = AppFactory.build()
    tag = TagFactory.build(constraints={Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY: 86400})
    app_group.app_id = source_app.id
    db.session.add_all([source_app, target_app, tag, app_group])
    await db.session.commit()
    db.session.add(AppTagMapFactory.build(app_id=target_app.id, tag_id=tag.id))
    await db.session.commit()
    app_group_id, source_app_id, target_app_id = app_group.id, source_app.id, target_app.id

    mocker.patch.object(ModifyGroupsTimeLimit, "execute", side_effect=RuntimeError("boom"))
    with caplog.at_level(logging.INFO, logger="access.audit"), pytest.raises(RuntimeError, match="boom"):
        await ModifyGroupApp(group=app_group_id, app=target_app_id, current_user_id=None).execute()
    await db.session.rollback()

    assert (await db.session.get(AppGroup, app_group_id, populate_existing=True)).app_id == source_app_id
    assert _audit_events(caplog, EventType.group_modify_app) == []


async def test_modify_group_app_rejects_invalid_moves(db: Db, app_group: AppGroup) -> None:
    """An app's owners group can't move, and no group can move to a deleted app."""
    source_app = AppFactory.build()
    target_app = AppFactory.build()
    deleted_app = AppFactory.build(deleted_at=datetime.now(UTC))
    app_group.app_id = source_app.id
    owners_group = AppGroupFactory.build(
        app_id=source_app.id, is_owner=True, name=AppGroup.owners_group_name_for(source_app.name)
    )
    db.session.add_all([source_app, target_app, deleted_app, app_group, owners_group])
    await db.session.commit()

    with pytest.raises(InvalidRequestError):
        await ModifyGroupApp(group=owners_group, app=target_app, current_user_id=None).execute()
    with pytest.raises(InvalidRequestError):
        await ModifyGroupApp(group=app_group, app=deleted_app, current_user_id=None).execute()
    assert (owners_group.app_id, app_group.app_id) == (source_app.id, source_app.id)


async def test_put_group_members(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    okta_group: OktaGroup,
    role_group: RoleGroup,
    access_app: App,
    app_group: AppGroup,
    user: OktaUser,
    url_for: Any,
) -> None:
    # test 404
    group_url = url_for("api-groups.group_members_by_id", group_id="randomid")
    rep = await client.put(group_url)
    assert rep.status_code == 404

    db.session.add(access_app)
    db.session.add(okta_group)
    db.session.add(role_group)
    db.session.add(user)
    await db.session.commit()
    app_group.app_id = access_app.id
    db.session.add(app_group)
    await db.session.commit()

    await ModifyRoleGroups(
        role_group=role_group,
        groups_to_add=[
            app_group.id,
        ],
        owner_groups_to_add=[
            app_group.id,
        ],
        sync_to_okta=False,
    ).execute()

    membership_access_request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=False,
        request_reason="test reason",
    ).execute()
    ownership_access_request = await CreateAccessRequest(
        requester_user=user,
        requested_group=okta_group,
        request_ownership=True,
        request_reason="test reason",
    ).execute()
    assert membership_access_request is not None
    assert ownership_access_request is not None

    role_associated_membership_access_request = await CreateAccessRequest(
        requester_user=user,
        requested_group=app_group,
        request_ownership=False,
        request_reason="test reason",
    ).execute()
    role_associated_ownership_access_request = await CreateAccessRequest(
        requester_user=user,
        requested_group=app_group,
        request_ownership=True,
        request_reason="test reason",
    ).execute()
    assert role_associated_membership_access_request is not None
    assert role_associated_ownership_access_request is not None

    # test put group members
    add_user_to_group_spy = mocker.patch.object(okta, "add_user_to_group")
    remove_user_from_group_spy = mocker.patch.object(okta, "remove_user_from_group")
    add_owner_to_group_spy = mocker.patch.object(okta, "add_owner_to_group")
    remove_owner_from_group_spy = mocker.patch.object(okta, "remove_owner_from_group")

    data: dict[str, Any] = GroupMemberFactory.json()
    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 0
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 0
    assert remove_owner_from_group_spy.call_count == 0

    data = rep.json()
    assert len(data["members"]) == 0
    assert len(data["owners"]) == 0
    assert membership_access_request.status == AccessRequestStatus.PENDING
    assert membership_access_request.approved_membership_id is None
    assert ownership_access_request.status == AccessRequestStatus.PENDING
    assert ownership_access_request.approved_membership_id is None

    add_user_to_group_spy.reset_mock()
    remove_user_from_group_spy.reset_mock()
    add_owner_to_group_spy.reset_mock()
    remove_owner_from_group_spy.reset_mock()
    data = GroupMemberFactory.json(members_to_add=[user.id])
    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 1
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 0
    assert remove_owner_from_group_spy.call_count == 0

    data = rep.json()
    assert len(data["members"]) == 1
    assert data["members"][0] == user.id
    assert len(data["owners"]) == 0

    # Mypy cannot infer that the status has changed and is no longer PENDING
    # https://github.com/python/mypy/issues/9005
    assert membership_access_request.status == AccessRequestStatus.APPROVED  # type: ignore [comparison-overlap]
    assert membership_access_request.approved_membership_id is not None
    assert ownership_access_request.status == AccessRequestStatus.PENDING
    assert ownership_access_request.approved_membership_id is None

    add_user_to_group_spy.reset_mock()
    remove_user_from_group_spy.reset_mock()
    add_owner_to_group_spy.reset_mock()
    remove_owner_from_group_spy.reset_mock()
    data = GroupMemberFactory.json(owners_to_add=[user.id])
    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 0
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 1
    assert remove_owner_from_group_spy.call_count == 0

    data = rep.json()
    assert len(data["members"]) == 1
    assert data["members"][0] == user.id
    assert len(data["owners"]) == 1
    assert data["owners"][0] == user.id

    assert membership_access_request.status == AccessRequestStatus.APPROVED
    assert membership_access_request.approved_membership_id is not None
    assert ownership_access_request.status == AccessRequestStatus.APPROVED
    assert ownership_access_request.approved_membership_id is not None

    add_user_to_group_spy.reset_mock()
    remove_user_from_group_spy.reset_mock()
    add_owner_to_group_spy.reset_mock()
    remove_owner_from_group_spy.reset_mock()
    data = GroupMemberFactory.json(members_to_remove=[user.id])
    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 0
    assert remove_user_from_group_spy.call_count == 1
    assert add_owner_to_group_spy.call_count == 0
    assert remove_owner_from_group_spy.call_count == 0

    data = rep.json()
    assert len(data["members"]) == 0
    assert len(data["owners"]) == 1
    assert data["owners"][0] == user.id

    assert membership_access_request.status == AccessRequestStatus.APPROVED
    assert membership_access_request.approved_membership_id is not None
    assert ownership_access_request.status == AccessRequestStatus.APPROVED
    assert ownership_access_request.approved_membership_id is not None

    add_user_to_group_spy.reset_mock()
    remove_user_from_group_spy.reset_mock()
    add_owner_to_group_spy.reset_mock()
    remove_owner_from_group_spy.reset_mock()
    data = GroupMemberFactory.json(owners_to_remove=[user.id])
    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 0
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 0
    assert remove_owner_from_group_spy.call_count == 1

    data = rep.json()
    assert len(data["members"]) == 0
    assert len(data["owners"]) == 0

    assert membership_access_request.status == AccessRequestStatus.APPROVED
    assert membership_access_request.approved_membership_id is not None
    assert ownership_access_request.status == AccessRequestStatus.APPROVED
    assert ownership_access_request.approved_membership_id is not None

    add_user_to_group_spy.reset_mock()
    remove_user_from_group_spy.reset_mock()
    add_owner_to_group_spy.reset_mock()
    remove_owner_from_group_spy.reset_mock()
    data = GroupMemberFactory.json(owners_to_add=[user.id])
    group_url = url_for("api-groups.group_members_by_id", group_id=role_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 0
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 1
    assert remove_owner_from_group_spy.call_count == 0

    data = rep.json()
    assert len(data["members"]) == 0
    assert len(data["owners"]) == 1
    assert data["owners"][0] == user.id

    assert role_associated_membership_access_request.status == AccessRequestStatus.PENDING
    assert role_associated_membership_access_request.approved_membership_id is None
    assert role_associated_ownership_access_request.status == AccessRequestStatus.PENDING
    assert role_associated_ownership_access_request.approved_membership_id is None

    add_user_to_group_spy.reset_mock()
    remove_user_from_group_spy.reset_mock()
    add_owner_to_group_spy.reset_mock()
    remove_owner_from_group_spy.reset_mock()
    data = GroupMemberFactory.json(members_to_add=[user.id])
    group_url = url_for("api-groups.group_members_by_id", group_id=role_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 2
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 1
    assert remove_owner_from_group_spy.call_count == 0

    data = rep.json()
    assert len(data["members"]) == 1
    assert data["members"][0] == user.id
    assert len(data["owners"]) == 1
    assert data["owners"][0] == user.id

    assert role_associated_membership_access_request.status == AccessRequestStatus.APPROVED
    assert role_associated_membership_access_request.approved_membership_id is not None
    assert role_associated_ownership_access_request.status == AccessRequestStatus.APPROVED
    assert role_associated_ownership_access_request.approved_membership_id is not None


async def test_delete_group(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    okta_group: OktaGroup,
    tag: Tag,
    app_group: AppGroup,
    access_app: App,
    user: OktaUser,
    url_for: Any,
) -> None:
    # test 404
    group_url = url_for("api-groups.group_by_id", group_id="randomid")
    rep = await client.delete(group_url)
    assert rep.status_code == 404

    db.session.add(okta_group)
    db.session.add(tag)
    await db.session.commit()

    # Capture ids before requests — the expire_all() calls below expire all
    # persistent fixture-loaded objects on the shared session.
    tag_id = tag.id

    await OktaGroupTagMapFactory.create_async(group_id=okta_group.id, tag_id=tag_id)

    # test delete group
    delete_group_spy = mocker.patch.object(okta, "delete_group")

    group_id = okta_group.id
    group_url = url_for("api-groups.group_by_id", group_id=group_id)
    rep = await client.delete(group_url)
    assert rep.status_code == 200
    assert delete_group_spy.call_count == 1
    # The delete request's bulk update expired deleted_at on the identity-map
    # instance; expire fully so the get() below reloads it.
    db.session.expire_all()
    assert (await db.session.get(OktaGroup, group_id)).deleted_at is not None
    assert await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None))) == 0

    db.session.add(user)
    db.session.add(access_app)
    await db.session.commit()
    app_group.app_id = access_app.id
    app_group.is_owner = False
    db.session.add(app_group)
    await db.session.commit()

    app_tag_map = await AppTagMapFactory.create_async(app_id=access_app.id, tag_id=tag_id)
    await OktaGroupTagMapFactory.create_async(group_id=app_group.id, tag_id=tag_id, app_tag_map_id=app_tag_map.id)

    access_request = await CreateAccessRequest(
        requester_user=user,
        requested_group=app_group,
        request_ownership=False,
        request_reason="test reason",
    ).execute()
    assert access_request is not None
    access_request_id = access_request.id

    # test delete app group with access request
    delete_group_spy.reset_mock()

    group_id = app_group.id
    group_url = url_for("api-groups.group_by_id", group_id=group_id)
    rep = await client.delete(group_url)
    assert rep.status_code == 200
    assert delete_group_spy.call_count == 1
    db.session.expire_all()
    assert (await db.session.get(OktaGroup, group_id)).deleted_at is not None
    assert (await db.session.get(AccessRequest, access_request_id)).status == AccessRequestStatus.REJECTED
    assert await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None))) == 0
    assert await db_count(db.session, select(AppTagMap).where(AppTagMap.ended_at.is_(None))) == 1


async def test_deleting_a_deleted_group_is_not_found(
    client: AsyncClient, db: Db, mocker: MockerFixture, okta_group: OktaGroup, url_for: Any
) -> None:
    """A delete that waited on another delete of the same group doesn't delete it again."""
    okta_group.deleted_at = func.now()
    db.session.add(okta_group)
    await db.session.commit()
    group_id = okta_group.id
    delete_group_spy = mocker.patch.object(okta, "delete_group")
    hook = mocker.patch("api.operations.delete_group.invoke_app_group_lifecycle_hook")

    rep = await client.delete(url_for("api-groups.group_by_id", group_id=group_id))
    assert rep.status_code == 404
    assert delete_group_spy.call_count == 0
    assert hook.call_count == 0


async def test_delete_group_requires_owner(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    access_app: App,
    user: OktaUser,
    url_for: Any,
    mock_user: Any,
) -> None:
    db.session.add_all([user, access_app])
    await db.session.commit()
    app_group = AppGroupFactory.build(app_id=access_app.id, is_owner=False)
    db.session.add(app_group)
    await db.session.commit()
    app_group_id = app_group.id

    delete_group_spy = mocker.patch.object(okta, "delete_group")
    mock_user(user)

    rep = await client.delete(url_for("api-groups.group_by_id", group_id=app_group_id))
    assert rep.status_code == 403
    assert delete_group_spy.call_count == 0
    db.session.expire_all()
    assert (await db.session.get(OktaGroup, app_group_id)).deleted_at is None


async def test_create_group(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    faker: Faker,  # type: ignore[type-arg]
    tag: Tag,
    url_for: Any,
) -> None:
    # test bad data
    groups_url = url_for("api-groups.groups")
    data: dict[str, Any] = {}
    rep = await client.post(groups_url, json=data)
    assert rep.status_code == 400

    db.session.add(tag)
    await db.session.commit()

    # Cast faker to our Protocol type that has the pystr method
    create_group_spy = mocker.patch.object(
        okta, "create_group", return_value=Group.from_dict({"id": cast(FakerWithPyStr, faker).pystr()})
    )

    data = OktaGroupCreateBodyFactory.json(name="Created", description="", tags_to_add=[tag.id])
    rep = await client.post(groups_url, json=data)
    assert rep.status_code == 201
    assert create_group_spy.call_count == 1

    data = rep.json()
    assert await db.session.get(OktaGroup, data["id"]) is not None
    assert data["name"] == "Created"
    assert data["description"] == ""
    assert data["active_group_tags"][0]["active_tag"]["id"] == tag.id
    assert await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None))) == 1


async def test_create_app_group(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    faker: Faker,  # type: ignore[type-arg]
    tag: Tag,
    access_app: App,
    url_for: Any,
) -> None:
    # test bad data
    groups_url = url_for("api-groups.groups")
    data: dict[str, Any] = {}
    rep = await client.post(groups_url, json=data)
    assert rep.status_code == 400

    db.session.add(access_app)
    db.session.add(tag)
    await db.session.commit()
    await AppTagMapFactory.create_async(app_id=access_app.id, tag_id=tag.id)

    create_group_spy = mocker.patch.object(
        okta, "create_group", return_value=Group.from_dict({"id": cast(FakerWithPyStr, faker).pystr()})
    )

    assert await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None))) == 0

    app_group_name = f"{AppGroup.APP_GROUP_NAME_PREFIX}{access_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Created"
    data = AppGroupCreateBodyFactory.json(app_id=access_app.id, name=app_group_name, description="")
    rep = await client.post(groups_url, json=data)
    assert rep.status_code == 201
    assert create_group_spy.call_count == 1

    data = rep.json()
    assert await db.session.get(OktaGroup, data["id"]) is not None
    assert data["name"] == app_group_name
    assert data["description"] == ""
    assert data["active_group_tags"][0]["active_tag"]["id"] == tag.id
    assert await db_count(db.session, select(OktaGroupTagMap).where(OktaGroupTagMap.ended_at.is_(None))) == 1


async def test_create_app_group_cannot_set_is_owner_shadow_escalation(
    app: FastAPI,
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    faker: Faker,  # type: ignore[type-arg]
    url_for: Any,
) -> None:
    """A non-admin app owner must not be able to create a *second* owner-group
    by setting `is_owner=True` on POST /api/groups. Such a "shadow" owner-group
    silently turns anyone added as its owner into an app owner — without them
    ever appearing in the App-<app>-Owners member list.
    """
    # App "Foo" with its owner group, owned by non-admin Alice
    foo = AppFactory.build()
    owners_group = AppGroupFactory.build(
        app_id=foo.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{foo.name}"
        f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
    )
    alice = OktaUserFactory.build()
    db.session.add_all([foo, owners_group, alice])
    await db.session.commit()
    foo_id = foo.id
    foo_name = foo.name

    await ModifyGroupUsers(group=owners_group, owners_to_add=[alice.id], sync_to_okta=False).execute()

    mocker.patch.object(okta, "create_group", return_value=Group.from_dict({"id": cast(FakerWithPyStr, faker).pystr()}))

    # act as Alice — a plain app owner, NOT an Access admin.
    app.state.current_user_email = alice.email
    assert not await AuthorizationHelpers.is_access_admin(db.session, alice.id)

    shadow_name = f"{AppGroup.APP_GROUP_NAME_PREFIX}{foo_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}shadow"
    rep = await client.post(
        url_for("api-groups.groups"),
        json={"type": "app_group", "app_id": foo_id, "name": shadow_name, "is_owner": True, "description": ""},
    )
    assert rep.status_code == 201

    # privilege flag should be ignored, so the new group is an
    # ordinary (non-owner) app group and Foo still has exactly one owner group.
    created = await db.session.get(AppGroup, rep.json()["id"])
    assert not created.is_owner
    owner_groups = (
        await db.session.scalars(
            select(AppGroup).where(
                AppGroup.app_id == foo_id, AppGroup.is_owner.is_(True), AppGroup.deleted_at.is_(None)
            )
        )
    ).all()
    assert [g.id for g in owner_groups] == [owners_group.id]


async def test_get_all_group(client: AsyncClient, db: Db, access_app: App, url_for: Any) -> None:
    groups_url = url_for("api-groups.groups")

    db.session.add(access_app)
    await db.session.commit()

    groups = []
    groups.extend(OktaGroupFactory.batch(3))
    app_groups = AppGroupFactory.batch(3, app_id=access_app.id)
    groups.extend(app_groups)
    groups.extend(RoleGroupFactory.batch(3))
    db.session.add_all(groups)
    await db.session.commit()

    rep = await client.get(groups_url)
    assert rep.status_code == 200

    results = rep.json()
    for group in groups:
        assert any(u["id"] == group.id for u in results["items"])

    rep = await client.get(groups_url, params={"q": "App-"})
    assert rep.status_code == 200

    results = rep.json()
    assert len(results["items"]) == 4
    for group in app_groups:
        assert any(u["id"] == group.id for u in results["items"])


# Do not renew functionality test
# Since this field is only for expiring access, there are no checks for it anywhere in the API (only in the front end).
# Test is just to make sure the field is set correctly
async def test_do_not_renew(
    db: Db, client: AsyncClient, mocker: MockerFixture, user: OktaUser, okta_group: OktaGroup, url_for: Any
) -> None:
    user2 = await OktaUserFactory.create_async()

    db.session.add(okta_group)
    db.session.add(user)
    await db.session.commit()

    expiration_datetime = datetime.now() + timedelta(days=1)

    await ModifyGroupUsers(
        group=okta_group,
        users_added_ended_at=expiration_datetime,
        members_to_add=[user.id, user2.id],
        sync_to_okta=False,
    ).execute()

    # need the OktaUserGroupMember id to pass in later
    membership_user2 = (
        await db.session.scalars(select(OktaUserGroupMember).where(OktaUserGroupMember.user_id == user2.id))
    ).first()

    # Capture ids before any requests — the failed 403 PUT below rolls back the
    # shared session and expires these fixture-loaded objects.
    user_id = user.id
    user2_id = user2.id
    group_id = okta_group.id
    membership_user2_id = membership_user2.id

    # test non-owner/admin perms
    mocker.patch.object(AuthorizationHelpers, "can_manage_group", return_value=False)

    add_user_to_group_spy = mocker.patch.object(okta, "add_user_to_group")
    remove_user_from_group_spy = mocker.patch.object(okta, "remove_user_from_group")
    add_owner_to_group_spy = mocker.patch.object(okta, "add_owner_to_group")
    remove_owner_from_group_spy = mocker.patch.object(okta, "remove_owner_from_group")

    data: dict[str, Any] = {
        "members_to_add": [],
        "owners_to_add": [],
        "members_should_expire": [membership_user2_id],
        "owners_should_expire": [],
        "members_to_remove": [],
        "owners_to_remove": [],
    }

    # should fail
    group_url = url_for("api-groups.group_members_by_id", group_id=group_id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 403, rep.text
    assert add_user_to_group_spy.call_count == 0
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 0
    assert remove_owner_from_group_spy.call_count == 0

    # now with group owner/admin perms
    mocker.patch.object(AuthorizationHelpers, "can_manage_group", return_value=True)

    # set one user to renew and one do not renew
    add_user_to_group_spy.reset_mock()
    remove_user_from_group_spy.reset_mock()
    add_owner_to_group_spy.reset_mock()
    remove_owner_from_group_spy.reset_mock()

    data = {
        "members_to_add": [user_id],
        "owners_to_add": [],
        "members_should_expire": [membership_user2_id],
        "owners_should_expire": [],
        "members_to_remove": [],
        "owners_to_remove": [],
    }
    group_url = url_for("api-groups.group_members_by_id", group_id=group_id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    assert add_user_to_group_spy.call_count == 1
    assert remove_user_from_group_spy.call_count == 0
    assert add_owner_to_group_spy.call_count == 0
    assert remove_owner_from_group_spy.call_count == 0

    data = rep.json()
    assert len(data["members"]) == 2
    assert user_id in data["members"] and user2_id in data["members"]
    assert len(data["owners"]) == 0

    # get OktaUserGroupMembers, check expiration dates and should_expire
    membership_user1 = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.user_id == user_id)
        )
    ).all()

    assert len(membership_user1) == 1
    assert membership_user1[0].ended_at is None
    assert membership_user1[0].should_expire is False

    memberships_user2 = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(
                or_(
                    OktaUserGroupMember.ended_at.is_(None),
                    OktaUserGroupMember.ended_at > func.now(),
                )
            )
            .where(OktaUserGroupMember.user_id == user2_id)
        )
    ).all()

    assert len(memberships_user2) == 1
    assert memberships_user2[0].ended_at == expiration_datetime
    assert memberships_user2[0].should_expire is True


async def test_do_not_renew_scoped_to_route_group(
    db: Db, client: AsyncClient, mocker: MockerFixture, user: OktaUser, okta_group: OktaGroup, url_for: Any
) -> None:
    victim_group = OktaGroup(id="victim-group-id", name="Victim-Group", type="okta_group")
    victim_user = await OktaUserFactory.create_async()

    db.session.add(okta_group)
    db.session.add(victim_group)
    db.session.add(user)
    await db.session.commit()

    expiration_datetime = datetime.now() + timedelta(days=1)

    await ModifyGroupUsers(
        group=okta_group,
        users_added_ended_at=expiration_datetime,
        members_to_add=[user.id],
        sync_to_okta=False,
    ).execute()
    await ModifyGroupUsers(
        group=victim_group,
        users_added_ended_at=expiration_datetime,
        members_to_add=[victim_user.id],
        sync_to_okta=False,
    ).execute()

    victim_membership = (
        await db.session.scalars(select(OktaUserGroupMember).where(OktaUserGroupMember.user_id == victim_user.id))
    ).first()
    assert victim_membership is not None

    mocker.patch.object(AuthorizationHelpers, "can_manage_group", return_value=True)
    mocker.patch.object(okta, "add_user_to_group")
    mocker.patch.object(okta, "remove_user_from_group")
    mocker.patch.object(okta, "add_owner_to_group")
    mocker.patch.object(okta, "remove_owner_from_group")

    data: dict[str, Any] = {
        "members_to_add": [],
        "owners_to_add": [],
        "members_should_expire": [victim_membership.id],
        "owners_should_expire": [],
        "members_to_remove": [],
        "owners_to_remove": [],
    }
    group_url = url_for("api-groups.group_members_by_id", group_id=okta_group.id)
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200

    await db.session.refresh(victim_membership)
    assert victim_membership.should_expire is False


@pytest.mark.parametrize("app", [False, True], indirect=True)
async def test_create_groups_with_and_without_description(
    app: FastAPI,
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    faker: Faker,  # type: ignore[type-arg]
    access_app: App,
    url_for: Any,
) -> None:
    """Test that groups work with or without descriptions based on REQUIRE_DESCRIPTIONS setting"""
    require_descriptions = settings.REQUIRE_DESCRIPTIONS

    db.session.add(access_app)
    await db.session.commit()

    mocker.patch.object(
        okta,
        "create_group",
        side_effect=lambda name, desc: Group.from_dict({"id": cast(FakerWithPyStr, faker).pystr()}),
    )

    groups_url = url_for("api-groups.groups")

    # Test creating okta_group without description
    data: dict[str, Any] = {"type": "okta_group", "name": "TestGroupNoDesc"}
    rep = await client.post(groups_url, json=data)
    if require_descriptions:
        # Should fail when REQUIRE_DESCRIPTIONS=True
        assert rep.status_code == 400
        response_data = rep.json()
        assert "required" in str(response_data).lower()
    else:
        # Should succeed with backwards compatibility
        assert rep.status_code == 201
        result = rep.json()
        assert result["name"] == "TestGroupNoDesc"
        assert result["description"] == ""

    # Test creating group with empty description
    data = {"type": "okta_group", "name": "TestGroupEmptyDesc", "description": ""}
    rep = await client.post(groups_url, json=data)
    if require_descriptions:
        # Should fail - empty description fails length validation
        assert rep.status_code == 400
        response_data = rep.json()
        assert "description" in str(response_data).lower() or "characters" in str(response_data).lower()
    else:
        # Should succeed with empty description
        assert rep.status_code == 201
        result = rep.json()
        assert result["name"] == "TestGroupEmptyDesc"
        assert result["description"] == ""

    # Test creating groups with descriptions should always succeed
    data = {"type": "role_group", "name": "Role-TestGroupWithDesc", "description": "This has a description"}
    rep = await client.post(groups_url, json=data)
    assert rep.status_code == 201

    result = rep.json()
    assert result["name"] == "Role-TestGroupWithDesc"
    assert result["description"] == "This has a description"


@pytest.mark.parametrize("app", [False, True], indirect=True)
async def test_partial_group_update_preserves_description(
    app: FastAPI, client: AsyncClient, db: Db, mocker: MockerFixture, okta_group: OktaGroup, url_for: Any
) -> None:
    """Test that group updates handle descriptions correctly based on REQUIRE_DESCRIPTIONS setting"""
    require_descriptions = settings.REQUIRE_DESCRIPTIONS

    # Set up the group with a description
    okta_group.description = "Original description"
    db.session.add(okta_group)
    await db.session.commit()

    mocker.patch.object(okta, "update_group")

    group_url = url_for("api-groups.group_by_id", group_id=okta_group.id)

    # Test updating with empty description
    data = {"type": "okta_group", "name": "UpdatedWithEmpty", "description": ""}
    rep = await client.put(group_url, json=data)
    if require_descriptions:
        # Should fail - empty description fails length validation
        assert rep.status_code == 400
        response_data = rep.json()
        assert "description" in str(response_data).lower() or "characters" in str(response_data).lower()
    else:
        # Should succeed
        assert rep.status_code == 200
        result = rep.json()
        assert result["name"] == "UpdatedWithEmpty"
        assert result["description"] == ""

    # Reset the group description back to "Original description" for the partial update test
    if not require_descriptions:
        # Need to reset since empty description succeeded above
        data = {"type": "okta_group", "name": "UpdatedWithEmpty", "description": "Original description"}
        rep = await client.put(group_url, json=data)
        assert rep.status_code == 200

    # Test partial update without description should preserve existing description
    data = {"type": "okta_group", "name": "UpdatedName"}
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    result = rep.json()
    assert result["name"] == "UpdatedName"
    assert result["description"] == "Original description"

    # Test updating with valid description should succeed
    data = {"type": "okta_group", "name": "UpdatedName2", "description": "New description"}
    rep = await client.put(group_url, json=data)
    assert rep.status_code == 200
    result = rep.json()
    assert result["name"] == "UpdatedName2"
    assert result["description"] == "New description"


async def test_cannot_convert_app_prefixed_group_to_non_app_type(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    access_app: App,
    url_for: Any,
) -> None:
    mocker.patch.object(okta, "update_group")

    app_group = AppGroupFactory.build(
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{access_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Members",
        app_id=access_app.id,
        is_owner=False,
    )
    db.session.add(access_app)
    db.session.add(app_group)
    await db.session.commit()

    # Capture values before any requests — the failed 400 PUTs below roll back
    # the shared session and expire these fixture-loaded objects.
    group_name = app_group.name
    app_id = access_app.id

    group_url = url_for("api-groups.group_by_id", group_id=app_group.id)
    rep = await client.put(group_url, json={"type": "okta_group", "name": group_name, "description": "desc"})
    assert rep.status_code == 400

    rep = await client.put(group_url, json={"type": "role_group", "name": group_name, "description": "desc"})
    assert rep.status_code == 400

    # Changing to app_group (same type, different app) is still allowed
    rep = await client.put(
        group_url,
        json={
            "type": "app_group",
            "name": group_name,
            "description": "desc",
            "app_id": app_id,
        },
    )
    assert rep.status_code == 200


async def test_cannot_create_group_with_reserved_app_prefix(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    faker: Faker,  # type: ignore[type-arg]
    access_app: App,
    url_for: Any,
) -> None:
    mocker.patch.object(
        okta,
        "create_group",
        side_effect=lambda name, desc: Group.from_dict({"id": cast(FakerWithPyStr, faker).pystr()}),
    )

    db.session.add(access_app)
    await db.session.commit()

    # Capture values before any requests — the failed 400 POSTs below roll back
    # the shared session and expire the fixture-loaded app.
    app_name = access_app.name
    app_id = access_app.id

    groups_url = url_for("api-groups.groups")

    # okta_group with App- prefix is blocked
    rep = await client.post(groups_url, json={"type": "okta_group", "name": "App-SomeName", "description": ""})
    assert rep.status_code == 400

    # role_group with App- prefix is blocked
    rep = await client.post(groups_url, json={"type": "role_group", "name": "App-SomeName", "description": ""})
    assert rep.status_code == 400

    # app_group with App-*-Owners name is blocked
    owners_name = (
        f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}"
        f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}"
    )
    rep = await client.post(
        groups_url, json={"type": "app_group", "app_id": app_id, "name": owners_name, "description": ""}
    )
    assert rep.status_code == 400

    # app_group with App-*-NonOwners name is allowed
    non_owners_name = f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Members"
    rep = await client.post(
        groups_url, json={"type": "app_group", "app_id": app_id, "name": non_owners_name, "description": ""}
    )
    assert rep.status_code == 201


async def test_create_app_group_requires_app_name_prefix(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    faker: Faker,  # type: ignore[type-arg]
    access_app: App,
    url_for: Any,
) -> None:
    mocker.patch.object(
        okta,
        "create_group",
        side_effect=lambda name, desc: Group.from_dict({"id": cast(FakerWithPyStr, faker).pystr()}),
    )

    db.session.add(access_app)
    await db.session.commit()
    # Capture values before any requests — a failed 400 POST below rolls back
    # the shared session and expires the fixture-loaded app.
    app_name = access_app.name
    app_id = access_app.id

    groups_url = url_for("api-groups.groups")
    expected_prefix = f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"

    # app_group with no App- prefix at all is blocked
    rep = await client.post(
        groups_url, json={"type": "app_group", "app_id": app_id, "name": "Whatever", "description": ""}
    )
    assert rep.status_code == 400
    assert rep.json()["detail"] == (
        f'App Group name "Whatever" should be prefixed with App name. For example: "{expected_prefix}"'
    )

    # app_group prefixed with a different app's name is blocked
    wrong_app_name = f"{AppGroup.APP_GROUP_NAME_PREFIX}NotTheApp{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Group"
    rep = await client.post(
        groups_url, json={"type": "app_group", "app_id": app_id, "name": wrong_app_name, "description": ""}
    )
    assert rep.status_code == 400

    # app_group referencing a non-existent app is a 400, not a 500
    conforming_name = f"{expected_prefix}Group"
    rep = await client.post(
        groups_url, json={"type": "app_group", "app_id": "nonexistent-app", "name": conforming_name, "description": ""}
    )
    assert rep.status_code == 400
    assert rep.json()["detail"] == "App for AppGroup does not exist"

    # conforming name is allowed
    rep = await client.post(
        groups_url, json={"type": "app_group", "app_id": app_id, "name": conforming_name, "description": ""}
    )
    assert rep.status_code == 201
    assert rep.json()["name"] == conforming_name


async def test_cannot_rename_app_group_to_non_conforming_name(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    url_for: Any,
) -> None:
    mocker.patch.object(okta, "update_group")

    target_app = AppFactory.build()
    app_group = AppGroupFactory.build(
        app_id=target_app.id,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{target_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Conforming",
    )
    db.session.add_all([target_app, app_group])
    await db.session.commit()
    app_name = target_app.name
    app_id = target_app.id

    group_url = url_for("api-groups.group_by_id", group_id=app_group.id)
    expected_prefix = f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"

    # Renaming an app group to a name without the app prefix is blocked
    rep = await client.put(
        group_url, json={"type": "app_group", "app_id": app_id, "name": "Renamed", "description": ""}
    )
    assert rep.status_code == 400
    assert rep.json()["detail"] == (
        f'App Group name "Renamed" should be prefixed with App name. For example: "{expected_prefix}"'
    )

    # Renaming to a different app's prefix is blocked
    wrong_prefix_name = f"{AppGroup.APP_GROUP_NAME_PREFIX}OtherApp{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Renamed"
    rep = await client.put(
        group_url, json={"type": "app_group", "app_id": app_id, "name": wrong_prefix_name, "description": ""}
    )
    assert rep.status_code == 400

    # Renaming within the app's prefix is allowed
    rep = await client.put(
        group_url,
        json={"type": "app_group", "app_id": app_id, "name": f"{expected_prefix}Renamed", "description": ""},
    )
    assert rep.status_code == 200
    assert rep.json()["name"] == f"{expected_prefix}Renamed"


async def test_convert_to_app_group_requires_app_name_prefix(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    access_app: App,
    url_for: Any,
) -> None:
    mocker.patch.object(okta, "update_group")

    okta_group = OktaGroupFactory.build(name="PlainGroup")
    db.session.add_all([access_app, okta_group])
    await db.session.commit()
    app_name = access_app.name
    app_id = access_app.id
    group_name = okta_group.name
    okta_group_id = okta_group.id

    group_url = url_for("api-groups.group_by_id", group_id=okta_group_id)
    expected_prefix = f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"

    # Converting with a rename to a non-conforming name is blocked
    rep = await client.put(
        group_url, json={"type": "app_group", "app_id": app_id, "name": "NonConforming", "description": ""}
    )
    assert rep.status_code == 400
    assert rep.json()["detail"] == (
        f'App Group name "NonConforming" should be prefixed with App name. For example: "{expected_prefix}"'
    )

    # Converting without a rename is blocked when the current name doesn't conform
    rep = await client.put(group_url, json={"type": "app_group", "app_id": app_id})
    assert rep.status_code == 400
    assert rep.json()["detail"] == (
        f'App Group name "{group_name}" should be prefixed with App name. For example: "{expected_prefix}"'
    )

    # Converting against a non-existent app is a 400, not a rename + 500
    rep = await client.put(
        group_url,
        json={"type": "app_group", "app_id": "nonexistent-app", "name": f"{expected_prefix}Members", "description": ""},
    )
    assert rep.status_code == 400
    assert rep.json()["detail"] == "App for AppGroup does not exist"

    # Nothing above should have renamed or converted the group
    db.session.expire_all()
    unchanged = await db.session.get(OktaGroup, okta_group_id)
    assert unchanged.name == group_name
    assert unchanged.type == "okta_group"

    # Converting with a conforming name succeeds
    rep = await client.put(
        group_url,
        json={"type": "app_group", "app_id": app_id, "name": f"{expected_prefix}Members", "description": ""},
    )
    assert rep.status_code == 200
    assert rep.json()["type"] == "app_group"
    assert rep.json()["name"] == f"{expected_prefix}Members"


async def test_legacy_non_conforming_app_group_tolerates_unchanged_name(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    url_for: Any,
) -> None:
    """Pre-enforcement rows may carry non-conforming names; edits that resend
    the unchanged name (the frontend always sends `name`) must keep working."""
    mocker.patch.object(okta, "update_group")

    target_app = AppFactory.build()
    legacy_group = AppGroupFactory.build(app_id=target_app.id, name="App-SomethingElse-Group")
    db.session.add_all([target_app, legacy_group])
    await db.session.commit()
    legacy_name = legacy_group.name

    group_url = url_for("api-groups.group_by_id", group_id=legacy_group.id)

    # Description-only edit resending the same name succeeds
    rep = await client.put(
        group_url,
        json={"type": "app_group", "app_id": target_app.id, "name": legacy_name, "description": "updated"},
    )
    assert rep.status_code == 200
    assert rep.json()["name"] == legacy_name
    assert rep.json()["description"] == "updated"

    # But an actual rename must conform
    rep = await client.put(
        group_url,
        json={"type": "app_group", "app_id": target_app.id, "name": "App-SomethingElse-Renamed", "description": ""},
    )
    assert rep.status_code == 400


async def test_cannot_rename_non_app_group_to_app_prefix(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    access_app: App,
    url_for: Any,
) -> None:
    mocker.patch.object(okta, "update_group")

    okta_group = OktaGroupFactory.build(name="Payments-Owners")
    db.session.add(access_app)
    db.session.add(okta_group)
    await db.session.commit()

    # Capture values before any requests — the failed 400 PUT below rolls back
    # the shared session and expires the fixture-loaded app.
    app_name = access_app.name
    app_id = access_app.id

    group_url = url_for("api-groups.group_by_id", group_id=okta_group.id)

    # Renaming an okta_group to App- prefix without changing the type is blocked
    rep = await client.put(group_url, json={"type": "okta_group", "name": "App-Payments-Owners", "description": ""})
    assert rep.status_code == 400

    # Renaming to a non-App- prefix is still allowed
    rep = await client.put(
        group_url, json={"type": "okta_group", "name": "Legitimate-Payments-Owners", "description": ""}
    )
    assert rep.status_code == 200

    # Simultaneous conversion to app_group and rename to App- prefix is allowed
    members_name = f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Members"
    rep = await client.put(
        group_url,
        json={"type": "app_group", "app_id": app_id, "name": members_name, "description": ""},
    )
    assert rep.status_code == 200


async def test_cannot_create_group_with_reserved_role_prefix(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    faker: Faker,  # type: ignore[type-arg]
    url_for: Any,
) -> None:
    mocker.patch.object(
        okta,
        "create_group",
        side_effect=lambda name, desc: Group.from_dict({"id": cast(FakerWithPyStr, faker).pystr()}),
    )

    groups_url = url_for("api-groups.groups")

    # okta_group with Role- prefix is blocked
    rep = await client.post(groups_url, json={"type": "okta_group", "name": "Role-SomeName", "description": ""})
    assert rep.status_code == 400

    # app_group with Role- prefix is blocked
    rep = await client.post(groups_url, json={"type": "app_group", "name": "Role-SomeName", "description": ""})
    assert rep.status_code == 400

    # role_group with Role- prefix is allowed
    rep = await client.post(
        groups_url, json={"type": "role_group", "name": f"{RoleGroup.ROLE_GROUP_NAME_PREFIX}Admins", "description": ""}
    )
    assert rep.status_code == 201


async def test_cannot_rename_non_role_group_to_role_prefix(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    url_for: Any,
) -> None:
    mocker.patch.object(okta, "update_group")

    okta_group = OktaGroupFactory.build(name="Some-Group")
    db.session.add(okta_group)
    await db.session.commit()

    group_url = url_for("api-groups.group_by_id", group_id=okta_group.id)

    # Renaming an okta_group to Role- prefix without changing the type is blocked
    rep = await client.put(group_url, json={"type": "okta_group", "name": "Role-SomeName", "description": ""})
    assert rep.status_code == 400

    # Renaming to a non-Role- prefix is still allowed
    rep = await client.put(group_url, json={"type": "okta_group", "name": "Legitimate-SomeName", "description": ""})
    assert rep.status_code == 200

    # Simultaneous conversion to role_group and rename to Role- prefix is allowed
    rep = await client.put(
        group_url,
        json={"type": "role_group", "name": f"{RoleGroup.ROLE_GROUP_NAME_PREFIX}Admins", "description": ""},
    )
    assert rep.status_code == 200


async def test_cannot_convert_role_prefixed_group_to_non_role_type(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    url_for: Any,
) -> None:
    mocker.patch.object(okta, "update_group")

    role_group = RoleGroupFactory.build(name=f"{RoleGroup.ROLE_GROUP_NAME_PREFIX}Admins")
    db.session.add(role_group)
    await db.session.commit()

    # Capture values before any requests — the failed 400 PUTs below roll back
    # the shared session and expire the fixture-loaded group.
    group_name = role_group.name

    group_url = url_for("api-groups.group_by_id", group_id=role_group.id)

    rep = await client.put(group_url, json={"type": "okta_group", "name": group_name, "description": "desc"})
    assert rep.status_code == 400

    rep = await client.put(group_url, json={"type": "app_group", "name": group_name, "description": "desc"})
    assert rep.status_code == 400

    # Keeping it as role_group is still allowed
    rep = await client.put(group_url, json={"type": "role_group", "name": group_name, "description": "desc"})
    assert rep.status_code == 200


async def test_put_group_members_rejects_short_user_id(
    client: AsyncClient, db: Db, okta_group: OktaGroup, url_for: Any
) -> None:
    """Each Okta user id must be exactly 20 characters wide. Pydantic
    enforces the constraint at the request boundary so malformed ids
    cannot leak into the operation layer."""
    db.session.add(okta_group)
    await db.session.commit()
    group_url = url_for("api-groups.group_members_by_id_put", group_id=okta_group.id)
    rep = await client.put(
        group_url,
        json={
            "members_to_add": ["short"],
            "members_to_remove": [],
            "owners_to_add": [],
            "owners_to_remove": [],
        },
    )
    # The project's exception handler maps Pydantic validation errors to 400
    # (not the FastAPI default 422) — see `api/exception_handlers.py`.
    assert rep.status_code == 400


async def test_put_group_members_rejects_missing_required_lists(
    client: AsyncClient, db: Db, okta_group: OktaGroup, url_for: Any
) -> None:
    """`members_to_add`, `members_to_remove`, `owners_to_add`, and
    `owners_to_remove` are required fields on the request body. The Pydantic
    schema must reject a body that omits them entirely."""
    db.session.add(okta_group)
    await db.session.commit()
    group_url = url_for("api-groups.group_members_by_id_put", group_id=okta_group.id)
    rep = await client.put(group_url, json={})
    # The project's exception handler maps Pydantic validation errors to 400
    # (not the FastAPI default 422) — see `api/exception_handlers.py`.
    assert rep.status_code == 400


async def test_put_group_members_accepts_well_formed_ids(
    client: AsyncClient, db: Db, okta_group: OktaGroup, user: OktaUser, url_for: Any
) -> None:
    """Sanity check: a 20-char id is accepted (regression guard for fix 1)."""
    db.session.add(okta_group)
    db.session.add(user)
    await db.session.commit()
    group_url = url_for("api-groups.group_members_by_id_put", group_id=okta_group.id)
    rep = await client.put(
        group_url,
        json={
            "members_to_add": [],
            "members_to_remove": [],
            "owners_to_add": [],
            "owners_to_remove": [],
        },
    )
    assert rep.status_code == 200


async def test_app_group_app_ref_includes_lifecycle_plugin(
    client: AsyncClient,
    db: Db,
    access_app: App,
    app_group: AppGroup,
    url_for: Any,
) -> None:
    """Flask's `AppGroupSchema.app = Nested(AppSchema, only=("id", "name",
    "deleted_at", "app_group_lifecycle_plugin"))` emits the lifecycle plugin
    id on every nested app reference. The FastAPI `AppIdRef` must include
    `app_group_lifecycle_plugin` so the React app-detail / group-detail
    pages can dispatch on the plugin."""
    access_app.app_group_lifecycle_plugin = "noop"
    db.session.add(access_app)
    await db.session.commit()
    app_group.app_id = access_app.id
    db.session.add(app_group)
    await db.session.commit()

    # GET /api/groups/{app_group_id}
    group_url = url_for("api-groups.group_by_id", group_id=app_group.id)
    rep = await client.get(group_url)
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert data["type"] == "app_group"
    assert data["app"] is not None
    assert data["app"].get("app_group_lifecycle_plugin") == "noop"

    # GET /api/groups (list) — same field must appear on app-group rows.
    rep = await client.get(url_for("api-groups.groups"))
    assert rep.status_code == 200, rep.text
    rows = rep.json()["items"]
    matched = next((r for r in rows if r["id"] == app_group.id), None)
    assert matched is not None
    assert matched["app"] is not None
    assert matched["app"].get("app_group_lifecycle_plugin") == "noop"


async def test_role_list_excludes_role_association_mappings(
    client: AsyncClient,
    db: Db,
    role_group: RoleGroup,
    url_for: Any,
) -> None:
    """Flask `RoleList.get()` uses `only=(id, type, name, description,
    created_at, updated_at)`. The FastAPI `/api/roles` list response must
    not emit the bulky `active_role_associated_group_*_mappings` arrays
    (those belong on the role-detail endpoint, not the list)."""
    db.session.add(role_group)
    await db.session.commit()

    rep = await client.get(url_for("api-roles.roles"))
    assert rep.status_code == 200, rep.text
    rows = rep.json()["items"]
    matched = next((r for r in rows if r["id"] == role_group.id), None)
    assert matched is not None
    assert "active_role_associated_group_member_mappings" not in matched
    assert "active_role_associated_group_owner_mappings" not in matched
    assert "active_group_tags" not in matched


async def test_get_group_member_details_paginated(client: AsyncClient, db: Db, url_for: Any) -> None:
    """`GET /api/groups/{id}/member-details` returns full member rows paginated,
    so the group page can page members instead of inlining all of them. `owner`
    filters members vs owners."""
    group = await OktaGroupFactory.create_async()

    # Explicit, unique emails: the factory derives email from random Faker
    # names, so 60+ users can collide and trip the okta_user.email UNIQUE
    # constraint (flaky). Index-based emails make this deterministic.
    members = [OktaUserFactory.build(email=f"member-{i:03d}@example.com") for i in range(60)]
    owner = OktaUserFactory.build(email="owner@example.com")
    for u in members + [owner]:
        db.session.add(u)
    await db.session.commit()

    await ModifyGroupUsers(
        group=group,
        members_to_add=[u.id for u in members],
        owners_to_add=[owner.id],
        sync_to_okta=False,
    ).execute()

    group_id = group.id
    owner_id = owner.id
    db.session.expunge_all()

    url = url_for("api-groups.group_member_details_by_id", group_id=group_id)

    rep = await client.get(url)
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert {"items", "total", "page", "size", "pages"} <= set(data.keys())
    assert data["total"] == 61
    assert len(data["items"]) == 50  # default page size
    assert "user" in data["items"][0]

    rep = await client.get(url, params={"owner": "true"})
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert data["total"] == 1
    assert data["items"][0]["is_owner"] is True
    assert data["items"][0]["user"]["id"] == owner_id


async def test_get_group_omits_inline_members(client: AsyncClient, db: Db, url_for: Any) -> None:
    """`GET /api/groups/{id}` no longer inlines its members; the group page
    pages them via the member-details endpoint instead, so the detail response
    can't materialize an unbounded member list."""
    group = await OktaGroupFactory.create_async()
    member = await OktaUserFactory.create_async()
    await ModifyGroupUsers(group=group, members_to_add=[member.id], sync_to_okta=False).execute()

    group_id = group.id
    db.session.expunge_all()

    rep = await client.get(url_for("api-groups.group_by_id", group_id=group_id))
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert "active_user_memberships" not in data
    assert "active_user_ownerships" not in data

    rep2 = await client.get(url_for("api-groups.group_member_details_by_id", group_id=group_id))
    assert rep2.status_code == 200, rep2.text
    assert rep2.json()["total"] == 1


async def test_group_member_details_counts_users_not_rows(client: AsyncClient, db: Db, url_for: Any) -> None:
    """A user holding both a direct and a role-granted membership in a group is a
    single member: member-details pages by distinct user, so total counts the
    user once and both of their rows land on the same page."""
    group = OktaGroupFactory.build()
    role = RoleGroupFactory.build()
    user = OktaUserFactory.build()
    db.session.add_all([group, role, user])
    await db.session.commit()

    # Direct membership in the group.
    await ModifyGroupUsers(group=group, members_to_add=[user.id], sync_to_okta=False).execute()
    # Role-granted membership: user is in the role, role is a member of the group.
    await ModifyGroupUsers(group=role, members_to_add=[user.id], sync_to_okta=False).execute()
    await ModifyRoleGroups(role_group=role, groups_to_add=[group.id], sync_to_okta=False).execute()

    group_id = group.id
    user_id = user.id
    db.session.expunge_all()

    url = url_for("api-groups.group_member_details_by_id", group_id=group_id)
    rep = await client.get(url, params={"owner": "false"})
    assert rep.status_code == 200, rep.text
    data = rep.json()
    # One distinct member user, even though they hold two active membership rows.
    assert data["total"] == 1
    # Both rows are returned so the UI can render direct + via-role chips.
    rows = [r for r in data["items"] if r.get("active_user") and r["active_user"]["id"] == user_id]
    assert len(rows) == 2


async def test_get_group_member_details_paginates_in_email_order(client: AsyncClient, db: Db, url_for: Any) -> None:
    """member-details pages in email order, so the alphabetical list the UI
    renders is continuous across pages instead of restarting A-Z on every page.
    User ids are assigned in reverse-email order to prove pages are ordered by
    email, not by the opaque user id."""
    group = await OktaGroupFactory.create_async()

    members = [OktaUserFactory.build(id=f"id-{59 - i:03d}", email=f"member-{i:03d}@example.com") for i in range(60)]
    for u in members:
        db.session.add(u)
    await db.session.commit()

    await ModifyGroupUsers(group=group, members_to_add=[u.id for u in members], sync_to_okta=False).execute()

    group_id = group.id
    db.session.expunge_all()

    url = url_for("api-groups.group_member_details_by_id", group_id=group_id)

    page1 = (await client.get(url, params={"owner": "false", "page": 1, "size": 50})).json()
    page2 = (await client.get(url, params={"owner": "false", "page": 2, "size": 50})).json()

    emails = [r["active_user"]["email"] for r in page1["items"]] + [r["active_user"]["email"] for r in page2["items"]]
    assert emails == sorted(emails)
    assert emails[0] == "member-000@example.com"
    assert emails[-1] == "member-059@example.com"


async def test_get_group_member_details_search_by_q(client: AsyncClient, db: Db, url_for: Any) -> None:
    """`q` filters members server-side by name or email so a large paginated
    group can be searched without loading every row client-side. Matching is a
    case-insensitive substring against first/last name, display name, and email."""
    group = await OktaGroupFactory.create_async()

    alice = OktaUserFactory.build(first_name="Alice", last_name="Anderson", email="alice.anderson@example.com")
    bob = OktaUserFactory.build(first_name="Bob", last_name="Baker", email="bob.baker@example.com")
    carol = OktaUserFactory.build(first_name="Carol", last_name="Carter", email="carol.carter@example.com")
    for u in (alice, bob, carol):
        db.session.add(u)
    await db.session.commit()

    await ModifyGroupUsers(
        group=group,
        members_to_add=[alice.id, bob.id, carol.id],
        sync_to_okta=False,
    ).execute()

    group_id = group.id
    alice_id, bob_id, carol_id = alice.id, bob.id, carol.id
    db.session.expunge_all()

    url = url_for("api-groups.group_member_details_by_id", group_id=group_id)

    def user_ids(payload: Any) -> set[str]:
        return {r["active_user"]["id"] for r in payload["items"]}

    # Last name (also a substring of the email).
    rep = await client.get(url, params={"owner": "false", "q": "anderson"})
    assert rep.status_code == 200, rep.text
    data = rep.json()
    assert data["total"] == 1
    assert user_ids(data) == {alice_id}

    # First name, case-insensitive.
    data = (await client.get(url, params={"owner": "false", "q": "BOB"})).json()
    assert data["total"] == 1
    assert user_ids(data) == {bob_id}

    # Email fragment.
    data = (await client.get(url, params={"owner": "false", "q": "carol.carter@"})).json()
    assert data["total"] == 1
    assert user_ids(data) == {carol_id}

    # Shared email domain matches everyone.
    data = (await client.get(url, params={"owner": "false", "q": "@example.com"})).json()
    assert data["total"] == 3
    assert user_ids(data) == {alice_id, bob_id, carol_id}

    # No match.
    data = (await client.get(url, params={"owner": "false", "q": "nobody"})).json()
    assert data["total"] == 0
    assert data["items"] == []


async def test_get_group_member_details_search_paginates(client: AsyncClient, db: Db, url_for: Any) -> None:
    """`q` composes with pagination: `total`/`pages` reflect the filtered set
    (not the whole group), and paging through filtered results yields disjoint,
    complete pages. This is what lets the group page search a large member list
    and still page through the matches."""
    group = await OktaGroupFactory.create_async()

    # 15 users match the query, 10 don't. Distinct lowercase emails keep both the
    # match set and the email ordering deterministic across pages.
    matching = [OktaUserFactory.build(email=f"match-{i:02d}@example.com") for i in range(15)]
    other = [OktaUserFactory.build(email=f"zzz-{i:02d}@example.com") for i in range(10)]
    for u in matching + other:
        db.session.add(u)
    await db.session.commit()

    await ModifyGroupUsers(
        group=group,
        members_to_add=[u.id for u in matching + other],
        sync_to_okta=False,
    ).execute()

    group_id = group.id
    db.session.expunge_all()

    url = url_for("api-groups.group_member_details_by_id", group_id=group_id)

    page1 = (await client.get(url, params={"owner": "false", "q": "match-", "size": 10, "page": 1})).json()
    page2 = (await client.get(url, params={"owner": "false", "q": "match-", "size": 10, "page": 2})).json()

    # total/pages count only the 15 matching users, not all 25 members.
    assert page1["total"] == 15
    assert page1["pages"] == 2
    assert page2["total"] == 15

    emails1 = [r["active_user"]["email"] for r in page1["items"]]
    emails2 = [r["active_user"]["email"] for r in page2["items"]]
    # Pages are disjoint and together cover exactly the matching set.
    assert set(emails1).isdisjoint(emails2)
    assert all(e.startswith("match-") for e in emails1 + emails2)
    assert sorted(emails1 + emails2) == [f"match-{i:02d}@example.com" for i in range(15)]


async def test_put_group_app_owner_group_description_is_editable(
    client: AsyncClient, db: Db, mocker: MockerFixture, url_for: Any
) -> None:
    """An owner group's description is ordinary free text, editable like any other group's."""
    owner_app = AppFactory.build()
    owner_group = AppGroupFactory.build(
        app_id=owner_app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{owner_app.name}"
        f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
        description=app_owners_group_description(owner_app.name),
    )
    db.session.add_all([owner_app, owner_group])
    await db.session.commit()
    owner_group_id = owner_group.id

    mocker.patch.object(okta, "update_group")
    edited = "Owners of the billing stack; also approvers for its quarterly access review."
    rep = await client.put(
        url_for("api-groups.group_by_id", group_id=owner_group_id),
        json=AppGroupUpdateBodyFactory.json(description=edited),
    )
    assert rep.status_code == 200
    assert rep.json()["description"] == edited

    db.session.expire_all()
    refreshed = await db.session.get(AppGroup, owner_group_id)
    assert refreshed is not None
    assert refreshed.description == edited


async def test_put_group_app_owner_group_structural_fields_stay_locked(
    client: AsyncClient, db: Db, mocker: MockerFixture, url_for: Any
) -> None:
    """Name, type, app binding and plugin config are structural for an owner group.

    Membership in one confers app-owner permissions, so none of these may be changed
    through the group endpoint even though the description now can be.
    """
    owner_app = AppFactory.build()
    other_app = AppFactory.build()
    owner_group = AppGroupFactory.build(
        app_id=owner_app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{owner_app.name}"
        f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
        description=app_owners_group_description(owner_app.name),
    )
    db.session.add_all([owner_app, other_app, owner_group])
    await db.session.commit()
    owner_group_id = owner_group.id
    original_name = owner_group.name
    original_app_id = owner_group.app_id
    other_app_id = other_app.id

    mocker.patch.object(okta, "update_group")
    group_url = url_for("api-groups.group_by_id", group_id=owner_group_id)

    rename = await client.put(group_url, json=AppGroupUpdateBodyFactory.json(name="App-Whatever-Renamed"))
    assert rename.status_code == 400

    retype = await client.put(group_url, json=OktaGroupUpdateBodyFactory.json(name=original_name))
    assert retype.status_code == 400

    rebind = await client.put(group_url, json=AppGroupUpdateBodyFactory.json(app_id=other_app_id))
    assert rebind.status_code == 400

    plugin = await client.put(group_url, json=AppGroupUpdateBodyFactory.json(plugin_data={"some_plugin": {"a": 1}}))
    assert plugin.status_code == 400

    # Nothing was applied by any of the four rejected requests.
    db.session.expire_all()
    refreshed = await db.session.get(AppGroup, owner_group_id)
    assert refreshed is not None
    assert refreshed.name == original_name
    assert refreshed.app_id == original_app_id
    assert refreshed.type == "app_group"
    assert not refreshed.plugin_data


async def test_non_admin_type_change_is_rejected_before_rename(
    client: AsyncClient,
    db: Db,
    mocker: MockerFixture,
    access_app: App,
    user: OktaUser,
    url_for: Any,
    mock_user: Any,
) -> None:
    """A group owner who is not an Access admin asks to change the group's
    type and rename it in one PUT. The request must fail with 403 before
    anything is written: the name must stay as it was in the database and
    nothing may be pushed to Okta."""
    update_group_spy = mocker.patch.object(okta, "update_group")

    app_group = AppGroupFactory.build(
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{access_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Members",
        app_id=access_app.id,
        is_owner=False,
    )
    db.session.add_all([user, access_app, app_group])
    await db.session.commit()
    await ModifyGroupUsers(group=app_group, owners_to_add=[user.id], sync_to_okta=False).execute()

    group_id = app_group.id
    app_id = access_app.id
    original_name = app_group.name
    mock_user(user.id)

    group_url = url_for("api-groups.group_by_id", group_id=group_id)
    rep = await client.put(group_url, json={"type": "okta_group", "name": "Engineering", "description": "desc"})
    assert rep.status_code == 403, rep.text

    db.session.expire_all()
    stored = await db.session.get(OktaGroup, group_id)
    assert stored is not None
    assert stored.name == original_name
    assert type(stored) is AppGroup
    update_group_spy.assert_not_called()

    # The same owner can still do a plain rename within the current type.
    rep = await client.put(
        group_url,
        json={"type": "app_group", "name": f"{original_name}2", "description": "desc", "app_id": app_id},
    )
    assert rep.status_code == 200, rep.text


async def test_put_group_app_owner_group_tolerates_a_plugin_status_echo(
    client: AsyncClient, db: Db, mocker: MockerFixture, url_for: Any
) -> None:
    """A plugin status echo is not a configuration change.

    plugin_data arrives as a patch and ModifyGroupPluginData preserves the per-plugin
    status keys it omits, so the edit form submits configuration only. Once a lifecycle
    plugin has written status, comparing the raw patch against the stored document would
    report a change on every edit and reject it.
    """
    owner_app = AppFactory.build()
    owner_group = AppGroupFactory.build(
        app_id=owner_app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{owner_app.name}"
        f"{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
        description=app_owners_group_description(owner_app.name),
        plugin_data={
            "audit_logger": {
                "configuration": {"level": "info", "channel": "#ops"},
                "status": {"synced_at": "yesterday"},
            }
        },
    )
    db.session.add_all([owner_app, owner_group])
    await db.session.commit()
    owner_group_id = owner_group.id

    mocker.patch.object(okta, "update_group")
    group_url = url_for("api-groups.group_by_id", group_id=owner_group_id)

    # The configuration is unchanged; only `status` is absent, as the form submits it.
    echo = await client.put(
        group_url,
        json=AppGroupUpdateBodyFactory.json(
            description="Owners, plus billing approvers.",
            plugin_data={"audit_logger": {"configuration": {"level": "info"}}},
        ),
    )
    assert echo.status_code == 200, echo.text
    assert echo.json()["description"] == "Owners, plus billing approvers."

    # A patch naming a subset of the configuration merges key by key, so one that repeats
    # only unchanged keys asks for nothing.
    subset = await client.put(
        group_url,
        json=AppGroupUpdateBodyFactory.json(
            plugin_data={"audit_logger": {"configuration": {"level": "info"}}},
        ),
    )
    assert subset.status_code == 200, subset.text

    # A real configuration change is still refused.
    changed = await client.put(
        group_url,
        json=AppGroupUpdateBodyFactory.json(
            plugin_data={"audit_logger": {"configuration": {"level": "debug"}}},
        ),
    )
    assert changed.status_code == 400
    assert "Plugin configuration" in changed.json()["detail"]

    # The status a plugin wrote survives the accepted edit.
    db.session.expire_all()
    refreshed = await db.session.get(AppGroup, owner_group_id)
    assert refreshed is not None
    assert refreshed.plugin_data["audit_logger"]["status"] == {"synced_at": "yesterday"}


_STORED_PLUGIN_DATA = {"p": {"configuration": {"level": "info", "channel": "#ops"}, "status": {"s": 1}}}


@pytest.mark.parametrize(
    "case, patch, stored, expected",
    [
        ("a patch repeating a subset of unchanged keys", {"p": {"configuration": {"level": "info"}}}, None, False),
        (
            "a patch repeating the whole configuration",
            {"p": {"configuration": {"level": "info", "channel": "#ops"}}},
            None,
            False,
        ),
        ("a changed configuration value", {"p": {"configuration": {"level": "debug"}}}, None, True),
        ("a configuration key the stored data lacks", {"p": {"configuration": {"new": 1}}}, None, True),
        ("a status the plugin already wrote", {"p": {"status": {"s": 1}}}, None, False),
        ("a status that differs", {"p": {"status": {"s": 2}}}, None, True),
        ("an entry in an unrecognised shape", {"p": {"a": 1}}, None, True),
        ("an entry for a plugin with nothing stored", {"q": {"a": 1}}, None, True),
        ("an empty patch", {}, None, False),
        (
            "an unchanged list value",
            {"p": {"configuration": {"l": [1, 2]}}},
            {"p": {"configuration": {"l": [1, 2]}}},
            False,
        ),
        (
            "a changed list value",
            {"p": {"configuration": {"l": [1, 3]}}},
            {"p": {"configuration": {"l": [1, 2]}}},
            True,
        ),
        ("an explicit null for a key not stored", {"p": {"configuration": {"z": None}}}, None, True),
        ("any entry when nothing is stored", {"p": {"configuration": {"a": 1}}}, {}, True),
        # Below a setting the merge replaces the value whole, so a patch naming a nested
        # value drops the siblings it leaves out even when every leaf it names matches.
        (
            "a nested value missing a sibling the merge would drop",
            {"p": {"configuration": {"opts": {"a": 1}}}},
            {"p": {"configuration": {"opts": {"a": 1, "b": 2}}}},
            True,
        ),
        (
            "a nested value repeated in full",
            {"p": {"configuration": {"opts": {"a": 1, "b": 2}}}},
            {"p": {"configuration": {"opts": {"a": 1, "b": 2}}}},
            False,
        ),
    ],
)
def test_owner_group_plugin_config_changing(
    case: str, patch: dict[str, Any], stored: dict[str, Any] | None, expected: bool
) -> None:
    """The guard mirrors how ModifyGroupPluginData merges: key by key, at every level.

    Only the values a patch names can change anything, so repeating unchanged ones -- or
    leaving out the status a plugin wrote -- asks for nothing.
    """
    group = cast(AppGroup, SimpleNamespace(plugin_data=_STORED_PLUGIN_DATA if stored is None else stored))
    assert _owner_group_plugin_config_changing(group, patch) is expected, case
