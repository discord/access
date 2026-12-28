import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from okta.models.group_rule import GroupRule as OktaGroupRuleType
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import (
    aliased,
    joinedload,
    selectinload,
    with_polymorphic,
)

from api.config import settings
from api.extensions import db
from api.models import (
    AccessRequest,
    AccessRequestStatus,
    App,
    AppGroup,
    GroupRequest,
    OktaGroup,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
    RoleRequest,
)
from api.models.app_group import get_access_owners, get_app_managers
from api.models.okta_group import get_group_managers
from api.operations import (
    DeleteGroup,
    DeleteUser,
    ModifyGroupUsers,
    RejectAccessRequest,
    RejectGroupRequest,
    RejectRoleRequest,
    UnmanageGroup,
)
from api.plugins import NotificationHook, send_notification
from api.services import okta
from api.services.okta_service import (
    Group,
    OktaResourceNotFoundError,
    OktaTransientError,
    User,
    is_managed_group,
)

logger = logging.getLogger(__name__)

# Okta group rules keyed by the group id they assign users to, as returned by
# ``okta.list_groups_with_active_rules`` and consumed by ``is_managed_group``.
_GroupRulesByGroupId = dict[str, list[OktaGroupRuleType]]


async def _prefetch_group_okta_lists(
    groups: list[Group],
    fetch: Callable[[str], Awaitable[list[User]]],
    concurrency: int,
) -> AsyncIterator[tuple[Group, list[User] | Exception]]:
    """Yield ``(group, okta_list)`` pairs, keeping up to ``concurrency`` Okta fetches in flight.

    A bounded sliding window: ``concurrency`` fetches are started up front, and each
    time one finishes its result is yielded and a fetch for the next group is
    started to refill the window. This overlaps the Okta round trips with the
    caller's (sequential) DB reconciliation and keeps each fetch independent, so a
    slow group does not hold up the others, while bounding both the load on Okta's
    rate limits and the peak memory held (at most ``concurrency`` in-flight lists).
    Pairs are yielded in completion order; each group is reconciled independently,
    so order does not matter.

    A failing fetch yields its exception as the paired value, so the caller
    inspects each value and skips the failures without the failure affecting the
    other groups. These fetch coroutines do network I/O only and must never touch
    ``db.session`` (the concurrency rule in ``api/extensions.py``); the caller
    reconciles each yielded pair against the DB on its own sequential code path.
    """
    remaining = iter(groups)
    in_flight: dict[asyncio.Task[list[User]], Group] = {}

    def _start_next() -> None:
        group = next(remaining, None)
        if group is not None:
            in_flight[asyncio.ensure_future(fetch(group.id))] = group

    try:
        for _ in range(concurrency):
            _start_next()

        while in_flight:
            done, _ = await asyncio.wait(set(in_flight), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                group = in_flight.pop(task)
                try:
                    # Capture an Exception as the paired value so the caller can
                    # skip just this group; a CancelledError (shutdown) is not an
                    # Exception, so it propagates and stops the run rather than
                    # being swallowed.
                    result: list[User] | Exception = task.result()
                except Exception as exc:  # noqa: BLE001 - handed to the caller, which skips just this group
                    result = exc
                # Refill the window before yielding so the replacement fetch
                # overlaps the caller's reconciliation of this result.
                _start_next()
                yield group, result
    finally:
        # Cancel any still-in-flight fetches if the caller stops early.
        for task in in_flight:
            task.cancel()
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)


async def sync_users() -> None:
    logger.info("User sync starting")

    # Get all users from okta
    users = await okta.list_users()
    user_type_to_user_attrs_to_titles = {}

    # Hydrate all users into sql alchemy context at once
    # to avoid a roundtrip for each user
    _ = (await db.session.scalars(select(OktaUser))).all()

    # Users the upsert below marks deleted because Okta suspended or
    # deactivated them. Marking them in the upsert's commit cuts off their
    # sign-in at once; DeleteUser then ends their access and audits it.
    newly_suspended_ids: list[str] = []

    for user in users:
        logger.info("Syncing user %s", user.id)

        if user.type.id not in user_type_to_user_attrs_to_titles:
            user_type_to_user_attrs_to_titles[user.type.id] = (
                await okta.get_user_schema(user.type.id)
            ).user_attrs_to_titles()

        user_attrs_to_titles = user_type_to_user_attrs_to_titles[user.type.id]

        db_user = await db.session.get(OktaUser, user.id)

        if db_user is None:
            logger.info("Creating user in DB %s", user.id)
            db.session.add(user.update_okta_user(OktaUser(), user_attrs_to_titles))

        else:
            # User was found. Let's update
            was_active = db_user.deleted_at is None
            user.update_okta_user(db_user, user_attrs_to_titles)
            if was_active and db_user.deleted_at is not None:
                newly_suspended_ids.append(db_user.id)

    await db.session.commit()

    # Delete users and end all group memberships in the DB for users that are suspended/deactivated in Okta
    for user_id in newly_suspended_ids:
        logger.info("Deleting user in DB %s that was suspended/deactivated in Okta", user_id)
        await DeleteUser(user=user_id, newly_deleted=True).execute()

    # Delete users and end all group memberships in the DB for users that are deleted in Okta
    active_user_ids = [u.id for u in filter(lambda u: u.get_deleted_at() is None, users)]

    more_users_to_delete = (
        await db.session.scalars(
            select(OktaUser).where(OktaUser.id.not_in(active_user_ids)).where(OktaUser.deleted_at.is_(None))
        )
    ).all()

    for db_user in more_users_to_delete:
        logger.info("Deleting user in DB %s that was deleted in Okta", db_user.id)
        await DeleteUser(user=db_user.id, sync_to_okta=False).execute()

    # End all active group memberships in the DB for users that were previously deleted
    db_deleted_users_with_access = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .join(OktaUserGroupMember.user)
            .where(OktaUser.deleted_at.isnot(None))
            .where(or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))
        )
    ).all()
    for user_id in {u.user_id for u in db_deleted_users_with_access}:
        logger.info("Ending active group ownerships/memberships for deleted user in DB %s", user_id)
        await DeleteUser(user=user_id).execute()

    # Sync manager foreign keys, as Okta only gives us employee numbers
    users_by_employee_number = {
        user.profile.employee_number: user for user in filter(lambda u: u.profile.employee_number is not None, users)
    }
    for user in users:
        db_user = await db.session.get(OktaUser, user.id)
        if db_user is None:
            # The user iteration just upserted this row, so a None here
            # would only happen if Okta returned a duplicate id mid-iteration.
            continue
        manager = users_by_employee_number.get(user.profile.manager_id, None)
        db_user.manager_id = getattr(manager, "id", None)

    await db.session.commit()

    logger.info("User sync finished.")


