"""Pydantic v2 models for the Access API.

Each Pydantic class is the canonical shape for a specific endpoint surface;
there is no per-call field projection.

Polymorphic groups are modelled as discriminated unions on the `type` field.
Two union shapes are exposed here:

  - `GroupDetail`  — full detail (used by `/api/groups/{id}`)
  - `GroupSummary` — compact list view (used by `/api/groups`)

Request-body unions for create/update live in `requests_schemas.py`.

To keep field counts manageable, deeply nested membership/role/tag
relationships are emitted via dedicated child schemas, not full polymorphic
re-entries.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator
from pydantic.json_schema import SkipJsonSchema

from api.models.tag import ConstraintOrigin
from api.schemas.datetimes import FlexibleDatetime

# --- Tags -------------------------------------------------------------------


class TagDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    propagate_to_roles: bool = True
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime
    deleted_at: FlexibleDatetime | None = None
    # Resolved post-class via model_rebuild() — OktaGroupTagMapDetail is defined
    # below.
    active_group_tags: list[OktaGroupTagMapDetail] = Field(default_factory=list)
    # Tag detail also lists the apps this tag is attached to. Flask
    # `TagResource.get()` `exclude=("all_group_tags", "all_app_tags")`
    # retains the `active_app_tags` projection.
    active_app_tags: list[AppTagMapDetail] = Field(default_factory=list)


class TagSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    constraints: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    propagate_to_roles: bool = True


class TagListItem(BaseModel):
    """Tag list-endpoint item. Slim field set (id, name, description,
    enabled, propagate_to_roles, constraints, created_at, updated_at) — does
    not hydrate `active_group_tags`, which would be an N+1 across the page."""

    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    propagate_to_roles: bool = True
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime


class OktaGroupTagMapDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    created_at: FlexibleDatetime
    ended_at: FlexibleDatetime | None = None
    active_tag: TagSummary | None = None
    # Populated when the row is reached from the Tag side (`tag.active_group_tags`):
    active_group: _GroupRefForMembership | None = None
    active_app_tag_mapping: AppTagMapDetail | None = None


class AppTagMapDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    created_at: FlexibleDatetime
    ended_at: FlexibleDatetime | None = None
    active_tag: TagSummary | None = None
    # Populated when the row is reached from the Tag side
    # (`tag.active_app_tags`). Flask emitted `active_app.{id, name, description}`
    # via the legacy AppTagMapSchema only-list.
    active_app: AppSummary | None = None


# --- Apps -------------------------------------------------------------------


class AppIdRef(BaseModel):
    """Inline reference to an App by id (used in compact group views).

    Exposes the lifecycle plugin id on every embedded app reference so the
    React frontend can dispatch on plugin behaviour without a follow-up
    `/api/apps/{id}` fetch.
    """

    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str | None = None
    deleted_at: FlexibleDatetime | None = None
    app_group_lifecycle_plugin: str | None = None


class AppSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = None
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime
    deleted_at: FlexibleDatetime | None = None


class AppDetail(AppSummary):
    """Full App detail.

    The app's groups are intentionally NOT inlined here. An app can own
    hundreds of groups, and inlining each group's full membership made a
    single detail response materialize thousands of member rows. Groups (with
    their members) are served by the paginated `GET /api/apps/{id}/groups`
    endpoint (`AppGroupForAppDetail`) so the cost is bounded per page.
    """

    app_group_lifecycle_plugin: str | None = None
    plugin_data: dict[str, Any] | None = None
    active_app_tags: list[AppTagMapDetail] = Field(default_factory=list)


# --- Users ------------------------------------------------------------------


class OktaUserSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str
    first_name: str | None = None
    last_name: str | None = None
    display_name: str | None = None
    # The list endpoint includes timestamps so the frontend can sort/group by
    # creation time. Flask exposed these via Marshmallow's `only=(...)` tuple;
    # leaving them off the Pydantic summary loses that capability.
    created_at: FlexibleDatetime | None = None
    updated_at: FlexibleDatetime | None = None
    deleted_at: FlexibleDatetime | None = None


def _filter_profile_attrs(value: Any) -> dict[str, Any]:
    """Filter `OktaUser.profile` to keys in `USER_DISPLAY_CUSTOM_ATTRIBUTES`.

    Marshmallow applied the same filter via `OktaUserSchema.get_attribute`;
    the FastAPI side reuses this helper anywhere `profile` is exposed
    (top-level on `OktaUserDetail`, nested on `OktaUserManagerRef`)."""
    from api.config import settings

    attrs_to_display = [a for a in settings.USER_DISPLAY_CUSTOM_ATTRIBUTES.split(",") if a]
    if not attrs_to_display:
        return {}
    if not isinstance(value, dict):
        return {}
    return {key: value.get(key) for key in attrs_to_display}


class OktaUserManagerRef(OktaUserSummary):
    """Embedded manager reference inside `OktaUserDetail`.

    Retains `profile` (filtered to `USER_DISPLAY_CUSTOM_ATTRIBUTES`) so the
    React user-detail page can read `manager.profile.Title` to render the
    manager's job title alongside their name."""

    profile: dict[str, Any] = Field(default_factory=dict)

    @field_validator("profile", mode="before")
    @classmethod
    def _filter_profile(cls, value: Any) -> dict[str, Any]:
        return _filter_profile_attrs(value)


