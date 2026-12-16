"""App requests router.

Any user or service principal may request an app; only Access admins approve
one. Reads are open to every authenticated user.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi_pagination.ext.sqlalchemy import apaginate
from sqlalchemy import String, cast, false, func, or_, select
from sqlalchemy.orm import aliased, joinedload

from api.auth.dependencies import CurrentRequester, CurrentUserId
from api.auth.permissions import is_access_admin
from api.database import DbSession
from api.models import AccessRequestStatus, AppRequest, OktaUser, ServicePrincipal
from api.models.request_reviewers import is_assigned_reviewer
from api.operations import ApproveAppRequest, CreateAppRequest, RejectAppRequest
from api.operations._ending_at import KEEP, Keep
from api.pagination import Page, validated
from api.plugins.app_group_lifecycle import (
    AppGroupLifecyclePluginFilteringError,
    raise_http_for_plugin_filtering_error,
)
from api.routers._eager import service_principal_options
from api.routers._fan_out import defer_fan_out
from api.routers._named_principals import attach_named_principals
from api.routers._requests import filter_by_requester, join_requester_for_search, withdraw_prior_requests
from api.routers._reviewers import request_reviewers_response
from api.schemas import RequestReviewers
from api.schemas.app_requests import (
    AppRequestDetail,
    CreateAppRequestBody,
    ResolveAppRequestBody,
    SearchAppRequestQuery,
)

router = APIRouter(prefix="/api/app-requests", tags=["app-requests"], dependencies=[Depends(defer_fan_out)])


def _load_options() -> tuple:
    """Eager-load the requester and resolver, user or service principal, that `AppRequestDetail` serializes."""
    return (
        joinedload(AppRequest.requester),
        joinedload(AppRequest.requester_service_principal).options(*service_principal_options()),
        joinedload(AppRequest.resolver),
        joinedload(AppRequest.resolver_service_principal).options(*service_principal_options()),
    )


async def _attach_named_principals(db: DbSession, details: Sequence[AppRequestDetail]) -> None:
    """Fill each detail's `named_users` / `named_roles` from its owners group and initial app groups."""
    await attach_named_principals(
        db,
        details,
        lambda d: [*d.requested_owners_group.user_ids, *(u for g in d.requested_app_groups for u in g.grants.user_ids)],
        lambda d: [*d.requested_owners_group.role_ids, *(r for g in d.requested_app_groups for r in g.grants.role_ids)],
    )


async def _load(db: DbSession, app_request_id: str) -> AppRequest | None:
    """Load an app request with what its detail serializes."""
    return (
        await db.scalars(select(AppRequest).options(*_load_options()).where(AppRequest.id == app_request_id))
    ).first()


async def _detail(db: DbSession, app_request_id: str) -> AppRequestDetail:
    """Serialize an app request as committed, with the users and roles it names."""
    db.expire_all()
    app_request = await _load(db, app_request_id)
    assert app_request is not None
    detail = AppRequestDetail.model_validate(app_request, from_attributes=True)
    await _attach_named_principals(db, [detail])
    return detail


@router.get("", name="app_requests")
async def list_app_requests(
    db: DbSession,
    current_user_id: CurrentUserId,
    q_args: Annotated[SearchAppRequestQuery, Query()],
) -> Page[AppRequestDetail]:
    stmt = select(AppRequest).options(*_load_options()).order_by(AppRequest.created_at.desc())

    if q_args.status:
        stmt = stmt.where(AppRequest.status == q_args.status)

    if q_args.requester_user_id:
        stmt = filter_by_requester(stmt, AppRequest, q_args.requester_user_id, current_user_id)

    if q_args.assignee_user_id:
        # Requests whose assigned reviewers include the assignee.
        assignee_user_id = current_user_id if q_args.assignee_user_id == "@me" else q_args.assignee_user_id
        assignee = (
            await db.scalars(
                select(OktaUser).where(or_(OktaUser.id == assignee_user_id, OktaUser.email.ilike(assignee_user_id)))
            )
        ).first()
        if assignee is not None:
            stmt = stmt.where(is_assigned_reviewer(AppRequest, assignee.id))
        else:
            stmt = stmt.where(false())

    if q_args.resolver_user_id:
        resolver_user_id = current_user_id if q_args.resolver_user_id == "@me" else q_args.resolver_user_id
        resolver_alias = aliased(OktaUser)
        stmt = stmt.outerjoin(AppRequest.resolver.of_type(resolver_alias)).where(
            or_(AppRequest.resolver_user_id == resolver_user_id, resolver_alias.email.ilike(resolver_user_id))
        )

    if q_args.q:
        like = f"%{q_args.q}%"
        stmt, requester_clauses = join_requester_for_search(stmt, AppRequest, like)
        stmt = stmt.where(
            or_(
                AppRequest.id.like(f"{q_args.q}%"),
                cast(AppRequest.status, String).ilike(like),
                AppRequest.requested_app_name.ilike(like),
                AppRequest.requested_app_description.ilike(like),
                *requester_clauses,
            )
        )

    page = await apaginate(db, stmt, transformer=validated(AppRequestDetail))
    await _attach_named_principals(db, page.items)
    return page


async def read_app_request(db: DbSession, app_request_id: str) -> AppRequestDetail:
    """Return an app request as `GET /api/app-requests/{id}` serializes it.

    Shared by that route and the MCP `get_app_request` tool.

    Args:
        db: The session.
        app_request_id: The app request's id.

    Returns:
        The request, with the users and roles it names.

    Raises:
        HTTPException: 404 when no app request has that id.
    """
    if await _load(db, app_request_id) is None:
        raise HTTPException(404, "Not Found")
    return await _detail(db, app_request_id)