async def sync_groups(
    act_as_authority: bool,
    group_ids_with_group_rules: _GroupRulesByGroupId | None = None,
) -> None:
    logger.info("Group sync starting")

    groups_in_okta = await okta.list_groups()
    db_group_ids = set((await db.session.scalars(select(OktaGroup.id).where(OktaGroup.deleted_at.is_(None)))).all())

    if group_ids_with_group_rules is None:
        group_ids_with_group_rules = await okta.list_groups_with_active_rules()

    for group in groups_in_okta:
        logger.info("Syncing group %s", group.id)

        # Remove found groups from deleted group ids
        db_group_ids.discard(group.id)

        db_group = await db.session.get(OktaGroup, group.id)

        # Handle the case where the group is in okta but not in the DB.
        if db_group is None:
            if act_as_authority:
                logger.info("A new group %s was added directly through okta. Deleting.", group.id)
                await okta.delete_group(group.id)
            else:
                logger.info("A new group %s was added directly through okta. Adding to DB.", group.id)
                db.session.add(group.update_okta_group(OktaGroup(), group_ids_with_group_rules))

        # Handle the case where we've marked the group as deleted, but it still exists in okta
        elif db_group.deleted_at:
            if act_as_authority:
                logger.info("Group %s is marked as deleted, but still exists in okta. Deleting.", group.id)
                await DeleteGroup(group=group.id).execute()
            else:
                logger.info("Group %s is marked as deleted, but still exists in okta. Resurrecting.", group.id)
                db_group.deleted_at = None

        # Handle the cases where the group is active in both Okta and our DB.
        else:
            if not act_as_authority:
                was_previously_managed = db_group.is_managed
                db_group = group.update_okta_group(db_group, group_ids_with_group_rules)

                if not db_group.is_managed and was_previously_managed:
                    await UnmanageGroup(group=db_group).execute()

    # Any remaining group ids have been deleted from okta's side.
    if len(db_group_ids) > 0:
        logger.info(
            "%s groups exist locally but not in Okta. Deleting locally. Group Ids: %s", len(db_group_ids), db_group_ids
        )

        for group_id in db_group_ids:
            await DeleteGroup(group=group_id, sync_to_okta=False).execute()

    await db.session.commit()
    logger.info("Group sync finished.")


