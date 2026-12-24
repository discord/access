import logging

from sqlalchemy import select

from api.context import get_request_context
from api.exceptions import InvalidRequestError
from api.extensions import db
from api.models import App, AppGroup, OktaUser
from api.operations._app_tag_inheritance import inherit_app_tags
from api.schemas import AuditLogSchema, EventType


class ModifyGroupApp:
    """Move an app group to a different app.

    The group stops inheriting its current app's tags and inherits the new app's, whose time
    limits shorten access already granted on the group. The move and its tag changes commit
    together. Moving a group to the app it already belongs to does nothing.

    The group's name isn't checked or changed here; a caller that also renames the group passes
    the new app to `ModifyGroupDetails` as `name_prefix_app_id`.

    Args:
        group: The app group to move, or its id.
        app: The app to move it to, or its id.
        current_user_id: The user moving the group, for the audit log.
    """

    def __init__(self, *, group: AppGroup | str, app: App | str, current_user_id: str | None):
        self.group_id = group if isinstance(group, str) else group.id
        self.app_id = app if isinstance(app, str) else app.id
        self.current_user_id = current_user_id

    async def execute(self) -> AppGroup:
        """Move the group and log the move.

        Returns:
            The group. Its `app` relationship, if already loaded, still holds the previous app
            until the group is reloaded.

        Raises:
            InvalidRequestError: The group is an app's owners group, or the app doesn't exist.
        """
        group = (
            await db.session.scalars(
                select(AppGroup).where(AppGroup.deleted_at.is_(None)).where(AppGroup.id == self.group_id)
            )
        ).first()
        assert group is not None

        # Membership in an owners group confers ownership of its app, so it can't change apps.
        if group.is_owner:
            raise InvalidRequestError("Owner app groups cannot be moved to a different app")

        new_app = (
            await db.session.scalars(select(App).where(App.deleted_at.is_(None)).where(App.id == self.app_id))
        ).first()
        if new_app is None:
            raise InvalidRequestError("App for AppGroup does not exist")

        if group.app_id == new_app.id:
            return group

        old_app = await db.session.get(App, group.app_id)
        actor = (
            await db.session.scalars(
                select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == self.current_user_id)
            )
        ).first()

        group.app_id = new_app.id
        # Commits the new app_id along with the tag changes.
        await inherit_app_tags(group.id, new_app.id)

        _ctx = get_request_context()
        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.group_modify_app,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": actor.id if actor is not None else None,
                    "current_user_email": actor.email if actor is not None else None,
                    # Built by hand because `group.app` may still hold the previous app.
                    "group": {
                        "id": group.id,
                        "name": group.name,
                        "type": group.type,
                        "app": new_app,
                        "plugin_data": group.plugin_data,
                    },
                    "old_app": old_app,
                }
            )
        )

        return group
