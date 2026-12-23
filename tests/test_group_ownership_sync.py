import logging
from collections import namedtuple
from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.extensions import Db
from api.models import AppGroup, OktaGroup, OktaUser, OktaUserGroupMember
from api.services import okta
from api.services.okta_service import Group, OktaResourceNotFoundError, User
from api.syncer import OKTA_SYNCED_OWNER_REASON, sync_group_ownerships
from tests.factories import AppFactory, AppGroupFactory, GroupFactory, RoleGroupFactory, UserFactory

OwnershipDetails = namedtuple("OwnershipDetails", ["expired_at", "db_pk"])


async def test_ownership_sync(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.build_batch(3)
    _initial_db_users, _initial_db_groups = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == initial_okta_groups[0].id:
            return initial_okta_users
        return []

    ownerships = await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, False)

    assert ownerships is not None


async def test_ownership_in_okta_not_in_db_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _initial_db_users, _initial_db_groups = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == initial_okta_groups[0].id:
            return initial_okta_users
        return []

    delete_ownership_spy = mocker.patch.object(okta, "remove_owner_from_group")

    _ = await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, True)

    owners = await _get_group_owners(db, initial_okta_groups[0].id)

    assert delete_ownership_spy.call_count == 3

    assert len(owners) == 0


async def test_ownership_in_okta_not_in_db_not_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _, _ = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == initial_okta_groups[0].id:
            return initial_okta_users
        return []

    _ = await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, False)

    owners = await _get_group_owners(db, initial_okta_groups[0].id)

    assert owners is not None
    assert len(owners) == 3


async def test_ownership_in_db_not_in_okta_not_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _, _ = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        return []

    # Add expired group ownership
    expired_date = datetime.now() - timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[0].id,
        initial_okta_groups[0].id,
        expired_date,
    )

    # Add non-expired owner
    non_expired_date = datetime.now() + timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[1].id,
        initial_okta_groups[0].id,
        non_expired_date,
    )

    remove_ownership_spy = mocker.patch.object(okta, "remove_owner_from_group")
    await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, False)

    owners_rows = await _get_group_owners(db, initial_okta_groups[0].id)

    # The spy used to target only the syncer's direct (authoritative) removal
    # path; ModifyGroupUsers' internal removal went through the separate
    # `async_remove_owner_from_group` name. With the names merged, the single
    # ModifyGroupUsers removal of the non-expired owner now hits the spy too.
    assert remove_ownership_spy.call_count == 1
    assert len(owners_rows) == 2
    # Verify expired user is not updated
    assert owners_rows[initial_okta_users[0].id].expired_at == expired_date
    assert owners_rows[initial_okta_users[1].id].expired_at < non_expired_date


async def test_ownership_in_db_not_in_okta_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _, _ = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        return []

    # Add expired group ownership
    expired_date = datetime.now() - timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[0].id,
        initial_okta_groups[0].id,
        expired_date,
    )

    # Add non-expired owner
    non_expired_date = datetime.now() + timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[1].id,
        initial_okta_groups[0].id,
        non_expired_date,
    )

    add_ownership_spy = mocker.patch.object(okta, "add_owner_to_group")
    await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, True)

    owners_rows = await _get_group_owners(db, initial_okta_groups[0].id)

    assert add_ownership_spy.call_count == 1
    assert len(owners_rows) == 2
    # Verify expired user is not updated
    assert owners_rows[initial_okta_users[0].id].expired_at == expired_date
    assert owners_rows[initial_okta_users[1].id].expired_at == non_expired_date


async def test_app_ownership_in_db_not_in_okta_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    app = AppFactory.build()
    app_owner_group = AppGroupFactory.build(
        app_id=app.id,
        is_owner=True,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Owners",
    )
    app_non_owner_group = AppGroupFactory.build(
        app_id=app.id,
        is_owner=False,
        name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}NoneOwners",
    )
    db.session.add(app)
    db.session.add(app_owner_group)
    db.session.add(app_non_owner_group)
    await db.session.commit()

    _, _ = await seed_db(db, initial_okta_users, [])

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        return []

    # Add expired group ownership
    expired_date = datetime.now() - timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[0].id,
        app_non_owner_group.id,
        expired_date,
    )

    # Add non-expired owner
    non_expired_date = datetime.now() + timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[1].id,
        app_owner_group.id,
        non_expired_date,
    )

    add_ownership_spy = mocker.patch.object(okta, "add_owner_to_group")

    await run_sync(
        db,
        mocker,
        [
            GroupFactory.create(
                config={
                    "name": app_owner_group.name,
                    "id": app_owner_group.id,
                    "type": "OKTA_GROUP",
                }
            ),
            GroupFactory.create(
                config={
                    "name": app_non_owner_group.name,
                    "id": app_non_owner_group.id,
                    "type": "OKTA_GROUP",
                }
            ),
        ],
        fake_list_owners_for_group,
        True,
    )

    owners_rows = {}
    owners_rows.update(await _get_group_owners(db, app_owner_group.id))
    owners_rows.update(await _get_group_owners(db, app_non_owner_group.id))

    # Expect adding one owner to the app owner Okta group and one owner to the app non-owner Okta group
    assert add_ownership_spy.call_count == 2
    assert len(owners_rows) == 2
    # Verify expired user is not updated
    assert owners_rows[initial_okta_users[0].id].expired_at == expired_date
    assert owners_rows[initial_okta_users[1].id].expired_at == non_expired_date