@router.get("/{app_request_id}", name="app_request_by_id")
async def get_app_request(app_request_id: str, db: DbSession, current_user_id: CurrentUserId) -> AppRequestDetail:
    return await read_app_request(db, app_request_id)


@router.get("/{app_request_id}/reviewers", name="app_request_reviewers")
async def get_app_request_reviewers(
    app_request_id: str, db: DbSession, current_user_id: CurrentUserId
) -> RequestReviewers:
    """Eligible reviewers of an app request by owner level, nearest first; the first level is assigned."""
    request = await db.get(AppRequest, app_request_id)
    if request is None:
        raise HTTPException(404, "Not Found")
    return await request_reviewers_response(request)


def _ending_at_choice(body: ResolveAppRequestBody, field: str) -> datetime | None | Keep:
    """The approver's end date from `body`: a date, None when sent as null (indefinite), or `KEEP` when omitted."""
    return getattr(body, field) if field in body.model_fields_set else KEEP


async def submit_app_request(
    db: DbSession, requester: OktaUser | ServicePrincipal, body: CreateAppRequestBody
) -> AppRequestDetail:
    """File an app request, replacing the requester's pending request for the same app name.

    Shared by `POST /api/app-requests` and the MCP `create_app_request` tool. Conditional
    access may resolve the request before this returns, so check its `status`.

    Args:
        db: The session.
        requester: The active user or service principal filing the request.
        body: What to request.

    Returns:
        The new request, with the users and roles it names.

    Raises:
        AccessException: When the request fails validation.
        HTTPException: 400 for invalid lifecycle plugin config or an unknown plugin id, 500
            for a misconfigured plugin.
    """
    # Validate before replacing anything, so a bad retry leaves the pending request alone.
    create = CreateAppRequest(
        requester=requester,
        requested_app_name=body.requested_app_name,
        requested_app_description=body.requested_app_description,
        requested_app_tags=body.requested_app_tags,
        requested_owners_group=body.requested_owners_group,
        requested_app_groups=body.requested_app_groups,
        requested_ownership_ending_at=body.requested_ownership_ending_at,
        requested_membership_ending_at=body.requested_membership_ending_at,
        requested_app_group_lifecycle_plugin=body.requested_app_group_lifecycle_plugin,
        requested_plugin_data=body.requested_plugin_data,
        request_reason=body.request_reason or "",
        access_reason=body.access_reason or "",
    )
    # An unknown plugin id is bad input (400); a misconfigured plugin is a server error (500).
    try:
        await create.validate()
    except AppGroupLifecyclePluginFilteringError as e:
        raise_http_for_plugin_filtering_error(e)

    # A retry replaces the requester's pending request for the same app name.
    await withdraw_prior_requests(
        db,
        AppRequest,
        requester,
        [func.lower(AppRequest.requested_app_name) == func.lower(body.requested_app_name)],
        lambda prior: RejectAppRequest(
            app_request=prior,
            rejection_reason="Closed due to duplicate app request creation",
            notify_requester=False,
            current_user_id=requester.id,
        ).execute(),
    )

    try:
        app_request = await create.execute()
    except AppGroupLifecyclePluginFilteringError as e:
        raise_http_for_plugin_filtering_error(e)
    return await _detail(db, app_request.id)


@router.post("", name="app_requests_create", status_code=201)
async def post_app_request(
    body: CreateAppRequestBody,
    db: DbSession,
    requester: CurrentRequester,
) -> AppRequestDetail:
    return await submit_app_request(db, requester, body)


@router.put("/{app_request_id}", name="app_request_by_id_put")
async def put_app_request(
    app_request_id: str,
    body: ResolveAppRequestBody,
    db: DbSession,
    current_user_id: CurrentUserId,
) -> AppRequestDetail:
    app_request = await _load(db, app_request_id)
    if app_request is None:
        raise HTTPException(404, "Not Found")

    # The requester may withdraw its own request; only Access admins resolve others.
    is_requester = app_request.is_requested_by(current_user_id)
    if is_requester:
        if body.approved:
            raise HTTPException(403, "Users cannot approve their own requests")
    elif not await is_access_admin(db, current_user_id):
        raise HTTPException(403, "Current user is not allowed to perform this action")

    if app_request.status != AccessRequestStatus.PENDING or app_request.resolved_at is not None:
        raise HTTPException(409, "App request is not pending")

    if body.approved:
        # A sent end date replaces the requested one for this approval, as on group
        # requests, without being saved onto the request should the approval fail.
        try:
            await ApproveAppRequest(
                app_request=app_request_id,
                approver_user=current_user_id,
                approval_reason=body.reason or "",
                approver_ownership_ending_at=_ending_at_choice(body, "resolved_ownership_ending_at"),
                approver_membership_ending_at=_ending_at_choice(body, "resolved_membership_ending_at"),
            ).execute()
        except AppGroupLifecyclePluginFilteringError as e:
            raise_http_for_plugin_filtering_error(e)
    else:
        await RejectAppRequest(
            app_request=app_request_id,
            rejection_reason=body.reason or "",
            notify_requester=not is_requester,
            current_user_id=current_user_id,
        ).execute()
    return await _detail(db, app_request_id)