async def sync_group_memberships(
    act_as_authority: bool,
    groups: list[Group] | None = None,
    group_ids_with_group_rules: _GroupRulesByGroupId | None = None,
    *,
    concurrency: int,
) -> None:
    logger.info("Membership sync started.")
    if groups is None:
        groups = await okta.list_groups()

    # Hydrate all groups into sql alchemy context at once
    # to avoid a roundtrip for each group
    _ = (await db.session.scalars(select(with_polymorphic(OktaGroup, [AppGroup, RoleGroup])))).all()

    if group_ids_with_group_rules is None:
        group_ids_with_group_rules = await okta.list_groups_with_active_rules()

    async for group, members in _prefetch_group_okta_lists(groups, okta.list_users_for_group, concurrency):
        if isinstance(members, OktaTransientError):
            logger.warning("Transient Okta error listing members for group %s, skipping.", group.id, exc_info=members)
            continue
        if isinstance(members, OktaResourceNotFoundError):
            logger.warning(
                "Group %s no longer exists in Okta (deleted after this run's group "
                "snapshot was taken), skipping membership sync.",
                group.id,
            )
            continue
        if isinstance(members, Exception):
            logger.error("Failed to list members for group %s, skipping.", group.id, exc_info=members)
            continue

        try:
            is_managed = is_managed_group(group, group_ids_with_group_rules)

            act_authoritatively = act_as_authority and is_managed

            logger.info("Syncing group %s. act_authoritatively: %s", group.id, act_authoritatively)

            logger.info("Fetched users list for group %s", group.id)

            db_all_group_members = {
                row.id: row.user_id
                for row in await db.session.execute(
                    select(
                        OktaUserGroupMember.user_id,
                        OktaUserGroupMember.id,
                    ).where(
                        OktaUserGroupMember.group_id == group.id,
                        OktaUserGroupMember.is_owner.is_(False),
                        or_(
                            OktaUserGroupMember.ended_at.is_(None),
                            OktaUserGroupMember.ended_at > func.now(),
                        ),
                    )
                )
            }

            for member in members:
                # User is a member in okta but not in the DB
                if member.id not in db_all_group_members.values():
                    logger.info("User %s is not in the group in our DB.", member.id)

                    if act_authoritatively:
                        await okta.remove_user_from_group(group.id, member.id)
                    else:
                        reason = (
                            "User in Okta group but not in Access group."
                            if is_managed
                            else "User added via Okta group rule."
                        )
                        await ModifyGroupUsers(
                            group=group.id,
                            members_to_add=[member.id],
                            created_reason=reason,
                        ).execute()

                # User is a member in okta and an entry exists in our DB
                else:
                    db_all_group_members = {k: v for k, v in db_all_group_members.items() if v != member.id}

            logger.info("Members in Okta synced to DB.")

            # All remaining values are memberships that are marked active in our DB
            # But are not valid memberships in okta
            if db_all_group_members:
                logger.info(
                    "Users were marked as members in the DB but not in okta. Updating. User IDs: %s",
                    db_all_group_members,
                )

                distinct_member_ids = set(db_all_group_members.values())
                if act_authoritatively:
                    # Create in okta
                    for member_id in distinct_member_ids:
                        await okta.add_user_to_group(group.id, member_id)
                else:
                    # Remove the direct group memberships to this group in our DB
                    # This will not affect group memberships that are via other group roles
                    await ModifyGroupUsers(group=group.id, members_to_remove=list(distinct_member_ids)).execute()

            logger.info("Members in DB synced to Okta.")

            await db.session.commit()
        except OktaTransientError:
            logger.warning("Transient Okta error syncing memberships for group %s, skipping.", group.id, exc_info=True)
            await db.session.rollback()
            continue
        except Exception:
            logger.exception("Failed to sync memberships for group %s, skipping.", group.id)
            await db.session.rollback()
            continue

    logger.info("Membership sync finished.")


# The created_reason the ownership sync writes for an owner it copies in from
# Okta for an unmanaged group. It marks the rows the sync may later end for an
# externally managed role.
OKTA_SYNCED_OWNER_REASON = "User was added via Okta group rule."


