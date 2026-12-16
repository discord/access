from collections.abc import Sequence

from sqlalchemy import inspect, select
from sqlalchemy.orm import (
    selectin_polymorphic,
    selectinload,
)

from api.extensions import db
from api.models import AppGroup, OktaGroup, OktaGroupTagMap, RoleGroup, Tag
from api.models.tag import coalesce_constraints, constraint_source_clause, effective_constraint
from api.routers._eager import effective_constraint_options


class CheckForReason:
    def __init__(
        self,
        group: OktaGroup | str,
        reason: str | None,
        members_to_add: Sequence[str | OktaGroup] | None = None,
        owners_to_add: Sequence[str | OktaGroup] | None = None,
    ):
        # `members_to_add` / `owners_to_add` are id lists: OktaUser ids for the
        # direct group path (execute_for_group), or the group ids a role is
        # added to for the role path (execute_for_role). An unsaved group, as
        # prepared by `prospective_group`, can stand in for a group not created
        # yet: as `group` on the direct path, or in the lists on the role path.
        self.group_id = group if isinstance(group, str) else group.id
        self.prospective = group if isinstance(group, OktaGroup) and _unsaved(group) else None

        self.reason = reason

        self.members_to_add = members_to_add or []
        self.owners_to_add = owners_to_add or []

    @staticmethod
    def invalid_reason(reason: str | None) -> bool:
        return reason is None or reason.strip() == ""

    async def execute_for_group(self) -> tuple[bool, str]:
        group = (
            self.prospective
            or (
                await db.session.scalars(
                    select(OktaGroup)
                    .options(
                        selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]),
                        *effective_constraint_options(),
                    )
                    .where(OktaGroup.deleted_at.is_(None))
                    .where(OktaGroup.id == self.group_id)
                )
            ).first()
        )
        assert group is not None

        if self.invalid_reason(self.reason):
            if len(self.owners_to_add) > 0:
                key = Tag.REQUIRE_OWNER_REASON_CONSTRAINT_KEY
                if group.is_managed and effective_constraint(key, group) is True:
                    clause = constraint_source_clause(key, group)
                    return False, f"Reason for adding owners to {group.name} group is required {clause}"
            if len(self.members_to_add) > 0:
                key = Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY
                if group.is_managed and effective_constraint(key, group) is True:
                    clause = constraint_source_clause(key, group)
                    return False, f"Reason for adding members to {group.name} group is required {clause}"
        return True, ""

    async def execute_for_role(self) -> tuple[bool, str]:
        group = (
            await db.session.scalars(
                select(OktaGroup)
                .options(
                    selectin_polymorphic(OktaGroup, [AppGroup, RoleGroup]),
                    *effective_constraint_options(),
                )
                .where(OktaGroup.deleted_at.is_(None))
                .where(OktaGroup.id == self.group_id)
            )
        ).first()

        if type(group) is not RoleGroup:
            return True, ""

        if self.invalid_reason(self.reason):
            if len(self.members_to_add) > 0:
                new_member_groups = await _target_groups(self.members_to_add)
                for member_group in new_member_groups:
                    require_member_reason = coalesce_constraints(
                        constraint_key=Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY,
                        tags=[tag_map.active_tag for tag_map in member_group.active_group_tags],
                    )
                    if require_member_reason is True:
                        return (
                            False,
                            f"Reason for adding role {group.name} as members "
                            + f"to {member_group.name} group is required due to group tags",
                        )

            if len(self.owners_to_add) > 0:
                new_owner_groups = await _target_groups(self.owners_to_add)
                for owner_group in new_owner_groups:
                    require_owner_reason = coalesce_constraints(
                        constraint_key=Tag.REQUIRE_OWNER_REASON_CONSTRAINT_KEY,
                        tags=[tag_map.active_tag for tag_map in owner_group.active_group_tags],
                    )
                    if require_owner_reason is True:
                        return (
                            False,
                            f"Reason for adding role {group.name} as owners "
                            + f"to {owner_group.name} group is required due to group tags",
                        )
        return True, ""


def _unsaved(group: OktaGroup) -> bool:
    """Whether `group` has not been added to the database."""
    return inspect(group).transient


async def _target_groups(groups: Sequence[str | OktaGroup]) -> list[OktaGroup]:
    """The managed groups a role is being added to: unsaved ones as given, the rest loaded with their tags."""
    ids = [g for g in groups if isinstance(g, str)]
    loaded = (
        (
            await db.session.scalars(
                select(OktaGroup)
                .options(selectinload(OktaGroup.active_group_tags).joinedload(OktaGroupTagMap.active_tag))
                .where(OktaGroup.is_managed.is_(True))
                .where(OktaGroup.id.in_(ids))
                .where(OktaGroup.deleted_at.is_(None))
            )
        ).all()
        if ids
        else []
    )
    return list(loaded) + [g for g in groups if isinstance(g, OktaGroup)]