class OktaUserListItem(OktaUserSummary):
    """Row of `GET /api/users`.

    Carries `profile` only when the request sets `include_profile`, filtered to
    `USER_DISPLAY_CUSTOM_ATTRIBUTES` like the user detail endpoint. Otherwise
    the key is absent and the row matches `OktaUserSummary`. The validator
    reads the flag from the validation context."""

    # `None` never reaches the wire (`exclude_if` drops it), so keep it out of
    # the schema: the generated TS type would otherwise gain `| null`.
    profile: dict[str, Any] | SkipJsonSchema[None] = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("profile", mode="before")
    @classmethod
    def _filter_profile(cls, value: Any, info: ValidationInfo) -> dict[str, Any] | None:
        if not (info.context or {}).get("include_profile"):
            return None
        return _filter_profile_attrs(value)


class OktaUserDetail(OktaUserSummary):
    profile: dict[str, Any] = Field(default_factory=dict)
    manager: OktaUserManagerRef | None = None
    # Membership / ownership lists. The aggregated
    # `*_group_memberships_and_ownerships` pair Flask's `UserResource.get()`
    # excluded — they duplicate the data already in `active_group_memberships`
    # and `active_group_ownerships` and bloat the response. Resolved
    # post-class via model_rebuild() because OktaUserGroupMemberDetail is
    # defined further down.
    active_group_memberships: list[OktaUserGroupMemberDetail] = Field(default_factory=list)
    active_group_ownerships: list[OktaUserGroupMemberDetail] = Field(default_factory=list)

    @field_validator("profile", mode="before")
    @classmethod
    def _filter_profile(cls, value: Any) -> dict[str, Any]:
        return _filter_profile_attrs(value)


# --- Group memberships ------------------------------------------------------


class _GroupRefForMembership(BaseModel):
    """Compact group reference embedded in user/group membership rows."""

    model_config = ConfigDict(from_attributes=True)
    id: str
    type: str
    name: str
    description: str | None = None
    is_owner: bool | None = None
    is_managed: bool | None = None
    deleted_at: FlexibleDatetime | None = None
    app: AppIdRef | None = None


class _RoleGroupMembershipRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    type: str
    name: str
    is_managed: bool | None = None
    deleted_at: FlexibleDatetime | None = None