async def sync_group_ownerships(
    act_as_authority: bool,
    groups: list[Group] | None = None,
    group_ids_with_group_rules: _GroupRulesByGroupId | None = None,
    *,
    concurrency: int,
) -> None:
    logger.info("Ownership sync started.")
    if groups is None:
        groups = await okta.list_groups()

    if group_ids_with_group_rules is None:
        group_ids_with_group_rules = await okta.list_groups_with_active_rules()

    # Access is the record of who owns an externally managed role: owners added
    # in Access are not pushed to Okta, and Okta's owners are not copied in. The
    # sync only ends owners it copied in itself once Okta stops listing them.
    role_ids = set((await db.session.scalars(select(RoleGroup.id).where(RoleGroup.deleted_at.is_(None)))).all())

    async for group, owners in _prefetch_group_okta_lists(groups, okta.list_owners_for_group, concurrency):
        if isinstance(owners, OktaTransientError):
            logger.warning("Transient Okta error listing owners for group %s, skipping.", group.id, exc_info=owners)
            continue
        if isinstance(owners, OktaResourceNotFoundError):
            logger.warning(
                "Group %s no longer exists in Okta (deleted after this run's group "
                "snapshot was taken), skipping ownership sync.",
                group.id,
            )
            continue
        if isinstance(owners, Exception):
            logger.error("Failed to list owners for group %s, skipping.", group.id, exc_info=owners)
            continue

        try:
            is_managed = is_managed_group(group, group_ids_with_group_rules)

            act_authoritatively = act_as_authority and is_managed

            externally_managed_role = not is_managed and group.id in role_ids

            logger.info("Syncing group %s. act_authoritatively: %s", group.id, act_authoritatively)

            only_synced_owners = (
                [
                    OktaUserGroupMember.created_actor_id.is_(None),
                    OktaUserGroupMember.created_reason == OKTA_SYNCED_OWNER_REASON,
                ]
                if externally_managed_role
                else []
            )
            db_all_group_owners = {
                row.id: row.user_id
                for row in await db.session.execute(
                    select(
                        OktaUserGroupMember.user_id,
                        OktaUserGroupMember.id,
                    ).where(
                        OktaUserGroupMember.group_id == group.id,
                        OktaUserGroupMember.is_owner.is_(True),
                        or_(
                            OktaUserGroupMember.ended_at.is_(None),
                            OktaUserGroupMember.ended_at > func.now(),
                        ),
                        *only_synced_owners,
                    )
                )
            }

            # If the group ownership is managed by Access and there are no owners for it
            # check to see if it's an AppGroup and if so, add the app owners as owners in Okta
            if act_authoritatively and len(db_all_group_owners) == 0:
                app_group = (
                    await db.session.scalars(
                        select(AppGroup)
                        .options(
                            joinedload(AppGroup.app).options(selectinload(App.active_owner_app_groups)),
                        )
                        .where(AppGroup.deleted_at.is_(None))
                        .where(AppGroup.id == group.id)
                    )
                ).first()

                if app_group is not None and not app_group.is_owner:
                    app_owner_group_ids = [g.id for g in app_group.app.active_owner_app_groups]
                    db_all_group_owners = {
                        row.id: row.user_id
                        for row in await db.session.execute(
                            select(
                                OktaUserGroupMember.user_id,
                                OktaUserGroupMember.id,
                            ).where(
                                OktaUserGroupMember.group_id.in_(app_owner_group_ids),
                                OktaUserGroupMember.is_owner.is_(True),
                                or_(
                                    OktaUserGroupMember.ended_at.is_(None),
                                    OktaUserGroupMember.ended_at > func.now(),
                                ),
                            )
                        )
                    }

            for owner in owners:
                # User is a owner in okta but not in the DB
                if owner.id not in db_all_group_owners.values():
                    logger.info("User %s is not in the group in our DB.", owner.id)

                    if externally_managed_role:
                        continue
                    if act_authoritatively:
                        await okta.remove_owner_from_group(group.id, owner.id)
                    else:
                        reason = (
                            "User in Okta group but not in Access group." if is_managed else OKTA_SYNCED_OWNER_REASON
                        )
                        await ModifyGroupUsers(
                            group=group.id,
                            owners_to_add=[owner.id],
                            created_reason=reason,
                        ).execute()

                # User is a owner in okta and an entry exists in our DB
                else:
                    db_all_group_owners = {k: v for k, v in db_all_group_owners.items() if v != owner.id}

            # All remaining values are ownerships that are marked active in our DB
            # But are not valid ownerships in okta
            if db_all_group_owners:
                logger.info(
                    "Users were marked as owners in the DB but not in okta. Updating. User IDs: %s", db_all_group_owners
                )

                distinct_owner_ids = set(db_all_group_owners.values())
                if act_authoritatively:
                    # Create in okta
                    for owner_id in distinct_owner_ids:
                        await okta.add_owner_to_group(group.id, owner_id)
                else:
                    # Remove the direct group ownerships to this group in our DB
                    # This will not affect group ownerships that are via other group roles
                    await ModifyGroupUsers(group=group.id, owners_to_remove=list(distinct_owner_ids)).execute()

            await db.session.commit()
        except OktaTransientError:
            logger.warning("Transient Okta error syncing ownerships for group %s, skipping.", group.id, exc_info=True)
            await db.session.rollback()
            continue
        except Exception:
            logger.exception("Failed to sync ownerships for group %s, skipping.", group.id)
            await db.session.rollback()
            continue

    logger.info("Ownership sync finished.")


# The resolution_reason written when a request is closed for age or for a lapsed
# window, shared by all three sweeps. Worth knowing when reading the audit
# trail: a null resolver alone does not identify an expiry, since requester
# deletion, group deletion, group unmanaging, and a conditional-access denial
# all close requests with no actor too. This wording is what tells them apart.
EXPIRED_REQUEST_REASON = "Closed because the request expired"


async def _expire_each(
    requests: Sequence[Any],
    reject: Callable[[str], Awaitable[Any]],
    label: str,
) -> None:
    """Reject each request, isolating failures so one bad row can't abort the sweep.

    The reject operations commit per request, so a failure only needs its own
    transaction rolled back. Without this, a single request that raises (e.g.
    ConflictError, when a reviewer resolves it mid-sync) aborts expiration for
    every remaining request and will do so again on the next run.

    IDs are read up front, before any rollback: `db.session.rollback()` expires
    every instance in the identity map (not just the failed one), so touching an
    attribute on one of the *other*, not-yet-processed `requests` afterward would
    force a lazy reload with no async context to run it in (`MissingGreenlet`).
    `reject` is therefore called with the id, matching the `Model | str`
    constructor every reject operation already supports.
    """
    request_ids: list[str] = [request.id for request in requests]
    for request_id in request_ids:
        try:
            await reject(request_id)
        except Exception:
            logger.exception("Failed to expire %s %s, skipping.", label, request_id)
            await db.session.rollback()


async def expire_access_requests() -> None:
    logger.info("Access request expiration started.")
    max_age_seconds = settings.max_access_request_age_seconds

    def reject(request_id: str) -> Awaitable[AccessRequest]:
        return RejectAccessRequest(
            access_request=request_id,
            rejection_reason=EXPIRED_REQUEST_REASON,
        ).execute()

    # Skipped, not short-circuited: the requested-window pass below still runs,
    # so a request whose own window has passed is closed either way. Logged so
    # sync output distinguishes "disabled" from "nothing to expire".
    if max_age_seconds is None:
        logger.info("Age-based access request expiration is disabled.")
    else:
        older_than_max = (
            await db.session.scalars(
                select(AccessRequest)
                .where(AccessRequest.status == AccessRequestStatus.PENDING)
                .where(AccessRequest.resolved_at.is_(None))
                .where(AccessRequest.created_at < datetime.now(UTC) - timedelta(seconds=max_age_seconds))
            )
        ).all()
        await _expire_each(older_than_max, reject, "access request")

    older_than_request = (
        await db.session.scalars(
            select(AccessRequest)
            .where(AccessRequest.status == AccessRequestStatus.PENDING)
            .where(AccessRequest.resolved_at.is_(None))
            .where(AccessRequest.request_ending_at < func.now())
        )
    ).all()
    await _expire_each(older_than_request, reject, "access request")

    logger.info("Access request expiration finished.")


