"""Pydantic schemas for app requests."""

from __future__ import annotations

from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from api.config import settings
from api.models import AccessRequestStatus, NamedGrants
from api.schemas.core_schemas import OktaUserSummary, RoleGroupRef
from api.schemas.datetimes import FlexibleDatetime
from api.schemas.pagination import SearchQuery
from api.schemas.requests_schemas import (
    _APP_DESC_MAX_LENGTH,
    _APP_NAME_MAX_LENGTH,
    _GROUP_DESC_MAX_LENGTH,
    _GROUP_NAME_MAX_LENGTH,
    _GROUP_NAME_PATTERN_STR,
    ReasonStr,
    RequestReasonStr,
)
from api.schemas.service_principals import ServicePrincipalSummary


class AppRequestGroup(BaseModel):
    """An initial app group named by an app request, with its owners and members."""

    model_config = ConfigDict(extra="ignore")
    name: str = Field(pattern=_GROUP_NAME_PATTERN_STR, min_length=1, max_length=_GROUP_NAME_MAX_LENGTH)
    description: str = Field(default="", max_length=_GROUP_DESC_MAX_LENGTH)
    grants: NamedGrants = Field(default_factory=NamedGrants)


class CreateAppRequestBody(BaseModel):
    """Body for POST /api/app-requests.

    `requested_owners_group` names the app's owners, who own its owners group,
    and any members of that group. A user's request that names no owners makes
    the requester the owner; a service principal's request must name one.
    """

    model_config = ConfigDict(extra="ignore")
    requested_app_name: str = Field(min_length=1, max_length=_APP_NAME_MAX_LENGTH)
    requested_app_description: str = Field(default="", max_length=_APP_DESC_MAX_LENGTH)
    requested_app_tags: list[str] = Field(default_factory=list)
    requested_owners_group: NamedGrants = Field(default_factory=NamedGrants)
    requested_app_groups: list[AppRequestGroup] = Field(default_factory=list)
    requested_ownership_ending_at: FlexibleDatetime | None = None
    requested_membership_ending_at: FlexibleDatetime | None = None
    # The app's group lifecycle plugin and its app-level config, validated as `POST /api/apps` validates them.
    requested_app_group_lifecycle_plugin: str | None = None
    requested_plugin_data: dict[str, Any] = Field(default_factory=dict)
    request_reason: RequestReasonStr = ""
    # Why the named owners and members need their access. Required when the app's
    # tags require a reason for the access the request names.
    access_reason: ReasonStr = Field(default="", max_length=1024)

    @model_validator(mode="after")
    def _check_description_required(self) -> Self:
        if settings.REQUIRE_DESCRIPTIONS and not self.requested_app_description:
            raise ValueError("Description is required.")
        return self


class ResolveAppRequestBody(BaseModel):
    """Body for PUT /api/app-requests/{id}.

    Each end date, when sent, replaces the requested one on approval; sent as
    null, it approves indefinitely. The app's tag limits still cap the result.
    """

    model_config = ConfigDict(extra="ignore")
    approved: StrictBool
    reason: ReasonStr = ""
    resolved_ownership_ending_at: FlexibleDatetime | None = None
    resolved_membership_ending_at: FlexibleDatetime | None = None


class AppRequestDetail(BaseModel):
    """An app request as the app request routes return it."""

    model_config = ConfigDict(from_attributes=True)
    id: str
    status: AccessRequestStatus
    requested_app_name: str
    requested_app_description: str | None = ""
    requested_app_tags: list[str] = Field(default_factory=list)
    requested_owners_group: NamedGrants = Field(default_factory=NamedGrants)
    requested_app_groups: list[AppRequestGroup] = Field(default_factory=list)
    requested_ownership_ending_at: FlexibleDatetime | None = None
    requested_membership_ending_at: FlexibleDatetime | None = None
    requested_app_group_lifecycle_plugin: str | None = None
    requested_plugin_data: dict[str, Any] = Field(default_factory=dict)
    request_reason: str | None = ""
    access_reason: str = ""
    resolved_ownership_ending_at: FlexibleDatetime | None = None
    resolved_membership_ending_at: FlexibleDatetime | None = None
    resolution_reason: str | None = ""
    resolved_at: FlexibleDatetime | None = None
    approved_app_id: str | None = None
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime
    # Exactly one of `requester` and `requester_service_principal` is set.
    requester: OktaUserSummary | None = None
    requester_service_principal: ServicePrincipalSummary | None = None
    # Set when a service principal withdrew its own request; `resolver` names a user resolver.
    resolver: OktaUserSummary | None = None
    resolver_service_principal: ServicePrincipalSummary | None = None
    # The active users and roles named anywhere in the request.
    named_users: list[OktaUserSummary] = Field(default_factory=list)
    named_roles: list[RoleGroupRef] = Field(default_factory=list)

    @field_validator("requested_app_tags", mode="before")
    @classmethod
    def _coerce_list(cls, v: Any) -> Any:
        return v if isinstance(v, list) else []


class SearchAppRequestQuery(SearchQuery):
    """Filters for GET /api/app-requests."""

    status: AccessRequestStatus | None = None
    requester_user_id: str | None = None
    assignee_user_id: str | None = None
    resolver_user_id: str | None = None
