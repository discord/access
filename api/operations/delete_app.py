import logging

from sqlalchemy import func, or_, select, update

from api.context import get_request_context
from api.exceptions import ConflictError
from api.extensions import db
from api.models import AccessRequestStatus, App, AppGroup, AppTagMap, GroupRequest, OktaUser
from api.operations._deletion_requests import lock_active_target
from api.operations.delete_group import DeleteGroup
from api.operations.reject_deletion_request import (
    reject_pending_deletion_requests,
    snapshot_pending_deletion_requests,
)
from api.operations.reject_group_request import RejectGroupRequest
from api.schemas import AuditLogSchema, EventType


class DeleteApp:
    def __init__(self, *, app: App | str, current_user_id: str | None = None, deletion_request_id: str | None = None):
        self.app_id = app if isinstance(app, str) else app.id
        # The deletion request this delete carries out, which its approval resolves.
        self.deletion_request_id = deletion_request_id
        self.current_user_id = current_user_id

    async def execute(self) -> None:
        app = (
            await db.session.scalars(select(App).where(App.deleted_at.is_(None)).where(App.id == self.app_id))
        ).first()
        assert app is not None

        current_user_id = getattr(
            (
                await db.session.scalars(
                    select(OktaUser).where(OktaUser.deleted_at.is_(None)).where(OktaUser.id == self.current_user_id)
                )
            ).first(),
            "id",
            None,
        )

        # Prevent access app deletion
        if app.name == App.ACCESS_APP_RESERVED_NAME:
            raise ValueError("The Access Application cannot be deleted")

        # Capture assigned reviewers before deleting changes ownership; see `snapshot_assigned_reviewers`.
        deleted_app_id = app.id
        deletion_reviewers = await snapshot_pending_deletion_requests(app_id=deleted_app_id)

        # Audit logging
        email = None
        if current_user_id is not None:
            email = getattr(await db.session.get(OktaUser, current_user_id), "email", None)

        _ctx = get_request_context()

        logging.getLogger("access.audit").info(
            AuditLogSchema().dumps(
                {
                    "event_type": EventType.app_delete,
                    "user_agent": _ctx.user_agent if _ctx else None,
                    "ip": _ctx.ip if _ctx else None,
                    "current_user_id": current_user_id,
                    "current_user_email": email,
                    "app": app,
                }
            )
        )

        app.deleted_at = func.now()
        await db.session.commit()

        # Reject all pending requests for a new group in this app. This runs before the app's
        # groups are deleted: RejectGroupRequest authorizes an app owner, and picks the app owners
        # its notification goes to, through the app's live owner group. Once that group is gone it
        # skips an app owner's rejection without raising.
        obsolete_group_requests = (
            await db.session.scalars(
                select(GroupRequest)
                .where(GroupRequest.requested_app_id == deleted_app_id)
                .where(GroupRequest.status == AccessRequestStatus.PENDING)
                .where(GroupRequest.resolved_at.is_(None))
            )
        ).all()
        for obsolete_group_request in obsolete_group_requests:
            try:
                await RejectGroupRequest(
                    group_request=obsolete_group_request,
                    rejection_reason="Closed because the requested app was deleted",
                    current_user_id=current_user_id,
                ).execute()
            except ConflictError:
                # Resolved since it was listed, so there is nothing left to close. The app's
                # deletion is already committed, so its groups must still be deleted below.
                continue

        # Delete all associated Okta App Groups and end their membership. The
        # owners group goes last: its owners are the app owners, whom requests
        # on the other groups are assigned to, and each DeleteGroup captures
        # its requests' assigned reviewers before deleting.
        app_groups = (
            await db.session.scalars(
                select(AppGroup)
                .where(AppGroup.deleted_at.is_(None))
                .where(AppGroup.app_id == app.id)
                .order_by(AppGroup.is_owner)
            )
        ).all()
        app_group_ids = [ag.id for ag in app_groups]
        for app_group_id in app_group_ids:
            # An approved request to delete the group may have deleted it since it was listed.
            if not await lock_active_target(group_id=app_group_id):
                continue
            await DeleteGroup(group=app_group_id, current_user_id=current_user_id).execute()

        # End all tag mappings for this app (OktaGroupTagMaps are ended by the DeleteGroup operation above)
        await db.session.execute(
            update(AppTagMap)
            .where(AppTagMap.app_id == deleted_app_id)
            .where(
                or_(
                    AppTagMap.ended_at.is_(None),
                    AppTagMap.ended_at > func.now(),
                )
            )
            .values({AppTagMap.ended_at: func.now()})
            .execution_options(synchronize_session="fetch")
        )
        await db.session.commit()

        # Any other request to delete this app can no longer be carried out.
        await reject_pending_deletion_requests(
            app_id=deleted_app_id,
            reason="Closed because the app was deleted",
            closed_by_user_id=current_user_id,
            except_id=self.deletion_request_id,
            assigned_reviewers=deletion_reviewers,
        )