class _RoleGroupMappingForMembership(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    created_at: FlexibleDatetime
    ended_at: FlexibleDatetime | None = None
    active_role_group: _RoleGroupMembershipRef | None = None
    role_group: _RoleGroupMembershipRef | None = None


class OktaUserGroupMemberDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    # `id`, `created_actor`, and `ended_actor` are read by the React renewal /
    # audit views (e.g. `BulkRenewal.tsx` uses `id` as a row key and
    # `created_actor` for the "added by" column). The actor relationships are
    # `lazy="raise_on_sql"`, so any route emitting this schema must eager-load
    # them — see `user_group_member_options` in `api/routers/_eager.py`.
    id: int
    is_owner: bool | None = None
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime | None = None
    ended_at: FlexibleDatetime | None = None
    created_reason: str | None = ""
    should_expire: bool | None = None
    created_actor: OktaUserSummary | None = None
    ended_actor: OktaUserSummary | None = None
    user: OktaUserSummary | None = None
    active_user: OktaUserSummary | None = None
    group: _GroupRefForMembership | None = None
    active_group: _GroupRefForMembership | None = None
    role_group_mapping: _RoleGroupMappingForMembership | None = None
    active_role_group_mapping: _RoleGroupMappingForMembership | None = None


# --- Role group mappings ----------------------------------------------------


class RoleGroupMapDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    # `id`, `should_expire`, `created_reason`, and the actor relationships are
    # read by the role renewal / audit views (`BulkRenewal.tsx`). The actor
    # relationships are `lazy="raise_on_sql"` and must be eager-loaded — see
    # `role_group_map_options` in `api/routers/_eager.py`.
    id: int
    is_owner: bool | None = None
    created_at: FlexibleDatetime
    ended_at: FlexibleDatetime | None = None
    created_reason: str | None = ""
    should_expire: bool | None = None
    created_actor: OktaUserSummary | None = None
    ended_actor: OktaUserSummary | None = None
    role_group: _RoleGroupMembershipRef | None = None
    active_role_group: _RoleGroupMembershipRef | None = None
    group: _GroupRefForMembership | None = None
    active_group: _GroupRefForMembership | None = None


# --- Polymorphic groups -----------------------------------------------------
# Two discriminated unions: detail (Out) and summary (list view). The
# request-body unions live in `requests_schemas.py`.


class EffectiveConstraintSourceDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    tag_id: str
    tag_name: str
    origin: ConstraintOrigin
    # The site where the source tag was directly applied, from which the
    # constraint is inherited: an app, another group, or None if applied
    # directly.
    source_id: str | None = None
    source_name: str | None = None


class EffectiveConstraintDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    constraint: str
    # Every constraint in `Tag.CONSTRAINTS` is either a seconds count or a
    # flag. Spelling the union out (rather than `Any`) keeps the generated
    # TypeScript client from rendering this as `void`.
    value: int | bool
    sources: list[EffectiveConstraintSourceDetail] = Field(default_factory=list)


class EffectiveConstraintsResponse(BaseModel):
    """The answer to "what constraints apply here?" for a set of groups or tags.

    Carries both shapes because callers need both and neither can be derived
    from the other without re-implementing `coalesce`: `coalesced` bounds one
    shared control across the whole set (a bulk dialog's single duration
    picker), while `by_group` answers per row (which groups block a self-add,
    which picker options to disable). `by_group` is empty in tag mode, where
    no group was named.
    """

    model_config = ConfigDict(from_attributes=True)
    coalesced: list[EffectiveConstraintDetail] = Field(default_factory=list)
    by_group: dict[str, list[EffectiveConstraintDetail]] = Field(default_factory=dict)


class _GroupBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = ""
    is_managed: bool = True
    externally_managed_data: dict[str, Any] | None = None
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime
    deleted_at: FlexibleDatetime | None = None
    # Members are intentionally NOT inlined: a group can have thousands, and
    # inlining them made the detail response (and, via the app endpoint, every
    # group of an app) materialize unbounded member rows. They are served by
    # the paginated `GET /api/groups/{id}/member-details` endpoint instead.
    active_group_tags: list[OktaGroupTagMapDetail] = Field(default_factory=list)
    # Populated explicitly by `get_group` from `api.models.tag.effective_constraints`
    # -- not an ORM attribute, so `from_attributes=True` cannot pick it up on its
    # own. Only `get_group` does so; `post_group`/`put_group` return the group
    # without it, and the group page re-fetches the detail after a mutation.
    #
    # Null rather than `[]` on those responses, because the two mean different
    # things to a reader: `[]` is the answer "nothing constrains this group",
    # while null is "this payload does not carry the answer". The frontend's
    # `carriedConstraints` fails its gates closed on null and open on `[]`, so
    # defaulting to `[]` here would have a mutation response quietly assert
    # that a constrained group has no constraints.
    effective_constraints: list[EffectiveConstraintDetail] | None = None


class OktaGroupDetail(_GroupBase):
    type: Literal["okta_group"] = "okta_group"
    active_role_member_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)
    active_role_owner_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)