async def test_ownership_in_both_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _, _ = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == initial_okta_groups[0].id:
            return [initial_okta_users[0], initial_okta_users[1]]
        return []

    # Add expired group ownership
    expired_date = datetime.now() - timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[0].id,
        initial_okta_groups[0].id,
        expired_date,
    )

    # Add non-expired owner
    non_expired_date = datetime.now() + timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[1].id,
        initial_okta_groups[0].id,
        non_expired_date,
    )

    remove_ownership_spy = mocker.patch.object(okta, "remove_owner_from_group")
    await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, True)

    owners_rows = await _get_group_owners(db, initial_okta_groups[0].id)

    assert remove_ownership_spy.call_count == 1
    assert len(owners_rows) == 2
    # Verify expired user is not updated
    assert owners_rows[initial_okta_users[0].id].expired_at == expired_date
    # Verify valid user is untouched
    assert owners_rows[initial_okta_users[1].id].expired_at == non_expired_date


async def test_ownership_in_both_non_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _, _ = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == initial_okta_groups[0].id:
            return [initial_okta_users[0], initial_okta_users[1]]
        return []

    # Add expired group ownership
    expired_date = datetime.now() - timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[0].id,
        initial_okta_groups[0].id,
        expired_date,
    )

    # Add non-expired owner
    non_expired_date = datetime.now() + timedelta(days=1)
    await _add_group_ownership_record(
        db,
        initial_okta_users[1].id,
        initial_okta_groups[0].id,
        non_expired_date,
    )

    remove_ownership_spy = mocker.patch.object(okta, "remove_owner_from_group")
    await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, False)

    owners_rows = await _get_group_owners(db, initial_okta_groups[0].id)

    assert remove_ownership_spy.call_count == 0
    assert len(owners_rows) == 2

    # Verify expired user is synced in. 'None' expiry date indicates
    # ownership was synced in from okta
    assert owners_rows[initial_okta_users[0].id].expired_at is None

    # Verify that non-expired ownerships are unchanged
    assert owners_rows[initial_okta_users[1].id].expired_at == non_expired_date


async def test_ownership_unamanaged_group_in_okta_not_in_db_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _initial_db_users, _initial_db_groups = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == initial_okta_groups[0].id:
            return initial_okta_users
        return []

    delete_ownership_spy = mocker.patch.object(okta, "remove_owner_from_group")

    _ = await run_sync(
        db,
        mocker,
        initial_okta_groups,
        fake_list_owners_for_group,
        True,
        groups_with_rules={initial_okta_groups[0].id},
    )

    owners = await _get_group_owners(db, initial_okta_groups[0].id)

    # Verify no deletes occurred because the group was listed as managed
    assert delete_ownership_spy.call_count == 0
    assert len(owners) == 3


async def test_ownership_through_multiple_groups_non_authoritative(db: Db, mocker: MockerFixture) -> None:
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _, _ = await seed_db(db, initial_okta_users, initial_okta_groups)

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == initial_okta_groups[0].id:
            return [initial_okta_users[0]]
        return []

    # Add group ownership for user 0
    date_1 = datetime.now() + timedelta(days=2)
    pk_1 = await _add_group_ownership_record(
        db,
        initial_okta_users[0].id,
        initial_okta_groups[0].id,
        date_1,
    )

    # Add another ownership for user 0
    date_2 = datetime.now() + timedelta(days=1)
    pk_2 = await _add_group_ownership_record(
        db,
        initial_okta_users[0].id,
        initial_okta_groups[0].id,
        date_2,
    )

    remove_ownership_spy = mocker.patch.object(okta, "remove_owner_from_group")
    await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, False)

    assert remove_ownership_spy.call_count == 0

    # Verify expired user is synced in. 'None' expiry date indicates
    # ownership was synced in from okta
    assert (await _get_group_ownership(db, pk_1)).expired_at == date_1
    assert (await _get_group_ownership(db, pk_2)).expired_at == date_2