async def expire_role_requests() -> None:
    """Close pending role requests that aged out or whose window has lapsed.

    Shares MAX_ACCESS_REQUEST_AGE_SECONDS with access requests, including its "never"
    disabled state; both are a yes/no on granting access, so they get the same fuse.
    The lapsed-window path matters here for the same reason it does for access requests:
    approving a role request past its request_ending_at would create an
    already-expired RoleGroupMap.
    """
    logger.info("Role request expiration started.")
    max_age_seconds = settings.max_access_request_age_seconds

    def reject(request_id: str) -> Awaitable[RoleRequest]:
        return RejectRoleRequest(
            role_request=request_id,
            rejection_reason=EXPIRED_REQUEST_REASON,
        ).execute()

    # Same shape as the access sweep; the requested-window pass below still runs.
    if max_age_seconds is None:
        logger.info("Age-based role request expiration is disabled.")
    else:
        older_than_max = (
            await db.session.scalars(
                select(RoleRequest)
                .where(RoleRequest.status == AccessRequestStatus.PENDING)
                .where(RoleRequest.resolved_at.is_(None))
                .where(RoleRequest.created_at < datetime.now(UTC) - timedelta(seconds=max_age_seconds))
            )
        ).all()
        await _expire_each(older_than_max, reject, "role request")

    older_than_request = (
        await db.session.scalars(
            select(RoleRequest)
            .where(RoleRequest.status == AccessRequestStatus.PENDING)
            .where(RoleRequest.resolved_at.is_(None))
            .where(RoleRequest.request_ending_at < func.now())
        )
    ).all()
    await _expire_each(older_than_request, reject, "role request")

    logger.info("Role request expiration finished.")


async def expire_group_requests() -> None:
    """Close pending group requests that aged out.

    Age cutoff only, deliberately, and this is a policy call rather than a
    claim that nothing can go wrong: a group request's payload is the group
    itself, and destroying that ask over a stale secondary field (the requested
    ownership window) loses more than it protects. Access and role requests get
    a second, lapsed-window sweep because for them the window IS the ask.

    What that leaves to the approve path: ApproveGroupRequest falls back to
    requested_ownership_ending_at when the approver supplies no resolved value,
    so approving a long-stale request could write an already-expired ownership
    row and leave the new group unowned. Repairing that belongs in the approve
    path and not in this sweep.
    See test_no_expire_group_request_with_lapsed_ownership_window.

    Uses its own cutoff because a group request's approver may need to negotiate
    a name and pick tags rather than just answer yes/no.
    """
    logger.info("Group request expiration started.")
    max_age_seconds = settings.max_group_request_age_seconds

    def reject(request_id: str) -> Awaitable[GroupRequest]:
        return RejectGroupRequest(
            group_request=request_id,
            rejection_reason=EXPIRED_REQUEST_REASON,
        ).execute()

    # Group requests have no second pass, so a disabled cutoff means this sweep
    # does nothing at all. Logged so that is visible in sync output.
    if max_age_seconds is None:
        logger.info("Age-based group request expiration is disabled.")
    else:
        older_than_max = (
            await db.session.scalars(
                select(GroupRequest)
                .where(GroupRequest.status == AccessRequestStatus.PENDING)
                .where(GroupRequest.resolved_at.is_(None))
                .where(GroupRequest.created_at < datetime.now(UTC) - timedelta(seconds=max_age_seconds))
            )
        ).all()
        await _expire_each(older_than_max, reject, "group request")

    logger.info("Group request expiration finished.")


def _grant_governed_by_access() -> ColumnElement[bool]:
    """Filter group-user rows to the grants Access governs, for a query joined to `OktaGroup`.

    That is every grant on a managed group, and ownership of an externally
    managed role, which Access manages though the role's membership is external.
    """
    return or_(
        OktaGroup.is_managed.is_(True),
        and_(
            OktaGroup.type == RoleGroup.__mapper_args__["polymorphic_identity"],
            OktaUserGroupMember.is_owner.is_(True),
        ),
    )