class RoleGroupDetail(_GroupBase):
    type: Literal["role_group"] = "role_group"
    active_role_associated_group_member_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)
    active_role_associated_group_owner_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)


class AppGroupDetail(_GroupBase):
    type: Literal["app_group"] = "app_group"
    app_id: str | None = None
    is_owner: bool = False
    plugin_data: dict[str, Any] | None = None
    app: AppIdRef | None = None
    active_role_member_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)
    active_role_owner_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)


class AppGroupForAppDetail(BaseModel):
    """Slimmer shape used by the paginated `GET /api/apps/{id}/groups` endpoint.

    Members are NOT inlined: a single group can have thousands, and inlining
    them made even a 10-group page able to ship megabytes. Instead each item
    carries `member_count` / `owner_count` (cheap SQL aggregates); the UI fetches
    a group's members on demand from the paginated
    `GET /api/groups/{id}/member-details` endpoint."""

    model_config = ConfigDict(from_attributes=True)
    id: str
    type: Literal["app_group"] = "app_group"
    name: str
    description: str | None = ""
    is_managed: bool = True
    externally_managed_data: dict[str, Any] | None = None
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime
    deleted_at: FlexibleDatetime | None = None
    app_id: str | None = None
    is_owner: bool = False
    plugin_data: dict[str, Any] | None = None
    app: AppIdRef | None = None
    member_count: int = 0
    owner_count: int = 0


# Declared as a `type` alias so FastAPI emits a single `GroupDetail` schema
# (a `$ref`) instead of an inline `anyOf`; this gives the OpenAPI→TypeScript
# codegen a clean reusable union type. Purely a naming hint — validation and
# wire shape are identical to the bare `Annotated` union.
type GroupDetail = Annotated[
    OktaGroupDetail | RoleGroupDetail | AppGroupDetail,
    Field(discriminator="type"),
]


# --- Group summaries (list endpoints) --------------------------------------


class _GroupSummaryBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = ""
    is_managed: bool = True
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime
    active_group_tags: list[OktaGroupTagMapDetail] = Field(default_factory=list)


class OktaGroupSummary(_GroupSummaryBase):
    type: Literal["okta_group"] = "okta_group"


class RoleGroupSummary(_GroupSummaryBase):
    type: Literal["role_group"] = "role_group"
    active_role_associated_group_member_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)
    active_role_associated_group_owner_mappings: list[RoleGroupMapDetail] = Field(default_factory=list)


class AppGroupSummary(_GroupSummaryBase):
    type: Literal["app_group"] = "app_group"
    app: AppIdRef | None = None


type GroupSummary = Annotated[
    OktaGroupSummary | RoleGroupSummary | AppGroupSummary,
    Field(discriminator="type"),
]


class RoleGroupListItem(BaseModel):
    """Slim row shape for `GET /api/roles` (id, type, name, description,
    created_at, updated_at).

    The role-list page does not render tags or role associations, so we pay
    neither the loader cost nor the JSON bloat from emitting them on every
    row."""

    model_config = ConfigDict(from_attributes=True)
    id: str
    type: Literal["role_group"] = "role_group"
    name: str
    description: str | None = ""
    created_at: FlexibleDatetime
    updated_at: FlexibleDatetime