async def test_ownership_sync_of_externally_managed_role(db: Db, mocker: MockerFixture) -> None:
    """The sync ends only owners it copied in from Okta, and copies in none."""
    access_owner, stale_synced, listed_synced, okta_only = UserFactory.create_batch(4)
    (okta_role,) = GroupFactory.create_batch(1)
    await seed_db(db, [access_owner, stale_synced, listed_synced, okta_only], [])
    db.session.add(RoleGroupFactory.build(id=okta_role.id, name="Role-" + okta_role.id, is_managed=False))
    db.session.add_all(
        [
            OktaUserGroupMember(
                user_id=access_owner.id, group_id=okta_role.id, is_owner=True, created_actor_id=access_owner.id
            ),
            OktaUserGroupMember(
                user_id=stale_synced.id, group_id=okta_role.id, is_owner=True, created_reason=OKTA_SYNCED_OWNER_REASON
            ),
            OktaUserGroupMember(
                user_id=listed_synced.id, group_id=okta_role.id, is_owner=True, created_reason=OKTA_SYNCED_OWNER_REASON
            ),
        ]
    )
    await db.session.commit()
    add_owner = mocker.patch.object(okta, "add_owner_to_group")
    remove_owner = mocker.patch.object(okta, "remove_owner_from_group")

    await run_sync(
        db,
        mocker,
        [okta_role],
        lambda _: [listed_synced, okta_only],
        False,
        groups_with_rules={okta_role.id},
    )

    owners = await _get_group_owners(db, okta_role.id)
    assert owners[access_owner.id].expired_at is None
    assert owners[listed_synced.id].expired_at is None
    assert owners[stale_synced.id].expired_at is not None
    assert okta_only.id not in owners
    add_owner.assert_not_called()
    remove_owner.assert_not_called()


async def seed_db(db: Db, users: list[OktaUser], groups: list[OktaGroup]) -> tuple[list[OktaUser], list[OktaGroup]]:
    async with AsyncSession(db.engine) as session:
        session.add_all([Group(g).update_okta_group(OktaGroup(), {}) for g in groups])
        session.add_all([User(u).update_okta_user(OktaUser(), {}) for u in users])
        await session.commit()

        return (
            list((await session.scalars(select(OktaUser))).all()),
            list((await session.scalars(select(OktaGroup))).all()),
        )


async def test_ownership_sync_skips_group_deleted_mid_run_at_warning(
    db: Db, mocker: MockerFixture, caplog: pytest.LogCaptureFixture
) -> None:
    """The ownership pass shares the membership pass's stale group snapshot, so it hits
    the same benign 404 for a group deleted mid-run. Skip it at WARNING, not ERROR."""
    initial_okta_users = UserFactory.create_batch(3)
    initial_okta_groups = GroupFactory.create_batch(3)
    _, _ = await seed_db(db, initial_okta_users, initial_okta_groups)

    deleted_group_id = initial_okta_groups[0].id

    def fake_list_owners_for_group(group_id: str) -> list[User]:
        if group_id == deleted_group_id:
            raise OktaResourceNotFoundError(
                f"Okta HTTP 404 E0000007 Not found: Resource not found: {group_id} (UserGroup)"
            )
        if group_id == initial_okta_groups[1].id:
            return initial_okta_users
        return []

    with caplog.at_level(logging.WARNING):
        _ = await run_sync(db, mocker, initial_okta_groups, fake_list_owners_for_group, False)

    assert len(await _get_group_owners(db, initial_okta_groups[1].id)) == 3
    assert len(await _get_group_owners(db, deleted_group_id)) == 0

    # Scoped to the syncer's own logger — unrelated fan-out noise from Okta mutation
    # calls the test doesn't stub is not what's under test here.
    syncer_records = [record for record in caplog.records if record.name == "api.syncer"]
    assert not any(record.levelno >= logging.ERROR for record in syncer_records)
    assert any(
        record.levelno == logging.WARNING and deleted_group_id in record.getMessage() for record in syncer_records
    )


async def run_sync(
    db: Db,
    mocker: MockerFixture,
    okta_groups: list[OktaGroup],
    user_ownership_func: Callable[[str], list[User]],
    act_as_authority: bool,
    groups_with_rules: set[str] | None = None,
) -> list[OktaUserGroupMember]:
    async with AsyncSession(db.engine) as session:
        mocker.patch.object(okta, "list_groups", return_value=okta_groups)

        mocker.patch.object(okta, "list_owners_for_group", side_effect=user_ownership_func)

        mocker.patch.object(okta, "list_groups_with_active_rules", return_value=groups_with_rules or set())

        await sync_group_ownerships(act_as_authority, concurrency=10)

        return list((await session.scalars(select(OktaUserGroupMember))).all())


async def _get_group_owners(db: Db, group_id: str) -> dict[str, OwnershipDetails]:
    return {
        m.user_id: OwnershipDetails(m.ended_at, m.id)
        for m in (
            await db.session.scalars(
                select(OktaUserGroupMember)
                .where(OktaUserGroupMember.group_id == group_id)
                .where(OktaUserGroupMember.is_owner.is_(True))
                # Keyed by user_id below, so the newest row per user must win
                # regardless of which scan plan (and row order) the DB picks.
                .order_by(OktaUserGroupMember.id)
            )
        ).all()
    }


async def _get_group_ownership(db: Db, ownership_id: int) -> OwnershipDetails:
    ownership = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .where(OktaUserGroupMember.id == ownership_id)
            .where(OktaUserGroupMember.is_owner.is_(True))
        )
    ).one()

    return OwnershipDetails(ownership.ended_at, ownership.id)


async def _add_group_ownership_record(db: Db, user_id: str, group_id: str, ended_at: datetime) -> int:
    ownership = OktaUserGroupMember(user_id=user_id, group_id=group_id, ended_at=ended_at, is_owner=True)
    db.session.add(ownership)
    await db.session.commit()

    await db.session.refresh(ownership)
    return ownership.id