async def expiring_access_notifications_user() -> None:
    logger.info("Expiring access notifications for users started.")

    weekend_notif_tomorrow = False
    day = date.today() + timedelta(days=1)
    next_day = day + timedelta(days=1)
    if datetime.now().weekday() == 4:
        next_day = day + timedelta(days=3)
        weekend_notif_tomorrow = True

    db_memberships_expiring_tomorrow = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .options(joinedload(OktaUserGroupMember.active_user), joinedload(OktaUserGroupMember.active_group))
            .join(OktaUserGroupMember.active_user)
            .join(OktaUserGroupMember.active_group)
            .where(_grant_governed_by_access())
            .where(and_(OktaUserGroupMember.ended_at >= day, OktaUserGroupMember.ended_at < next_day))
            .where(OktaUserGroupMember.role_group_map_id.is_(None))
            .where(OktaUserGroupMember.should_expire.is_(False))
        )
    ).all()

    # remove OktaUserGroupMembers from the list where there's a role that grants the same access
    db_memberships_roles = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .options(joinedload(OktaUserGroupMember.active_user), joinedload(OktaUserGroupMember.active_group))
            .join(OktaUserGroupMember.active_user)
            .join(OktaUserGroupMember.active_group)
            .where(OktaUserGroupMember.role_group_map_id.is_not(None))
            .where(or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))
        )
    ).all()

    role_granted_access = {(member.user_id, member.group_id, member.is_owner) for member in db_memberships_roles}

    db_memberships_expiring_tomorrow = [
        member
        for member in db_memberships_expiring_tomorrow
        if (member.user_id, member.group_id, member.is_owner) not in role_granted_access
    ]

    grouped_tomorrow: dict[OktaUser, list[OktaUserGroupMember]] = {}
    for membership in db_memberships_expiring_tomorrow:
        grouped_tomorrow.setdefault(membership.active_user, []).append(membership)

    weekend_notif_week = False
    day = date.today() + timedelta(weeks=1)
    next_day = day + timedelta(days=1)
    if datetime.now().weekday() == 4:
        next_day = day + timedelta(days=3)
        weekend_notif_week = True

    db_memberships_expiring_next_week = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .options(joinedload(OktaUserGroupMember.active_user), joinedload(OktaUserGroupMember.active_group))
            .join(OktaUserGroupMember.active_user)
            .join(OktaUserGroupMember.active_group)
            .where(_grant_governed_by_access())
            .where(and_(OktaUserGroupMember.ended_at >= day, OktaUserGroupMember.ended_at < next_day))
            .where(OktaUserGroupMember.role_group_map_id.is_(None))
            .where(OktaUserGroupMember.should_expire.is_(False))
        )
    ).all()

    # remove OktaUserGroupMembers from the list where there's a role that grants the same access
    db_memberships_expiring_next_week = [
        member
        for member in db_memberships_expiring_next_week
        if (member.user_id, member.group_id, member.is_owner) not in role_granted_access
    ]

    grouped_next_week: dict[OktaUser, list[OktaUserGroupMember]] = {}
    for membership in db_memberships_expiring_next_week:
        grouped_next_week.setdefault(membership.active_user, []).append(membership)

    for user, memberships_tomorrow in grouped_tomorrow.items():
        # If the user has access expiring both tomorrow and in a week, only send one message
        if user in grouped_next_week:
            # Notification hooks are native async now: awaited directly on the event
            # loop, so the ORM objects they read stay on this AsyncSession without any
            # run_sync/worker-thread bridge.
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_USER,
                user=user,
                expiration_datetime=None,
                okta_user_group_members=memberships_tomorrow + grouped_next_week[user],
            )
        else:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_USER,
                user=user,
                expiration_datetime=None if weekend_notif_tomorrow else datetime.now() + timedelta(days=1),
                okta_user_group_members=memberships_tomorrow,
            )

    for user, memberships_next_week in grouped_next_week.items():
        if user not in grouped_tomorrow:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_USER,
                user=user,
                expiration_datetime=None if weekend_notif_week else datetime.now() + timedelta(weeks=1),
                okta_user_group_members=memberships_next_week,
            )

    logger.info("Expiring access notifications for users finished.")


