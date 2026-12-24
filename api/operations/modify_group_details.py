import logging

from sqlalchemy import func, select
from sqlalchemy.orm import with_polymorphic

from api.context import get_request_context
from api.extensions import db
from api.models import App, AppGroup, OktaGroup, OktaUser, RoleGroup
from api.operations._lifecycle_fan_out import defer_or_invoke_lifecycle_hook
from api.plugins.app_group_lifecycle import AppGroupLifecycleHook
from api.schemas import AuditLogSchema, EventType
from api.services import okta


class ModifyGroupDetails:
    """Update a group's name and/or description, sync to Okta, and fire lifecycle hooks."""

    def __init__(
        self,
        *,
        group: OktaGroup,
        name: str | None = None,
        description: str | None = None,
        current_user_id: str | None = None,
        validate_app_group_prefix: bool = True,
        name_prefix_app_id: str | None = None,
        fire_lifecycle_hook: bool = True,
        commit_db_changes: bool = True,
    ):
        self.group = group
        self.name = name
        self.description = description
        self.current_user_id = current_user_id
        # Renaming an app group must keep the "App-{app name}-" prefix, except
        # when the rename is part of a group type conversion: converting away
        # from an app group legitimately drops the prefix (ModifyGroupType
        # requires it gone before it will convert).
        self.validate_app_group_prefix = validate_app_group_prefix
        # The app whose prefix a renamed app group must carry. Defaults to the group's own app;
        # a caller about to move the group to another app passes that one.
        self.name_prefix_app_id = name_prefix_app_id
        # Callers that also modify plugin config in the same request (put_group)
        # set this False so a single group_updated fire covers both changes rather
        # than reconciling twice. Defaults to True, so a standalone edit notifies.
        self.fire_lifecycle_hook = fire_lifecycle_hook
        # Callers running *inside* an app-group-lifecycle hook set this False: a commit
        # there would release any advisory lock the hook holds (Postgres advisory locks
        # are transaction-scoped) and publish the surrounding operation's in-flight work
        # -- ModifyGroupType fires group_deleted before deleting the app_group row. The
        # host commits after the hook returns. Defaults to True, so every other caller
        # commits its own work.
        self.commit_db_changes = commit_db_changes

    async def execute(self) -> OktaGroup:
        old_name = self.group.name
        old_description = self.group.description or ""

        # Do not allow non-deleted groups with the same name (case-insensitive)
        if self.name is not None and old_name.lower() != self.name.lower():
            existing_group = (
                await db.session.scalars(
                    select(with_polymorphic(OktaGroup, [AppGroup, RoleGroup]))
                    .where(func.lower(OktaGroup.name) == func.lower(self.name))
                    .where(OktaGroup.deleted_at.is_(None))
                )
            ).first()
            if existing_group is not None:
                raise ValueError("Group already exists with the same name")

        # Enforce the "App-{app name}-" prefix on app group renames. Unchanged
        # names are tolerated so description-only edits of legacy non-conforming
        # groups keep working.
        if (
            self.validate_app_group_prefix
            and self.name is not None
            and self.name != old_name
            and type(self.group) is AppGroup
        ):
            app_id = self.name_prefix_app_id or self.group.app_id
            app = (
                await db.session.scalars(select(App).where(App.id == app_id).where(App.deleted_at.is_(None)))
            ).first()
            if app is None:
                raise ValueError("App for AppGroup does not exist")
            app_group_name_prefix = (
                f"{AppGroup.APP_GROUP_NAME_PREFIX}{app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"
            )
            if not self.name.startswith(app_group_name_prefix):
                raise ValueError(
                    f'App Group name "{self.name}" should be prefixed with App name. For example: "{app_group_name_prefix}"'
                )

        if self.name is not None:
            self.group.name = self.name
        if self.description is not None:
            self.group.description = self.description or ""

        if self.group.deleted_at is None:
            await okta.update_group(self.group.id, self.group.name, self.group.description)
        if self.commit_db_changes:
            await db.session.commit()

        # Fire group_updated hook if name or description changed
        if self.fire_lifecycle_hook and (old_name != self.group.name or old_description != self.group.description):
            await defer_or_invoke_lifecycle_hook(
                AppGroupLifecycleHook.GROUP_UPDATED,
                group=self.group,
                old_name=old_name,
                old_description=old_description,
            )

        # Audit logging, only if group name changed
        if old_name.lower() != self.group.name.lower():
            _ctx = get_request_context()
            email = (
                getattr(await db.session.get(OktaUser, self.current_user_id), "email", None)
                if self.current_user_id is not None
                else None
            )
            logging.getLogger("access.audit").info(
                AuditLogSchema().dumps(
                    {
                        "event_type": EventType.group_modify_name,
                        "user_agent": _ctx.user_agent if _ctx else None,
                        "ip": _ctx.ip if _ctx else None,
                        "current_user_id": self.current_user_id,
                        "current_user_email": email,
                        "group": self.group,
                        "old_group_name": old_name,
                    }
                )
            )

        return self.group