# --- Group references (embedded inside requests, audit, etc.) -------------
# A minimal polymorphic group shape that does NOT touch any "active_*" or
# "all_*" relationship attributes — those are `lazy="raise_on_sql"` and not
# always pre-loaded when groups are embedded inside other objects.


class _GroupRefBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: str | None = ""
    is_managed: bool = True
    deleted_at: FlexibleDatetime | None = None


class OktaGroupRef(_GroupRefBase):
    type: Literal["okta_group"] = "okta_group"


class RoleGroupRef(_GroupRefBase):
    type: Literal["role_group"] = "role_group"


class AppGroupRef(_GroupRefBase):
    type: Literal["app_group"] = "app_group"
    app_id: str | None = None
    is_owner: bool = False
    app: AppIdRef | None = None


type GroupRef = Annotated[
    OktaGroupRef | RoleGroupRef | AppGroupRef,
    Field(discriminator="type"),
]


# Wider polymorphic refs surfaced inside `RoleRequestDetail`. The role-request
# detail page renders the role's current members and the target group's tags
# inline, so those two relationship arrays must travel with the embedded
# group refs (the bare `GroupRef` shape intentionally omits them to keep
# audit/list payloads slim).
class RoleRequestRequesterRoleRef(_GroupRefBase):
    type: Literal["role_group"] = "role_group"
    active_user_memberships: list[OktaUserGroupMemberDetail] = Field(default_factory=list)


class RoleRequestRequestedOktaGroupRef(_GroupRefBase):
    type: Literal["okta_group"] = "okta_group"
    active_group_tags: list[OktaGroupTagMapDetail] = Field(default_factory=list)


class RoleRequestRequestedAppGroupRef(_GroupRefBase):
    type: Literal["app_group"] = "app_group"
    app_id: str | None = None
    is_owner: bool = False
    app: AppIdRef | None = None
    active_group_tags: list[OktaGroupTagMapDetail] = Field(default_factory=list)


type RoleRequestRequestedGroupRef = Annotated[
    RoleRequestRequestedOktaGroupRef | RoleRequestRequestedAppGroupRef,
    Field(discriminator="type"),
]


# --- Members views (list-of-IDs response shapes) ----------------------------


class GroupMembersSummary(BaseModel):
    """Wire shape for `GET/PUT /api/groups/{id}/members`."""

    members: list[str]
    owners: list[str]


class RoleMembersSummary(BaseModel):
    """Wire shape for `GET/PUT /api/roles/{id}/members`."""

    groups_in_role: list[str]
    groups_owned_by_role: list[str]


# --- Error envelope ---------------------------------------------------------


class ProblemDetailError(BaseModel):
    """One entry in the non-standard `errors` extension that validation
    problems carry (see `_validation_errors` in `api/exception_handlers.py`)."""

    type: str | None = None
    loc: list[str | int] | None = None
    msg: str | None = None
    ctx: dict[str, Any] | None = None


class ProblemDetail(BaseModel):
    """RFC 9457 problem-detail envelope emitted for every HTTP error by
    `api/exception_handlers.py` (Content-Type `application/problem+json`).

    Declared here so routers can advertise it via `responses={...}`; the
    generated TypeScript client then types its `*Error` payloads against this
    shape. Mirrors the hand-written `ErrorMessage` type in
    `src/api/apiFetcher.ts`. Every field is optional (`type` carries the RFC
    default, the rest are populated per error)."""

    type: str = "about:blank"
    title: str | None = None
    status: int | None = None
    detail: str | None = None
    errors: list[ProblemDetailError] | None = None


# Manage forward refs after all classes are defined
OktaUserDetail.model_rebuild()
AppDetail.model_rebuild()
TagDetail.model_rebuild()
OktaGroupTagMapDetail.model_rebuild()
AppTagMapDetail.model_rebuild()
