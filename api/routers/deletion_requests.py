"""Deletion requests router.

A user or service principal may request that a group or an app be deleted;
anyone who could delete it directly may approve. API only. Reads are open to
every authenticated user.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi_pagination.ext.sqlalchemy import apaginate
from sqlalchemy import String, cast, false, or_, select
from sqlalchemy.orm import aliased, joinedload, selectinload

from api.auth.dependencies import CurrentRequester, CurrentUserId
from api.auth.permissions import can_approve_deletion
from api.database import DbSession
from api.models import AccessRequestStatus, App, DeletionRequest, OktaGroup, OktaUser, ServicePrincipal
from api.models.request_reviewers import is_assigned_reviewer
from api.operations import ApproveDeletionRequest, CreateDeletionRequest, RejectDeletionRequest
from api.operations._deletion_requests import load_deletable_target, targets
from api.pagination import Page, validated
from api.routers._eager import polymorphic_group_options, service_principal_options
from api.routers._fan_out import defer_fan_out
from api.routers._requests import filter_by_requester, join_requester_for_search, withdraw_prior_requests
from api.routers._reviewers import request_reviewers_response
from api.schemas import RequestReviewers
from api.schemas.deletion_requests import (
    CreateDeletionRequestBody,
    DeletionRequestDetail,
    ResolveDeletionRequestBody,
    SearchDeletionRequestQuery,
)

router = APIRouter(prefix="/api/deletion-requests", tags=["deletion-requests"], dependencies=[Depends(defer_fan_out)])


def _load_options() -> tuple:
    """Eager-load the target, requester, and resolver that `DeletionRequestDetail` serializes."""
    return (
        selectinload(DeletionRequest.group).options(*polymorphic_group_options()),
        joinedload(DeletionRequest.app),
        joinedload(DeletionRequest.requester),
        joinedload(DeletionRequest.requester_service_principal).options(*service_principal_options()),
        joinedload(DeletionRequest.resolver),
        joinedload(DeletionRequest.resolver_service_principal).options(*service_principal_options()),
    )


async def _load(db: DbSession, deletion_request_id: str) -> DeletionRequest:
    """Load a deletion request with what its detail serializes, or raise 404."""
    deletion_request = (
        await db.scalars(
            select(DeletionRequest).options(*_load_options()).where(DeletionRequest.id == deletion_request_id)
        )
    ).first()
    if deletion_request is None:
        raise HTTPException(404, "Not Found")
    return deletion_request


async def _detail(db: DbSession, deletion_request_id: str) -> DeletionRequestDetail:
    """Serialize a deletion request as committed."""
    db.expire_all()
    return DeletionRequestDetail.model_validate(await _load(db, deletion_request_id), from_attributes=True)


@router.get("", name="deletion_requests")
async def list_deletion_requests(
    db: DbSession,
    current_user_id: CurrentUserId,
    q_args: Annotated[SearchDeletionRequestQuery, Query()],
) -> Page[DeletionRequestDetail]:
    stmt = select(DeletionRequest).options(*_load_options()).order_by(DeletionRequest.created_at.desc())
    if q_args.status:
        stmt = stmt.where(DeletionRequest.status == q_args.status)
    if q_args.requester_user_id:
        stmt = filter_by_requester(stmt, DeletionRequest, q_args.requester_user_id, current_user_id)
    if q_args.group_id:
        stmt = stmt.where(DeletionRequest.group_id == q_args.group_id)
    if q_args.app_id:
        stmt = stmt.where(DeletionRequest.app_id == q_args.app_id)
    if q_args.assignee_user_id:
        # Requests whose assigned reviewers include the assignee.
        assignee_user_id = current_user_id if q_args.assignee_user_id == "@me" else q_args.assignee_user_id
        assignee = (
            await db.scalars(
                select(OktaUser).where(or_(OktaUser.id == assignee_user_id, OktaUser.email.ilike(assignee_user_id)))
            )
        ).first()
        stmt = stmt.where(is_assigned_reviewer(DeletionRequest, assignee.id) if assignee is not None else false())
    if q_args.q:
        like = f"%{q_args.q}%"
        stmt, requester_clauses = join_requester_for_search(stmt, DeletionRequest, like)
        # Not filtered on deleted_at: an approved request's target is deleted and still found by name.
        target_group = aliased(OktaGroup)
        target_app = aliased(App)
        stmt = (
            stmt.outerjoin(DeletionRequest.group.of_type(target_group))
            .outerjoin(DeletionRequest.app.of_type(target_app))
            .where(
                or_(
                    DeletionRequest.id.like(f"{q_args.q}%"),
                    cast(DeletionRequest.status, String).ilike(like),
                    DeletionRequest.request_reason.ilike(like),
                    target_group.name.ilike(like),
                    target_app.name.ilike(like),
                    *requester_clauses,
                )
            )
        )
    return await apaginate(db, stmt, transformer=validated(DeletionRequestDetail))


async def read_deletion_request(db: DbSession, deletion_request_id: str) -> DeletionRequestDetail:
    """Return a deletion request as `GET /api/deletion-requests/{id}` serializes it.

    Shared by that route and the MCP `get_deletion_request` tool.

    Args:
        db: The session.
        deletion_request_id: The deletion request's id.

    Returns:
        The request and its target.

    Raises:
        HTTPException: 404 when no deletion request has that id.
    """
    return await _detail(db, deletion_request_id)


@router.get("/{deletion_request_id}", name="deletion_request_by_id")
async def get_deletion_request(
    deletion_request_id: str, db: DbSession, current_user_id: CurrentUserId
) -> DeletionRequestDetail:
    return await read_deletion_request(db, deletion_request_id)


@router.get("/{deletion_request_id}/reviewers", name="deletion_request_reviewers")
async def get_deletion_request_reviewers(
    deletion_request_id: str, db: DbSession, current_user_id: CurrentUserId
) -> RequestReviewers:
    """Eligible reviewers of a deletion request by owner level, nearest first; the first level is assigned."""
    request = await db.get(DeletionRequest, deletion_request_id)
    if request is None:
        raise HTTPException(404, "Not Found")
    return await request_reviewers_response(request)


async def submit_deletion_request(
    db: DbSession, requester: OktaUser | ServicePrincipal, body: CreateDeletionRequestBody
) -> DeletionRequestDetail:
    """File a deletion request, replacing the requester's pending request for the same target.

    Shared by `POST /api/deletion-requests` and the MCP `create_deletion_request` tool.
    Conditional access may resolve the request before this returns, so check its `status`.

    Args:
        db: The session.
        requester: The active user or service principal filing the request.
        body: The group or app to delete, and why.

    Returns:
        The new request and its target.

    Raises:
        AccessException: When the target is missing or can't be deleted, or the request
            fails validation.
    """
    # Validate the target before cancelling anything, so a bad retry leaves the pending one alone.
    await load_deletable_target(group_id=body.group_id, app_id=body.app_id)

    # A retry replaces the requester's pending request for the same target.
    await withdraw_prior_requests(
        db,
        DeletionRequest,
        requester,
        [targets(group_id=body.group_id, app_id=body.app_id)],
        lambda prior: RejectDeletionRequest(
            deletion_request=prior,
            rejection_reason="Closed due to duplicate deletion request creation",
            notify_requester=False,
            current_user_id=requester.id,
        ).execute(),
    )

    deletion_request = await CreateDeletionRequest(
        requester=requester,
        group_id=body.group_id,
        app_id=body.app_id,
        request_reason=body.request_reason or "",
    ).execute()
    return await _detail(db, deletion_request.id)


@router.post("", name="deletion_requests_create", status_code=201)
async def post_deletion_request(
    body: CreateDeletionRequestBody,
    db: DbSession,
    requester: CurrentRequester,
) -> DeletionRequestDetail:
    return await submit_deletion_request(db, requester, body)


@router.put("/{deletion_request_id}", name="deletion_request_by_id_put")
async def put_deletion_request(
    deletion_request_id: str,
    body: ResolveDeletionRequestBody,
    db: DbSession,
    current_user_id: CurrentUserId,
) -> DeletionRequestDetail:
    deletion_request = await _load(db, deletion_request_id)

    # The requester may withdraw its own request; others need the right to delete the target.
    is_requester = deletion_request.is_requested_by(current_user_id)
    if is_requester:
        if body.approved:
            raise HTTPException(403, "Users cannot approve their own requests")
    elif ServicePrincipal.is_service_principal_id(current_user_id) or not await can_approve_deletion(
        db, current_user_id, group=deletion_request.group, app=deletion_request.app
    ):
        raise HTTPException(403, "Current user is not allowed to perform this action")

    if deletion_request.status != AccessRequestStatus.PENDING or deletion_request.resolved_at is not None:
        raise HTTPException(409, "Deletion request is not pending")

    if body.approved:
        resolved = await ApproveDeletionRequest(
            deletion_request=deletion_request_id, approver_user=current_user_id, approval_reason=body.reason or ""
        ).execute()
    else:
        resolved = await RejectDeletionRequest(
            deletion_request=deletion_request_id,
            rejection_reason=body.reason or "",
            notify_requester=not is_requester,
            current_user_id=current_user_id,
        ).execute()
    # The operation checks permission again under the request's lock, and leaves the request pending if it fails.
    if resolved.status == AccessRequestStatus.PENDING:
        raise HTTPException(403, "Current user is not allowed to perform this action")
    return await _detail(db, deletion_request_id)
