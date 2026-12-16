"""Pydantic schemas for service principals."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from api.models import ServicePrincipalProvider
from api.schemas.core_schemas import OktaUserSummary, RoleGroupRef
from api.schemas.datetimes import FlexibleDatetime
from api.schemas.pagination import SearchQuery

_DISPLAY_NAME_MAX_LENGTH = 100
_DESCRIPTION_MAX_LENGTH = 1024
_SUBJECT_MAX_LENGTH = 255


class ServicePrincipalOwnerDetail(BaseModel):
    """One owner of a service principal: exactly one of `active_user` or
    `active_role_group` is set. Both are null when the owning user or role
    has been deleted."""

    model_config = ConfigDict(from_attributes=True)
    user_id: str | None = None
    role_group_id: str | None = None
    active_user: OktaUserSummary | None = None
    active_role_group: RoleGroupRef | None = None


class ServicePrincipalSummary(BaseModel):
    """A service principal and the users and roles accountable for it, without its credential's subject.

    The shape embedded wherever a service principal appears, such as a request's requester.
    """

    model_config = ConfigDict(from_attributes=True)
    id: str
    display_name: str
    description: str = ""
    provider: ServicePrincipalProvider
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime
    deleted_at: FlexibleDatetime | None = None
    owners: list[ServicePrincipalOwnerDetail] = Field(default_factory=list)


class ServicePrincipalDetail(ServicePrincipalSummary):
    """A service principal as the service principal routes return it.

    `subject` (the credential's identifier) is shown to Access admins only and is
    null for everyone else.
    """

    subject: str | None = None


class SearchServicePrincipalQuery(SearchQuery):
    pass


class _OwnersMixin(BaseModel):
    """The owner lists a create body carries."""

    owner_user_ids: list[str] = Field(default_factory=list)
    owner_role_ids: list[str] = Field(default_factory=list)


class CreateServicePrincipalBody(_OwnersMixin):
    """Body for POST /api/service-principals. At least one owner is required."""

    model_config = ConfigDict(extra="ignore")
    display_name: str = Field(min_length=1, max_length=_DISPLAY_NAME_MAX_LENGTH)
    description: str = Field(default="", max_length=_DESCRIPTION_MAX_LENGTH)
    provider: ServicePrincipalProvider = ServicePrincipalProvider.CLOUDFLARE
    subject: str = Field(min_length=1, max_length=_SUBJECT_MAX_LENGTH)


class UpdateServicePrincipalBody(BaseModel):
    """Body for PUT /api/service-principals/{id}. Every field is optional.
    A sent owner list replaces the owners of that kind; the resulting owner
    set must still name at least one owner."""

    model_config = ConfigDict(extra="ignore")
    display_name: str | None = Field(default=None, min_length=1, max_length=_DISPLAY_NAME_MAX_LENGTH)
    description: str | None = Field(default=None, max_length=_DESCRIPTION_MAX_LENGTH)
    subject: str | None = Field(default=None, min_length=1, max_length=_SUBJECT_MAX_LENGTH)
    owner_user_ids: list[str] | None = None
    owner_role_ids: list[str] | None = None