async def expiring_access_notifications_owner() -> None:
    logger.info("Expiring access notifications for owners started.")

    day = date.today()
    next_week = day + timedelta(weeks=1)

    # Eager-load the polymorphic subclass columns (e.g. AppGroup.app_id) so reads like
    # `okta_user_group_member.group.app_id` below don't emit lazy SQL — under async
    # SQLAlchemy an unexpected lazy load raises MissingGreenlet.
    all_group_types = with_polymorphic(OktaGroup, [AppGroup, RoleGroup], flat=True)

    # Expiring groups
    db_memberships_expiring_this_week = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .options(
                joinedload(OktaUserGroupMember.active_user),
                joinedload(OktaUserGroupMember.active_group.of_type(all_group_types)),
            )
            .join(OktaUserGroupMember.active_user)
            .join(OktaUserGroupMember.active_group)
            .where(_grant_governed_by_access())
            .where(and_(OktaUserGroupMember.ended_at >= day, OktaUserGroupMember.ended_at < next_week))
            .where(OktaUserGroupMember.role_group_map_id.is_(None))
            .where(OktaUserGroupMember.should_expire.is_(False))
        )
    ).all()

    access_owners = await get_access_owners()

    # Map of group owners -> list[OktaUserGroupMember]
    owner_expiring_groups_this: defaultdict[OktaUser, list[OktaUserGroupMember]] = defaultdict(list)
    for okta_user_group_member in db_memberships_expiring_this_week:
        owners = await get_group_managers(okta_user_group_member.group_id)

        if len(owners) == 0:
            owners += (
                (await get_app_managers(okta_user_group_member.group.app_id))
                if type(okta_user_group_member.group) is AppGroup
                else []
            )

        if len(owners) == 0:
            owners = access_owners

        for owner in owners:
            if owner.id != okta_user_group_member.user_id:
                owner_expiring_groups_this[owner].append(okta_user_group_member)

    one_week = date.today() + timedelta(weeks=1)
    two_weeks = one_week + timedelta(weeks=1)

    db_memberships_expiring_next_week = (
        await db.session.scalars(
            select(OktaUserGroupMember)
            .options(
                joinedload(OktaUserGroupMember.active_user),
                joinedload(OktaUserGroupMember.active_group.of_type(all_group_types)),
            )
            .join(OktaUserGroupMember.active_user)
            .join(OktaUserGroupMember.active_group)
            .where(_grant_governed_by_access())
            .where(and_(OktaUserGroupMember.ended_at >= one_week, OktaUserGroupMember.ended_at < two_weeks))
            .where(OktaUserGroupMember.role_group_map_id.is_(None))
            .where(OktaUserGroupMember.should_expire.is_(False))
        )
    ).all()

    # Map of group owners -> list[OktaUserGroupMember]
    owner_expiring_groups_next: defaultdict[OktaUser, list[OktaUserGroupMember]] = defaultdict(list)
    for okta_user_group_member in db_memberships_expiring_next_week:
        owners = await get_group_managers(okta_user_group_member.group_id)

        if len(owners) == 0:
            owners += (
                (await get_app_managers(okta_user_group_member.group.app_id))
                if type(okta_user_group_member.group) is AppGroup
                else []
            )

        if len(owners) == 0:
            owners = access_owners

        for owner in owners:
            if owner.id != okta_user_group_member.user_id:
                owner_expiring_groups_next[owner].append(okta_user_group_member)

    for owner in owner_expiring_groups_this:
        # If the owner has members with access expiring both this week and next week, only send one message
        if owner in owner_expiring_groups_next:
            # Notification hooks are native async now: awaited directly on the event
            # loop, so the ORM objects they read stay on this AsyncSession without any
            # run_sync/worker-thread bridge.
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_OWNER,
                owner=owner,
                expiration_datetime=None,
                group_user_associations=owner_expiring_groups_this[owner] + owner_expiring_groups_next[owner],
                role_group_associations=None,
            )
        else:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_OWNER,
                owner=owner,
                expiration_datetime=datetime.now(),
                group_user_associations=owner_expiring_groups_this[owner],
                role_group_associations=None,
            )

    for owner in owner_expiring_groups_next:
        if owner not in owner_expiring_groups_this:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_OWNER,
                owner=owner,
                expiration_datetime=datetime.now() + timedelta(weeks=1),
                group_user_associations=owner_expiring_groups_next[owner],
                role_group_associations=None,
            )

    role_group_alias = aliased(RoleGroup)

    # Expiring roles
    day = date.today()
    next_week = day + timedelta(weeks=1)

    db_roles_expiring_this_week = (
        await db.session.scalars(
            select(RoleGroupMap)
            .options(
                joinedload(RoleGroupMap.active_role_group),
                joinedload(RoleGroupMap.active_group.of_type(all_group_types)),
            )
            .join(RoleGroupMap.active_role_group.of_type(role_group_alias))
            .join(RoleGroupMap.active_group)
            .where(OktaGroup.is_managed.is_(True))
            .where(and_(RoleGroupMap.ended_at >= day, RoleGroupMap.ended_at < next_week))
            .where(RoleGroupMap.should_expire.is_(False))
        )
    ).all()

    # Map of group owners -> list[RoleGroupMap]
    owner_expiring_roles_this: defaultdict[OktaUser, list[RoleGroupMap]] = defaultdict(list)
    for role_group_map in db_roles_expiring_this_week:
        owners = await get_group_managers(role_group_map.group_id)

        if len(owners) == 0:
            owners += (
                (await get_app_managers(role_group_map.group.app_id)) if type(role_group_map.group) is AppGroup else []
            )

        if len(owners) == 0:
            owners = access_owners

        for owner in owners:
            owner_expiring_roles_this[owner].append(role_group_map)

    one_week = date.today() + timedelta(weeks=1)
    two_weeks = one_week + timedelta(weeks=1)

    db_roles_expiring_next_week = (
        await db.session.scalars(
            select(RoleGroupMap)
            .options(
                joinedload(RoleGroupMap.active_role_group),
                joinedload(RoleGroupMap.active_group.of_type(all_group_types)),
            )
            .join(RoleGroupMap.active_role_group.of_type(role_group_alias))
            .join(RoleGroupMap.active_group)
            .where(OktaGroup.is_managed.is_(True))
            .where(and_(RoleGroupMap.ended_at >= one_week, RoleGroupMap.ended_at < two_weeks))
            .where(RoleGroupMap.should_expire.is_(False))
        )
    ).all()

    # Map of group owners -> list[RoleGroupMap]
    owner_expiring_roles_next: defaultdict[OktaUser, list[RoleGroupMap]] = defaultdict(list)
    for role_group_map in db_roles_expiring_next_week:
        owners = await get_group_managers(role_group_map.group_id)

        if len(owners) == 0:
            owners += (
                (await get_app_managers(role_group_map.group.app_id)) if type(role_group_map.group) is AppGroup else []
            )

        if len(owners) == 0:
            owners = access_owners

        for owner in owners:
            owner_expiring_roles_next[owner].append(role_group_map)

    for owner in owner_expiring_roles_this:
        # If the owner has members with access expiring both this week and next week, only send one message
        if owner in owner_expiring_roles_next:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_OWNER,
                owner=owner,
                expiration_datetime=None,
                group_user_associations=None,
                role_group_associations=owner_expiring_roles_this[owner] + owner_expiring_roles_next[owner],
            )
        else:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_OWNER,
                owner=owner,
                expiration_datetime=datetime.now(),
                group_user_associations=None,
                role_group_associations=owner_expiring_roles_this[owner],
            )

    for owner in owner_expiring_roles_next:
        if owner not in owner_expiring_roles_this:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_OWNER,
                owner=owner,
                expiration_datetime=datetime.now() + timedelta(weeks=1),
                group_user_associations=None,
                role_group_associations=owner_expiring_roles_next[owner],
            )

    logger.info("Expiring access notifications for owners finished.")


