"""Check grants on a group before it is created."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import set_committed_value

from api.extensions import db
from api.models import AppTagMap, OktaGroup, OktaGroupTagMap, RoleGroup, Tag


async def prospective_group(group: OktaGroup, *, tag_ids: Sequence[str], app_id: str | None) -> OktaGroup:
    """Prepare an unsaved group so `CheckForSelfAdd` and `CheckForReason` can check grants on it.

    A new group carries the tags it is created with and, for an app group, its
    app's tags; nothing reaches it from other groups yet. The group is never
    added to the session.

    Args:
        group: An unsaved `OktaGroup`, `AppGroup`, or `RoleGroup`.
        tag_ids: The tags it will be created with.
        app_id: Its app, for an app group.

    Returns:
        `group`, managed and carrying those tags.
    """
    tags: list[Tag] = []
    if tag_ids:
        tags.extend(
            (await db.session.scalars(select(Tag).where(Tag.id.in_(tag_ids)).where(Tag.deleted_at.is_(None)))).all()
        )
    if app_id is not None:
        app_tag_maps = (
            await db.session.scalars(
                select(AppTagMap)
                .options(joinedload(AppTagMap.active_tag))
                .where(AppTagMap.app_id == app_id)
                .where(or_(AppTagMap.ended_at.is_(None), AppTagMap.ended_at > func.now()))
            )
        ).all()
        tags.extend(m.active_tag for m in app_tag_maps if m.active_tag is not None)

    tag_maps = []
    for tag in tags:
        tag_map = OktaGroupTagMap(tag_id=tag.id)
        set_committed_value(tag_map, "active_tag", tag)
        tag_maps.append(tag_map)
    group.is_managed = True
    set_committed_value(group, "active_group_tags", tag_maps)
    if isinstance(group, RoleGroup):
        set_committed_value(group, "active_role_associated_group_member_mappings", [])
        set_committed_value(group, "active_role_associated_group_owner_mappings", [])
    return group
