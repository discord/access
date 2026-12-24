from sqlalchemy import func, or_, select

from api.extensions import db
from api.models import AppTagMap, OktaGroupTagMap
from api.operations.modify_groups_time_limit import ModifyGroupsTimeLimit


async def _diff_app_tags(group_id: str, app_id: str) -> tuple[list[OktaGroupTagMap], list[AppTagMap]]:
    """The group's app-inherited tag maps the app no longer carries, and the app's tag maps it lacks."""
    app_tag_maps = (
        await db.session.scalars(
            select(AppTagMap)
            .where(AppTagMap.app_id == app_id)
            .where(or_(AppTagMap.ended_at.is_(None), AppTagMap.ended_at > func.now()))
        )
    ).all()
    inherited_tag_maps = (
        await db.session.scalars(
            select(OktaGroupTagMap)
            .where(OktaGroupTagMap.group_id == group_id)
            .where(OktaGroupTagMap.app_tag_map_id.is_not(None))
            .where(or_(OktaGroupTagMap.ended_at.is_(None), OktaGroupTagMap.ended_at > func.now()))
        )
    ).all()

    app_tag_map_ids = {m.id for m in app_tag_maps}
    stale = [m for m in inherited_tag_maps if m.app_tag_map_id not in app_tag_map_ids]
    already_inherited = {m.app_tag_map_id for m in inherited_tag_maps}
    added = [m for m in app_tag_maps if m.id not in already_inherited]
    return stale, added


async def app_tags_lost_on_move(group_id: str, app_id: str) -> set[str]:
    """Find the tags an app group would stop inheriting if it moved to another app.

    A tag both apps carry is not lost: moving re-inherits it from the new app.

    Args:
        group_id: The app group being moved.
        app_id: The app it would move to.

    Returns:
        The ids of the tags the group inherits now that the new app does not carry.
    """
    stale, added = await _diff_app_tags(group_id, app_id)
    return {m.tag_id for m in stale} - {m.tag_id for m in added}


async def inherit_app_tags(group_id: str, app_id: str, *, dry_run: bool = False) -> bool:
    """Make an app group's app-inherited tags match its app's active tags.

    Ends the group's app-inherited tag maps that the app no longer carries, adds a map for
    each app tag the group is missing, and applies the added tags' time limits to access
    already granted on the group. Group-level tag maps are left alone. Unless `dry_run` is
    set, commits the tag maps and the shortened access together, so a failure part way
    leaves the group's tags drifted, and a rerun repairs it, rather than inheriting a tag
    whose time limit was never applied.

    Args:
        group_id: The app group to update.
        app_id: The app the group belongs to.
        dry_run: Report whether the tags differ without writing.

    Returns:
        True if the group's app-inherited tags differed from its app's.
    """
    stale, added = await _diff_app_tags(group_id, app_id)
    if dry_run:
        return bool(stale or added)

    for tag_map in stale:
        tag_map.ended_at = func.now()
    for app_tag_map in added:
        db.session.add(OktaGroupTagMap(tag_id=app_tag_map.tag_id, group_id=group_id, app_tag_map_id=app_tag_map.id))
    if added:
        await ModifyGroupsTimeLimit(groups=[group_id], tags=[m.tag_id for m in added]).execute()
    # ModifyGroupsTimeLimit commits when it applies limits but returns early for an
    # unmanaged group, so commit here as well.
    await db.session.commit()
    return bool(stale or added)