async def expiring_access_notifications_role_owner() -> None:
    logger.info("Expiring access notifications for role owners started.")

    access_owners = await get_access_owners()

    all_group_types = with_polymorphic(OktaGroup, [AppGroup, RoleGroup], flat=True)
    role_group_alias = aliased(RoleGroup)

    weekend_notif_tomorrow = False
    day = date.today() + timedelta(days=1)
    next_day = day + timedelta(days=1)
    if datetime.now().weekday() == 4:
        next_day = day + timedelta(days=3)
        weekend_notif_tomorrow = True

    db_roles_expiring_tomorrow = (
        await db.session.scalars(
            select(RoleGroupMap)
            .options(
                joinedload(RoleGroupMap.active_role_group),
                joinedload(RoleGroupMap.active_group.of_type(all_group_types)),
            )
            .join(RoleGroupMap.active_role_group.of_type(role_group_alias))
            .join(RoleGroupMap.active_group)
            .where(OktaGroup.is_managed.is_(True))
            .where(and_(RoleGroupMap.ended_at >= day, RoleGroupMap.ended_at < next_day))
            .where(RoleGroupMap.should_expire.is_(False))
        )
    ).all()

    # Map of role owners -> list[RoleGroupMap]
    role_owner_expiring_roles_tomorrow: defaultdict[OktaUser, list[RoleGroupMap]] = defaultdict(list)
    for role_group_map in db_roles_expiring_tomorrow:
        owners = await get_group_managers(role_group_map.role_group.id)

        if len(owners) == 0:
            owners = access_owners

        for owner in owners:
            role_owner_expiring_roles_tomorrow[owner].append(role_group_map)

    weekend_notif_week = False
    day = date.today() + timedelta(weeks=1)
    next_day = day + timedelta(days=1)
    if datetime.now().weekday() == 4:
        next_day = day + timedelta(days=3)
        weekend_notif_week = True

    db_roles_expiring_next_week = (
        await db.session.scalars(
            select(RoleGroupMap)
            .options(
                joinedload(RoleGroupMap.active_role_group),
                joinedload(RoleGroupMap.active_group.of_type(all_group_types)),
            )
            .join(RoleGroupMap.active_role_group.of_type(role_group_alias))
            .join(RoleGroupMap.active_group)
            .where(OktaGroup.is_managed.is_(True))
            .where(and_(RoleGroupMap.ended_at >= day, RoleGroupMap.ended_at < next_day))
            .where(RoleGroupMap.should_expire.is_(False))
        )
    ).all()

    # Map of role owners -> list[RoleGroupMap]
    role_owner_expiring_roles_next: defaultdict[OktaUser, list[RoleGroupMap]] = defaultdict(list)
    for role_group_map in db_roles_expiring_next_week:
        owners = await get_group_managers(role_group_map.role_group.id)

        if len(owners) == 0:
            owners = access_owners

        for owner in owners:
            role_owner_expiring_roles_next[owner].append(role_group_map)

    for owner in role_owner_expiring_roles_tomorrow:
        # If the role owner has roles they own with access expiring both this week and next week, only send one message
        if owner in role_owner_expiring_roles_next:
            # Notification hooks are native async now: awaited directly on the event
            # loop, so the ORM objects they read stay on this AsyncSession without any
            # run_sync/worker-thread bridge.
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_ROLE_OWNER,
                owner=owner,
                roles=role_owner_expiring_roles_tomorrow[owner] + role_owner_expiring_roles_next[owner],
                expiration_datetime=None,
            )
        else:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_ROLE_OWNER,
                owner=owner,
                roles=role_owner_expiring_roles_tomorrow[owner],
                expiration_datetime=None if weekend_notif_tomorrow else datetime.now() + timedelta(days=1),
            )

    for owner in role_owner_expiring_roles_next:
        if owner not in role_owner_expiring_roles_tomorrow:
            await send_notification(
                NotificationHook.ACCESS_EXPIRING_ROLE_OWNER,
                owner=owner,
                roles=role_owner_expiring_roles_next[owner],
                expiration_datetime=None if weekend_notif_week else datetime.now() + timedelta(weeks=1),
            )

    logger.info("Expiring access notifications for role owners finished.")
