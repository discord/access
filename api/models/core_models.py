from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    TypeDecorator,
    Unicode,
    func,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.hybrid import hybrid_method
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates
from sqlalchemy.sql import expression
from sqlalchemy_json import mutable_json_type

from api.config import settings
from api.extensions import Base


class NaiveUTCDateTime(TypeDecorator[datetime]):
    """``TIMESTAMP WITHOUT TIME ZONE`` column that accepts aware datetimes.

    The schema stores naive UTC. Callers (request bodies, expiring-access
    windows, time-limit constraints) routinely supply timezone-aware UTC
    datetimes; pg8000 and sqlite historically coerced those silently, but
    asyncpg rejects an aware datetime bound to a naive ``timestamp`` column.
    Normalize at bind time - covers INSERT/UPDATE values and WHERE
    comparisons alike. Naive values pass through unchanged.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        # `date` instances (no tzinfo attribute) bind against these columns in
        # the expiring-access window queries - pass them through untouched.
        if isinstance(value, datetime) and value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value


@dataclass
class NamedGrants:
    """The users and roles a request names to own a group and to be members of it.

    Attributes:
        owner_user_ids: Users to make owners.
        owner_role_ids: Roles to make owners.
        member_user_ids: Users to make members.
        member_role_ids: Roles to make members.
    """

    owner_user_ids: list[str] = field(default_factory=list)
    owner_role_ids: list[str] = field(default_factory=list)
    member_user_ids: list[str] = field(default_factory=list)
    member_role_ids: list[str] = field(default_factory=list)

    @property
    def user_ids(self) -> list[str]:
        """Every named user, owners first, each once."""
        return list(dict.fromkeys(self.owner_user_ids + self.member_user_ids))

    @property
    def role_ids(self) -> list[str]:
        """Every named role, owners first, each once."""
        return list(dict.fromkeys(self.owner_role_ids + self.member_role_ids))

    @property
    def has_owners(self) -> bool:
        """Whether any owner is named."""
        return bool(self.owner_user_ids or self.owner_role_ids)

    @property
    def has_members(self) -> bool:
        """Whether any member is named."""
        return bool(self.member_user_ids or self.member_role_ids)


class NamedGrantsType(TypeDecorator[NamedGrants]):
    """JSON column holding a `NamedGrants`, read back with every list present."""

    impl = JSON().with_variant(JSONB, "postgresql")
    cache_ok = True

    def process_bind_param(self, value: NamedGrants | None, dialect: Any) -> dict[str, list[str]] | None:
        return asdict(value) if value is not None else None

    def process_result_value(self, value: dict[str, list[str]] | None, dialect: Any) -> NamedGrants | None:
        return NamedGrants(**value) if value is not None else None


class OktaUserGroupMember(Base):
    # See https://stackoverflow.com/a/60840921
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        autoincrement=True,
        primary_key=True,
    )
    user_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    group_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"))
    # If this membership is via a role group map
    # See https://stackoverflow.com/a/60840921
    role_group_map_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("role_group_map.id"),
    )
    # Is this user an owner of the group and can administer the group and manage membership?
    # Or is this user only a member of this group?
    is_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=expression.false(), default=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    ended_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    # Save the user IDs of the person who added/removed someone from a group
    created_actor_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    ended_actor_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))

    created_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="", server_default="")

    # This field is set to True when an owner chooses to not renew access in the Expiring Access workflow
    should_expire: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=expression.false(), default=False
    )

    # Postgres does not index FK columns automatically; the hot lookups filter
    # by group_id or user_id (usually with is_owner and an active-membership
    # ended_at predicate) and seq-scan without these.
    __table_args__ = (
        Index(
            "idx_okta_user_group_member_group_id_is_owner_ended_at",
            "group_id",
            "is_owner",
            "ended_at",
        ),
        Index(
            "idx_okta_user_group_member_user_id_is_owner_ended_at",
            "user_id",
            "is_owner",
            "ended_at",
        ),
    )

    # See more details on specifying alternative join conditions for relationships at
    # https://docs.sqlalchemy.org/en/14/orm/join_conditions.html#specifying-alternate-join-conditions
    group: Mapped["OktaGroup"] = relationship(
        "OktaGroup",
        back_populates="all_user_memberships_and_ownerships",
        lazy="raise_on_sql",
    )
    active_group: Mapped["OktaGroup"] = relationship(
        "OktaGroup",
        primaryjoin="and_(OktaGroup.id == OktaUserGroupMember.group_id, OktaGroup.deleted_at.is_(None))",
        back_populates="active_user_memberships_and_ownerships",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    user: Mapped["OktaUser"] = relationship(
        "OktaUser",
        back_populates="all_group_memberships_and_ownerships",
        foreign_keys=[user_id],
        lazy="raise_on_sql",
    )
    active_user: Mapped["OktaUser"] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == OktaUserGroupMember.user_id, OktaUser.deleted_at.is_(None))",
        back_populates="active_group_memberships_and_ownerships",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    role_group_mapping: Mapped["RoleGroupMap"] = relationship(
        "RoleGroupMap",
        back_populates="all_group_memberships_and_ownerships",
        foreign_keys=[role_group_map_id],
        lazy="raise_on_sql",
    )
    active_role_group_mapping: Mapped["RoleGroupMap"] = relationship(
        "RoleGroupMap",
        primaryjoin="and_(RoleGroupMap.id == OktaUserGroupMember.role_group_map_id, "
        "or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))",
        back_populates="active_group_memberships_and_ownerships",
        foreign_keys=[role_group_map_id],
        viewonly=True,
        lazy="raise_on_sql",
    )

    access_request: Mapped["AccessRequest"] = relationship(
        "AccessRequest",
        back_populates="approved_membership",
        lazy="raise_on_sql",
        uselist=False,
    )

    created_actor: Mapped["OktaUser"] = relationship(
        "OktaUser", foreign_keys=[created_actor_id], lazy="raise_on_sql", viewonly=True
    )

    ended_actor: Mapped["OktaUser"] = relationship(
        "OktaUser", foreign_keys=[ended_actor_id], lazy="raise_on_sql", viewonly=True
    )


class OktaUser(Base):
    id: Mapped[str] = mapped_column(Unicode(50), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    # https://developer.okta.com/docs/reference/api/users/#default-profile-properties
    email: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    first_name: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    last_name: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    display_name: Mapped[str | None] = mapped_column(Unicode(100))
    employee_number: Mapped[str | None] = mapped_column(Unicode(50))
    manager_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))

    # These 2 indexes are equivalent to a unique index on (email,deleted_at) with UNIQUE NULLS NOT DISTINCT
    # SQL alchemy 1.4 does not support UNIQUE NULLS NOT DISTINCT, but 2.0 does.
    __table_args__ = (
        Index(
            "idx_email_deleted_at",
            "email",
            "deleted_at",
            unique=True,
            postgresql_where=text("deleted_at IS NOT NULL"),
            sqlite_where=text("deleted_at IS NOT NULL"),
        ),
        Index(
            "idx_email",
            "email",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
    )

    # A JSON field for storing the user profile, including extra user attribute data from Okta
    # https://github.com/edelooff/sqlalchemy-json
    # https://amercader.net/blog/beware-of-json-fields-in-sqlalchemy/
    profile: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(
            dbtype=JSON().with_variant(JSONB, "postgresql"),
            nested=True,
        ),
        nullable=False,
        server_default="{}",
    )

    manager: Mapped["OktaUser"] = relationship(
        "OktaUser",
        back_populates="reports",
        remote_side=[id],
        lazy="raise_on_sql",
    )

    reports: Mapped[list["OktaUser"]] = relationship(
        "OktaUser",
        back_populates="manager",
        lazy="raise_on_sql",
    )

    # See more details on specifying alternative join conditions for relationships at
    # https://docs.sqlalchemy.org/en/14/orm/join_conditions.html#specifying-alternate-join-conditions
    all_group_memberships_and_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="OktaUser.id == OktaUserGroupMember.user_id",
        back_populates="user",
        lazy="raise_on_sql",
    )
    active_group_memberships_and_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaUser.id == OktaUserGroupMember.user_id, "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        back_populates="active_user",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_group_memberships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaUser.id == OktaUserGroupMember.user_id, "
        "OktaUserGroupMember.is_owner.is_(False), "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_group_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaUser.id == OktaUserGroupMember.user_id, "
        "OktaUserGroupMember.is_owner.is_(True), "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_access_requests: Mapped[list["AccessRequest"]] = relationship(
        "AccessRequest",
        primaryjoin="OktaUser.id == AccessRequest.requester_user_id",
        back_populates="requester",
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_resolved_access_requests: Mapped[list["AccessRequest"]] = relationship(
        "AccessRequest",
        primaryjoin="OktaUser.id == AccessRequest.resolver_user_id",
        back_populates="resolver",
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_resolved_role_requests: Mapped[list["RoleRequest"]] = relationship(
        "RoleRequest",
        primaryjoin="OktaUser.id == RoleRequest.resolver_user_id",
        back_populates="resolver",
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_resolved_group_requests: Mapped[list["GroupRequest"]] = relationship(
        "GroupRequest",
        primaryjoin="OktaUser.id == GroupRequest.resolver_user_id",
        back_populates="resolver",
        lazy="raise_on_sql",
        innerjoin=True,
    )

    pending_access_requests: Mapped[list["AccessRequest"]] = relationship(
        "AccessRequest",
        primaryjoin="and_(OktaUser.id == AccessRequest.requester_user_id, "
        "AccessRequest.status == 'PENDING', "
        "AccessRequest.resolved_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    resolved_access_requests: Mapped[list["AccessRequest"]] = relationship(
        "AccessRequest",
        primaryjoin="and_(OktaUser.id == AccessRequest.resolver_user_id, "
        "AccessRequest.status != 'PENDING', "
        "AccessRequest.resolved_at.is_not(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )


class OktaGroup(Base):
    __tablename__ = "okta_group"
    id: Mapped[str] = mapped_column(Unicode(50), primary_key=True, nullable=False)
    type: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    # https://developer.okta.com/docs/reference/api/groups/#default-profile-properties
    name: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    description: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    # Is this group managed by Access or is it managed externally (Built-in Okta group? via Okta Group rule?)
    is_managed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=expression.true(), default=True)

    # Field containing additional data about externally managed groups
    externally_managed_data: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(
            dbtype=JSON().with_variant(JSONB, "postgresql"),
            nested=True,
        ),
        nullable=False,
        server_default="{}",
    )

    # A JSON field for Group plugin integrations in the form of {"unique_plugin_name": plugin_data}
    # https://github.com/edelooff/sqlalchemy-json
    # https://amercader.net/blog/beware-of-json-fields-in-sqlalchemy/
    plugin_data: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(dbtype=JSON().with_variant(JSONB, "postgresql"), nested=True),
        nullable=False,
        server_default="{}",
    )

    # The service principal whose approved request created this group, if any.
    created_by_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))

    # See more details on specifying alternative join conditions for relationships at
    # https://docs.sqlalchemy.org/en/14/orm/join_conditions.html#specifying-alternate-join-conditions
    all_user_memberships_and_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        back_populates="group",
        lazy="raise_on_sql",
    )
    active_user_memberships_and_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaGroup.id == OktaUserGroupMember.group_id, "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        back_populates="active_group",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_user_memberships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaGroup.id == OktaUserGroupMember.group_id, "
        "OktaUserGroupMember.is_owner.is_(False), "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_user_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaGroup.id == OktaUserGroupMember.group_id, "
        "OktaUserGroupMember.is_owner.is_(True), "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_non_role_user_memberships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaGroup.id == OktaUserGroupMember.group_id, "
        "OktaUserGroupMember.is_owner.is_(False), "
        "OktaUserGroupMember.role_group_map_id.is_(None), "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_non_role_user_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(OktaGroup.id == OktaUserGroupMember.group_id, "
        "OktaUserGroupMember.is_owner.is_(True), "
        "OktaUserGroupMember.role_group_map_id.is_(None), "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_role_mappings: Mapped[list["RoleGroupMap"]] = relationship(
        "RoleGroupMap",
        back_populates="group",
        foreign_keys="RoleGroupMap.group_id",
        lazy="raise_on_sql",
    )
    active_role_mappings: Mapped[list["RoleGroupMap"]] = relationship(
        "RoleGroupMap",
        primaryjoin="and_(OktaGroup.id == RoleGroupMap.group_id, "
        "or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))",
        back_populates="active_group",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_role_member_mappings: Mapped[list["RoleGroupMap"]] = relationship(
        "RoleGroupMap",
        primaryjoin="and_(OktaGroup.id == RoleGroupMap.group_id, "
        "RoleGroupMap.is_owner.is_(False), "
        "or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_role_owner_mappings: Mapped[list["RoleGroupMap"]] = relationship(
        "RoleGroupMap",
        primaryjoin="and_(OktaGroup.id == RoleGroupMap.group_id, "
        "RoleGroupMap.is_owner.is_(True), "
        "or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_access_requests: Mapped[list["AccessRequest"]] = relationship(
        "AccessRequest", back_populates="requested_group", lazy="raise_on_sql"
    )

    pending_access_requests: Mapped[list["AccessRequest"]] = relationship(
        "AccessRequest",
        primaryjoin="and_(OktaGroup.id == AccessRequest.requested_group_id, "
        "AccessRequest.status == 'PENDING', "
        "AccessRequest.resolved_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    # requests to join group
    all_role_requests_to: Mapped[list["RoleRequest"]] = relationship(
        "RoleRequest",
        back_populates="requested_group",
        primaryjoin="OktaGroup.id == RoleRequest.requested_group_id",
        lazy="raise_on_sql",
    )

    # request by role group to join group
    all_role_requests_from: Mapped[list["RoleRequest"]] = relationship(
        "RoleRequest",
        back_populates="requester_role",
        primaryjoin="OktaGroup.id == RoleRequest.requester_role_id",
        lazy="raise_on_sql",
    )

    pending_role_requests: Mapped[list["RoleRequest"]] = relationship(
        "RoleRequest",
        primaryjoin="and_(OktaGroup.id == RoleRequest.requested_group_id, "
        "RoleRequest.status == 'PENDING', "
        "RoleRequest.resolved_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    group_request: Mapped["GroupRequest"] = relationship(
        "GroupRequest",
        back_populates="approved_group",
        lazy="raise_on_sql",
        uselist=False,
    )

    all_group_tags: Mapped[list["OktaGroupTagMap"]] = relationship(
        "OktaGroupTagMap",
        back_populates="group",
        lazy="raise_on_sql",
    )
    active_group_tags: Mapped[list["OktaGroupTagMap"]] = relationship(
        "OktaGroupTagMap",
        primaryjoin="and_(OktaGroup.id == OktaGroupTagMap.group_id, "
        "or_(OktaGroupTagMap.ended_at.is_(None), OktaGroupTagMap.ended_at > func.now()))",
        back_populates="active_group",
        viewonly=True,
        lazy="raise_on_sql",
    )

    __mapper_args__ = {  # noqa: RUF012 - DeclarativeBase types it as an instance attribute, so not a ClassVar
        "polymorphic_identity": "okta_group",
        "polymorphic_on": "type",
    }

    @property
    def is_externally_managed_role(self) -> bool:
        """Whether this is a role whose membership is managed outside Access.

        Access manages only the ownership of such a role: who owns it, and so who
        may make role requests on its behalf. Its name, description, members and
        deletion stay with the external system. Reads the `type` discriminator
        rather than the Python class, so it holds on a non-polymorphic load too.

        Returns:
            True if the group is a role and `is_managed` is False.
        """
        return not self.is_managed and self.type == RoleGroup.__mapper_args__["polymorphic_identity"]


class RoleGroupMap(Base):
    # See https://stackoverflow.com/a/60840921
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        autoincrement=True,
        primary_key=True,
    )
    role_group_id: Mapped[str] = mapped_column("role_id", Unicode(50), ForeignKey("okta_group.id"))
    group_id: Mapped[str] = mapped_column("group_id", Unicode(50), ForeignKey("okta_group.id"))
    # Does this role grant ownership of the group and allow role members to administer the group and manage membership?
    # Or does this role grant only membership to the group?
    is_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=expression.false(), default=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    ended_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    # Save the user IDs of the person who added/removed someone from a group
    created_actor_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    ended_actor_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))

    created_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="", server_default="")

    # This field is set to True when an owner chooses to not renew access in the Expiring Access workflow
    should_expire: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=expression.false(), default=False
    )

    # See more details on specifying alternative join conditions for relationships at
    # https://docs.sqlalchemy.org/en/14/orm/join_conditions.html#specifying-alternate-join-conditions
    role_group: Mapped["RoleGroup"] = relationship(
        "RoleGroup",
        back_populates="all_role_associated_group_mappings",
        foreign_keys=[role_group_id],
        lazy="raise_on_sql",
    )
    active_role_group: Mapped["RoleGroup"] = relationship(
        "RoleGroup",
        primaryjoin="and_(remote(OktaGroup.id) == RoleGroupMap.role_group_id, OktaGroup.deleted_at.is_(None))",
        back_populates="active_role_associated_group_mappings",
        foreign_keys=[role_group_id],
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        back_populates="all_role_mappings",
        foreign_keys=[group_id],
        lazy="raise_on_sql",
    )
    active_group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        primaryjoin="and_(OktaGroup.id == RoleGroupMap.group_id, OktaGroup.deleted_at.is_(None))",
        back_populates="active_role_mappings",
        foreign_keys=[group_id],
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_group_memberships_and_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember", back_populates="role_group_mapping", lazy="raise_on_sql"
    )
    active_group_memberships_and_ownerships: Mapped[list[OktaUserGroupMember]] = relationship(
        "OktaUserGroupMember",
        primaryjoin="and_(RoleGroupMap.id == OktaUserGroupMember.role_group_map_id, "
        "or_(OktaUserGroupMember.ended_at.is_(None), OktaUserGroupMember.ended_at > func.now()))",
        back_populates="active_role_group_mapping",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    created_actor: Mapped[OktaUser] = relationship(
        "OktaUser", foreign_keys=[created_actor_id], lazy="raise_on_sql", viewonly=True
    )

    ended_actor: Mapped[OktaUser] = relationship(
        "OktaUser", foreign_keys=[ended_actor_id], lazy="raise_on_sql", viewonly=True
    )

    role_request: Mapped["RoleRequest"] = relationship(
        "RoleRequest",
        back_populates="approved_membership",
        lazy="raise_on_sql",
        uselist=False,
    )

    @validates("group")
    def validate_group(self, key: str, group: OktaGroup) -> OktaGroup:
        if group.type == RoleGroup.__mapper_args__["polymorphic_identity"]:
            raise ValueError("Roles cannot contain Role Groups as a member of their list of Groups")
        return group


class RoleGroup(OktaGroup):
    ROLE_GROUP_NAME_PREFIX = "Role-"

    __tablename__ = "role_group"
    id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"), primary_key=True)

    # See more details on specifying alternative join conditions for relationships at
    # https://docs.sqlalchemy.org/en/14/orm/join_conditions.html#specifying-alternate-join-conditions
    all_role_associated_group_mappings: Mapped[list[RoleGroupMap]] = relationship(
        "RoleGroupMap",
        back_populates="role_group",
        foreign_keys="RoleGroupMap.role_group_id",
        lazy="raise_on_sql",
    )
    active_role_associated_group_mappings: Mapped[list[RoleGroupMap]] = relationship(
        "RoleGroupMap",
        primaryjoin="and_(OktaGroup.id == foreign(RoleGroupMap.role_group_id), "
        "or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))",
        back_populates="active_role_group",
        foreign_keys="RoleGroupMap.role_group_id",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_role_associated_group_member_mappings: Mapped[list[RoleGroupMap]] = relationship(
        "RoleGroupMap",
        primaryjoin="and_(RoleGroup.id == foreign(RoleGroupMap.role_group_id), "
        "RoleGroupMap.is_owner.is_(False), "
        "or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    active_role_associated_group_owner_mappings: Mapped[list[RoleGroupMap]] = relationship(
        "RoleGroupMap",
        primaryjoin="and_(RoleGroup.id == foreign(RoleGroupMap.role_group_id), "
        "RoleGroupMap.is_owner.is_(True), "
        "or_(RoleGroupMap.ended_at.is_(None), RoleGroupMap.ended_at > func.now()))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    __mapper_args__ = {  # noqa: RUF012 - DeclarativeBase types it as an instance attribute, so not a ClassVar
        "polymorphic_identity": "role_group",
    }


class AppGroup(OktaGroup):
    APP_GROUP_NAME_PREFIX = "App-"
    APP_NAME_GROUP_NAME_SEPARATOR = "-"
    APP_OWNERS_GROUP_NAME_SUFFIX = "Owners"

    @classmethod
    def prefix_for(cls, app_name: str) -> str:
        """The prefix every app group of the app named `app_name` carries, such as "App-Wiki-"."""
        return f"{cls.APP_GROUP_NAME_PREFIX}{app_name}{cls.APP_NAME_GROUP_NAME_SEPARATOR}"

    @classmethod
    def owners_group_name_for(cls, app_name: str) -> str:
        """The name of the owners group of the app named `app_name`, such as "App-Wiki-Owners"."""
        return f"{cls.prefix_for(app_name)}{cls.APP_OWNERS_GROUP_NAME_SUFFIX}"

    __tablename__ = "app_group"
    id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"), primary_key=True)

    # Indexed for the lookups of an app's groups and its owners group, which
    # Postgres would otherwise seq-scan (it does not index FK columns).
    app_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("app.id"), nullable=False, index=True)
    # Is this group the app owner group and can administer the app and other app groups?
    # Membership to an app onwer group implicitly grants group owner permissions on the
    # group to administer and manage membership of the app owner group
    is_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=expression.false(), default=False)

    app: Mapped["App"] = relationship("App", back_populates="app_groups", lazy="raise_on_sql")

    __mapper_args__ = {  # noqa: RUF012 - DeclarativeBase types it as an instance attribute, so not a ClassVar
        "polymorphic_identity": "app_group",
    }

    # NOTE: do not add an @validates("name") hook here — `name` is mapped on the
    # OktaGroup base mapper, so with joined-table inheritance a subclass validator
    # never fires. The "App-{app name}-" prefix rule is enforced in the operations
    # layer instead (CreateGroup and ModifyGroupDetails).


class App(Base):
    ACCESS_APP_RESERVED_NAME = settings.APP_NAME

    # A 20 character random string like Okta IDs
    id: Mapped[str] = mapped_column(Unicode(20), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    name: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    description: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    # Optional plugin ID for managing app group lifecycle
    app_group_lifecycle_plugin: Mapped[str | None] = mapped_column(Unicode(255))

    # The service principal whose approved request created this app, if any.
    created_by_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))

    # A JSON field for App plugin integrations in the form of {"unique_plugin_name": plugin_data }
    # https://github.com/edelooff/sqlalchemy-json
    # https://amercader.net/blog/beware-of-json-fields-in-sqlalchemy/
    plugin_data: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(dbtype=JSON().with_variant(JSONB, "postgresql"), nested=True),
        nullable=False,
        server_default="{}",
    )

    app_groups: Mapped[list[AppGroup]] = relationship("AppGroup", back_populates="app", lazy="raise_on_sql")

    active_app_groups: Mapped[list[AppGroup]] = relationship(
        "AppGroup",
        primaryjoin="and_(App.id == AppGroup.app_id, AppGroup.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
        order_by="AppGroup.name",
    )

    active_owner_app_groups: Mapped[list[AppGroup]] = relationship(
        "AppGroup",
        primaryjoin="and_(App.id == AppGroup.app_id, AppGroup.deleted_at.is_(None), AppGroup.is_owner.is_(True))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
        order_by="AppGroup.name",
    )

    active_non_owner_app_groups: Mapped[list[AppGroup]] = relationship(
        "AppGroup",
        primaryjoin="and_(App.id == AppGroup.app_id, AppGroup.deleted_at.is_(None), AppGroup.is_owner.is_(False))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
        order_by="AppGroup.name",
    )

    all_app_tags: Mapped[list["AppTagMap"]] = relationship(
        "AppTagMap",
        back_populates="app",
        lazy="raise_on_sql",
    )
    active_app_tags: Mapped[list["AppTagMap"]] = relationship(
        "AppTagMap",
        primaryjoin="and_(App.id == AppTagMap.app_id, "
        "or_(AppTagMap.ended_at.is_(None), AppTagMap.ended_at > func.now()))",
        back_populates="active_app",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )


# Use StrEnum to make it JSON serializable
class AccessRequestStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class AccessRequest(Base):
    # A 20 character random string like Okta IDs
    id: Mapped[str] = mapped_column(Unicode(20), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    status: Mapped[AccessRequestStatus] = mapped_column(
        Enum(AccessRequestStatus),
        nullable=False,
        default=AccessRequestStatus.PENDING,
    )

    requester_user_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    requested_group_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"))
    request_ownership: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    request_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    request_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    resolver_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    resolution_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    approval_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    # See https://stackoverflow.com/a/60840921
    approved_membership_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("okta_user_group_member.id"),
    )

    requester: Mapped[OktaUser] = relationship(
        "OktaUser",
        back_populates="all_access_requests",
        foreign_keys=[requester_user_id],
        lazy="raise_on_sql",
    )

    active_requester: Mapped[OktaUser] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == AccessRequest.requester_user_id, OktaUser.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    requested_group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        back_populates="all_access_requests",
        foreign_keys=[requested_group_id],
        lazy="raise_on_sql",
    )

    active_requested_group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        primaryjoin="and_(OktaGroup.id == AccessRequest.requested_group_id, OktaGroup.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    resolver: Mapped[OktaUser] = relationship(
        "OktaUser",
        back_populates="all_resolved_access_requests",
        foreign_keys=[resolver_user_id],
        lazy="raise_on_sql",
    )

    active_resolver: Mapped[OktaUser] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == AccessRequest.resolver_user_id, OktaUser.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
    )

    approved_membership: Mapped[OktaUserGroupMember] = relationship(
        "OktaUserGroupMember",
        back_populates="access_request",
        foreign_keys=[approved_membership_id],
        lazy="raise_on_sql",
    )


class RoleRequest(Base):
    # A 20 character random string like Okta IDs
    id: Mapped[str] = mapped_column(Unicode(20), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    status: Mapped[AccessRequestStatus] = mapped_column(
        Enum(AccessRequestStatus),
        nullable=False,
        default=AccessRequestStatus.PENDING,
    )

    # must be an owner of the role
    requester_user_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    # role to be added to the requested group
    requester_role_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"))
    requested_group_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"))
    request_ownership: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    request_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    request_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    resolver_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    resolution_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    approval_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    # See https://stackoverflow.com/a/60840921
    approved_membership_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("role_group_map.id"),
    )

    requester: Mapped[OktaUser] = relationship(
        "OktaUser",
        primaryjoin="OktaUser.id == RoleRequest.requester_user_id",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    active_requester: Mapped[OktaUser] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == RoleRequest.requester_user_id, OktaUser.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    requester_role: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        back_populates="all_role_requests_from",
        foreign_keys=[requester_role_id],
        lazy="raise_on_sql",
    )

    active_requester_role: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        primaryjoin="and_(OktaGroup.id == RoleRequest.requested_group_id, OktaGroup.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    requested_group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        back_populates="all_role_requests_to",
        foreign_keys=[requested_group_id],
        lazy="raise_on_sql",
    )

    active_requested_group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        primaryjoin="and_(OktaGroup.id == RoleRequest.requested_group_id, OktaGroup.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    resolver: Mapped[OktaUser] = relationship(
        "OktaUser",
        back_populates="all_resolved_role_requests",
        foreign_keys=[resolver_user_id],
        lazy="raise_on_sql",
    )

    active_resolver: Mapped[OktaUser] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == RoleRequest.resolver_user_id, OktaUser.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
    )

    approved_membership: Mapped[RoleGroupMap] = relationship(
        "RoleGroupMap",
        back_populates="role_request",
        foreign_keys=[approved_membership_id],
        lazy="raise_on_sql",
    )


_EMPTY_GRANTS = '{"owner_user_ids": [], "owner_role_ids": [], "member_user_ids": [], "member_role_ids": []}'


class RequestedByMixin:
    """Who filed a request: exactly one of a user and a service principal.

    For a request model that declares `requester_user_id` and
    `requester_service_principal_id`.
    """

    if TYPE_CHECKING:
        requester_user_id: Mapped[str | None]
        requester_service_principal_id: Mapped[str | None]

    @property
    def requester_id(self) -> str:
        """The id of the user or service principal that filed the request."""
        requester_id = self.requester_user_id or self.requester_service_principal_id
        assert requester_id is not None
        return requester_id

    @hybrid_method
    def is_requested_by(self, caller_id: str | None) -> bool:
        """Whether `caller_id` (a user or service principal id) filed the request.

        On the class, the same test as a SQL expression for a query's filter.
        """
        return caller_id is not None and caller_id == self.requester_id

    @is_requested_by.expression
    @classmethod
    def _is_requested_by_expression(cls, caller_id: str | None) -> ColumnElement[bool]:
        """`is_requested_by` as a SQL expression."""
        return or_(cls.requester_user_id == caller_id, cls.requester_service_principal_id == caller_id)


class GroupRequest(Base, RequestedByMixin):
    __table_args__ = (
        CheckConstraint(
            "(requester_user_id IS NULL) != (requester_service_principal_id IS NULL)",
            name="exactly_one_requester",
        ),
    )

    # A 20 character random string like Okta IDs
    id: Mapped[str] = mapped_column(Unicode(20), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    status: Mapped[AccessRequestStatus] = mapped_column(
        Enum(AccessRequestStatus),
        nullable=False,
        default=AccessRequestStatus.PENDING,
    )

    # Exactly one of the two requester columns is set.
    requester_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    requester_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))
    # https://developer.okta.com/docs/reference/api/groups/#default-profile-properties
    requested_group_name: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    requested_group_description: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    requested_group_type: Mapped[str] = mapped_column(Unicode(50), nullable=False)
    requested_app_id: Mapped[str | None] = mapped_column(Unicode(20), ForeignKey("app.id"))
    requested_ownership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    # Tag ids
    requested_group_tags: Mapped[list[str]] = mapped_column(
        mutable_json_type(
            dbtype=JSON().with_variant(JSONB, "postgresql"),
            nested=True,
        ),
        nullable=False,
        default=list,
        server_default="[]",
    )
    # Plugin group config supplied with the request, in the same shape as a
    # group's plugin_data: {plugin_id: {configuration: {...}}}. No status is
    # stored -- the lifecycle hook populates that after the group is created.
    requested_plugin_data: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(
            dbtype=JSON().with_variant(JSONB, "postgresql"),
            nested=True,
        ),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    # Owners and members to grant on the new group.
    requested_grants: Mapped[NamedGrants] = mapped_column(
        NamedGrantsType(), nullable=False, default=NamedGrants, server_default=_EMPTY_GRANTS
    )
    # End date for the member grants; `requested_ownership_ending_at` covers the owner grants.
    requested_membership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    # Will also be used to populate owner access reason field
    request_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    # Why the named owners and members need their access; recorded as each grant's reason.
    access_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="", server_default="")

    # Since resolver can edit all fields before group is created, have 'resolved' version
    resolver_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    # Set instead of `resolver_user_id` when a service principal withdraws its own request.
    resolver_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))
    # https://developer.okta.com/docs/reference/api/groups/#default-profile-properties
    resolved_group_name: Mapped[str] = mapped_column(Unicode(255), nullable=False, default="")
    resolved_group_description: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    resolved_group_type: Mapped[str] = mapped_column(Unicode(50), nullable=False, default="")
    resolved_app_id: Mapped[str | None] = mapped_column(Unicode(20), ForeignKey("app.id"))
    resolved_ownership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    # Tag ids
    resolved_group_tags: Mapped[list[str]] = mapped_column(
        mutable_json_type(
            dbtype=JSON().with_variant(JSONB, "postgresql"),
            nested=True,
        ),
        nullable=False,
        default=list,
        server_default="[]",
    )
    # Resolver-editable copy of the plugin config; applied (falling back to
    # requested_plugin_data) to the AppGroup created on approval.
    resolved_plugin_data: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(
            dbtype=JSON().with_variant(JSONB, "postgresql"),
            nested=True,
        ),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    # The owners and members granted on approval; empty until then.
    resolved_grants: Mapped[NamedGrants] = mapped_column(
        NamedGrantsType(), nullable=False, default=NamedGrants, server_default=_EMPTY_GRANTS
    )
    resolved_membership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    # The access justification the approval applied: the approver's, or the request's.
    resolved_access_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="", server_default="")
    resolution_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    approved_group_id: Mapped[str | None] = mapped_column(
        Unicode(50),
        ForeignKey("okta_group.id"),
    )

    requester: Mapped[OktaUser | None] = relationship(
        "OktaUser",
        primaryjoin="OktaUser.id == GroupRequest.requester_user_id",
        viewonly=True,
        lazy="raise_on_sql",
    )

    active_requester: Mapped[OktaUser | None] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == GroupRequest.requester_user_id, OktaUser.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
    )

    requester_service_principal: Mapped[Optional["ServicePrincipal"]] = relationship(
        "ServicePrincipal",
        primaryjoin="ServicePrincipal.id == GroupRequest.requester_service_principal_id",
        viewonly=True,
        lazy="raise_on_sql",
    )

    resolver: Mapped[OktaUser] = relationship(
        "OktaUser",
        back_populates="all_resolved_group_requests",
        foreign_keys=[resolver_user_id],
        lazy="raise_on_sql",
    )

    active_resolver: Mapped[OktaUser] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == GroupRequest.resolver_user_id, OktaUser.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
    )

    resolver_service_principal: Mapped[Optional["ServicePrincipal"]] = relationship(
        "ServicePrincipal",
        primaryjoin="ServicePrincipal.id == GroupRequest.resolver_service_principal_id",
        viewonly=True,
        lazy="raise_on_sql",
    )

    approved_group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        back_populates="group_request",
        foreign_keys=[approved_group_id],
        lazy="raise_on_sql",
    )

    requested_app: Mapped[Optional["App"]] = relationship(
        "App",
        foreign_keys=[requested_app_id],
    )


class AppRequest(Base, RequestedByMixin):
    """A request to create an app, with its owners and initial app groups.

    Approved by Access admins (or a conditional-access plugin). The requester is
    a user or a service principal; exactly one of the requester columns is set.
    """

    __table_args__ = (
        CheckConstraint(
            "(requester_user_id IS NULL) != (requester_service_principal_id IS NULL)",
            name="exactly_one_requester",
        ),
    )

    # A 20 character random string like Okta IDs
    id: Mapped[str] = mapped_column(Unicode(20), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    status: Mapped[AccessRequestStatus] = mapped_column(
        Enum(AccessRequestStatus),
        nullable=False,
        default=AccessRequestStatus.PENDING,
    )

    requester_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    requester_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))

    requested_app_name: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    requested_app_description: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    # Tag ids
    requested_app_tags: Mapped[list[str]] = mapped_column(
        mutable_json_type(dbtype=JSON().with_variant(JSONB, "postgresql"), nested=True),
        nullable=False,
        default=list,
        server_default="[]",
    )
    # The app's owners, who own its owners group, and that group's members.
    requested_owners_group: Mapped[NamedGrants] = mapped_column(
        NamedGrantsType(), nullable=False, default=NamedGrants, server_default=_EMPTY_GRANTS
    )
    # Initial app groups, each {"name", "description", "grants"}, with "grants" a `NamedGrants`.
    requested_app_groups: Mapped[list[dict[str, Any]]] = mapped_column(
        mutable_json_type(dbtype=JSON().with_variant(JSONB, "postgresql"), nested=True),
        nullable=False,
        default=list,
        server_default="[]",
    )
    # End dates for the owner grants (including the app's owners) and the member grants.
    requested_ownership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    requested_membership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    # The app's group lifecycle plugin and its app-level config.
    requested_app_group_lifecycle_plugin: Mapped[str | None] = mapped_column(Unicode(255))
    requested_plugin_data: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(dbtype=JSON().with_variant(JSONB, "postgresql"), nested=True),
        nullable=False,
        default=dict,
        server_default="{}",
    )
    request_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    # Why the named owners and members need their access; recorded as each grant's reason.
    access_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="", server_default="")

    resolver_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    # Set instead of `resolver_user_id` when a service principal withdraws its own request.
    resolver_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))
    # The end dates the approval granted, after the approver's choice, any plugin
    # cap, and the app's tag limits.
    resolved_ownership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    resolved_membership_ending_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    resolution_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    approved_app_id: Mapped[str | None] = mapped_column(Unicode(20), ForeignKey("app.id"))

    requester: Mapped[OktaUser | None] = relationship(
        "OktaUser",
        primaryjoin="OktaUser.id == AppRequest.requester_user_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    requester_service_principal: Mapped[Optional["ServicePrincipal"]] = relationship(
        "ServicePrincipal",
        primaryjoin="ServicePrincipal.id == AppRequest.requester_service_principal_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    resolver: Mapped[OktaUser | None] = relationship(
        "OktaUser",
        primaryjoin="OktaUser.id == AppRequest.resolver_user_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    resolver_service_principal: Mapped[Optional["ServicePrincipal"]] = relationship(
        "ServicePrincipal",
        primaryjoin="ServicePrincipal.id == AppRequest.resolver_service_principal_id",
        viewonly=True,
        lazy="raise_on_sql",
    )


class DeletionRequest(Base, RequestedByMixin):
    """A request to delete a group or an app.

    Approved by anyone who could delete the target directly. The requester is a
    user or a service principal, and the target is a group or an app; exactly one
    column of each pair is set.
    """

    __table_args__ = (
        CheckConstraint(
            "(requester_user_id IS NULL) != (requester_service_principal_id IS NULL)",
            name="exactly_one_requester",
        ),
        CheckConstraint("(group_id IS NULL) != (app_id IS NULL)", name="exactly_one_target"),
    )

    # A 20 character random string like Okta IDs
    id: Mapped[str] = mapped_column(Unicode(20), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())
    status: Mapped[AccessRequestStatus] = mapped_column(
        Enum(AccessRequestStatus),
        nullable=False,
        default=AccessRequestStatus.PENDING,
    )

    requester_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    requester_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))
    # Indexed for closing a target's pending requests whenever it is deleted.
    group_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_group.id"), index=True)
    app_id: Mapped[str | None] = mapped_column(Unicode(20), ForeignKey("app.id"), index=True)
    request_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    resolver_user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    # Set instead of `resolver_user_id` when a service principal withdraws its own request.
    resolver_service_principal_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("service_principal.id"))
    resolution_reason: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    requester: Mapped[OktaUser | None] = relationship(
        "OktaUser",
        primaryjoin="OktaUser.id == DeletionRequest.requester_user_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    requester_service_principal: Mapped[Optional["ServicePrincipal"]] = relationship(
        "ServicePrincipal",
        primaryjoin="ServicePrincipal.id == DeletionRequest.requester_service_principal_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    resolver: Mapped[OktaUser | None] = relationship(
        "OktaUser",
        primaryjoin="OktaUser.id == DeletionRequest.resolver_user_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    resolver_service_principal: Mapped[Optional["ServicePrincipal"]] = relationship(
        "ServicePrincipal",
        primaryjoin="ServicePrincipal.id == DeletionRequest.resolver_service_principal_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    group: Mapped[OktaGroup | None] = relationship(
        "OktaGroup",
        primaryjoin="OktaGroup.id == DeletionRequest.group_id",
        viewonly=True,
        lazy="raise_on_sql",
    )
    app: Mapped[Optional["App"]] = relationship(
        "App",
        primaryjoin="App.id == DeletionRequest.app_id",
        viewonly=True,
        lazy="raise_on_sql",
    )


class PendingAppGroupDeletion(Base):
    """A deleted app group whose `group_deleted` lifecycle hook has not yet succeeded.

    Written in the same transaction as the soft delete and removed once the hook succeeds, so
    `access sync-app-groups` can retry the hook with the plugin and members it would have received.
    """

    group_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"), primary_key=True)
    plugin_id: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    member_ids: Mapped[list[str]] = mapped_column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())


class TagConstraint:
    """How one tag constraint is validated and combined across tags.

    The words for a constraint live in the frontend (`src/constraintCopy.ts`),
    which composes them from the tag's scope and value; the key in
    `Tag.CONSTRAINTS` is the stable identifier both sides share.

    Args:
        validator: Whether a stored value is a legal setting for this constraint.
        coalesce: Folds two tags' values for this constraint into the one that
            applies: the tighter limit, or the logical OR of two flags.
    """

    def __init__(
        self,
        validator: Callable[[Any], bool],
        coalesce: Callable[[Any, Any], Any],
    ):
        self.validator = validator
        self.coalesce = coalesce


class Tag(Base):
    MEMBER_TIME_LIMIT_CONSTRAINT_KEY = "member_time_limit"
    OWNER_TIME_LIMIT_CONSTRAINT_KEY = "owner_time_limit"
    REQUIRE_MEMBER_REASON_CONSTRAINT_KEY = "require_member_reason"
    REQUIRE_OWNER_REASON_CONSTRAINT_KEY = "require_owner_reason"
    DISALLOW_SELF_ADD_MEMBERSHIP_CONSTRAINT_KEY = "disallow_self_add_membership"
    DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY = "disallow_self_add_ownership"
    CONSTRAINTS: ClassVar[dict[str, TagConstraint]] = {
        MEMBER_TIME_LIMIT_CONSTRAINT_KEY: TagConstraint(
            validator=lambda value: isinstance(value, int) and value > 0,
            coalesce=lambda a, b: min(a, b),
        ),
        OWNER_TIME_LIMIT_CONSTRAINT_KEY: TagConstraint(
            validator=lambda value: isinstance(value, int) and value > 0,
            coalesce=lambda a, b: min(a, b),
        ),
        REQUIRE_MEMBER_REASON_CONSTRAINT_KEY: TagConstraint(
            validator=lambda value: isinstance(value, bool),
            coalesce=lambda a, b: a or b,
        ),
        REQUIRE_OWNER_REASON_CONSTRAINT_KEY: TagConstraint(
            validator=lambda value: isinstance(value, bool),
            coalesce=lambda a, b: a or b,
        ),
        DISALLOW_SELF_ADD_MEMBERSHIP_CONSTRAINT_KEY: TagConstraint(
            validator=lambda value: isinstance(value, bool),
            coalesce=lambda a, b: a or b,
        ),
        DISALLOW_SELF_ADD_OWNERSHIP_CONSTRAINT_KEY: TagConstraint(
            validator=lambda value: isinstance(value, bool),
            coalesce=lambda a, b: a or b,
        ),
    }

    id: Mapped[str] = mapped_column(Unicode(50), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    name: Mapped[str] = mapped_column(Unicode(255), nullable=False)
    description: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")

    enabled: Mapped[bool] = mapped_column(Boolean(), nullable=False, default=True)

    # Whether this tag's constraints reach roles associated with a tagged group.
    # Distinct from `enabled`: `enabled=False` turns the tag off everywhere,
    # whereas this only stops propagation. On unless an operator opts out, so a
    # tag constrains every path to the access it governs by default.
    propagate_to_roles: Mapped[bool] = mapped_column(
        Boolean(), nullable=False, default=True, server_default=expression.true()
    )

    # Field containing additional data about externally managed groups
    constraints: Mapped[dict[str, Any]] = mapped_column(
        mutable_json_type(
            dbtype=JSON().with_variant(JSONB, "postgresql"),
            nested=True,
        ),
        nullable=False,
        server_default="{}",
    )

    all_group_tags: Mapped[list["OktaGroupTagMap"]] = relationship(
        "OktaGroupTagMap",
        back_populates="tag",
        lazy="raise_on_sql",
    )
    active_group_tags: Mapped[list["OktaGroupTagMap"]] = relationship(
        "OktaGroupTagMap",
        primaryjoin="and_(Tag.id == OktaGroupTagMap.tag_id, "
        "or_(OktaGroupTagMap.ended_at.is_(None), OktaGroupTagMap.ended_at > func.now()))",
        back_populates="active_tag",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    all_app_tags: Mapped[list["AppTagMap"]] = relationship(
        "AppTagMap",
        back_populates="tag",
        lazy="raise_on_sql",
    )
    active_app_tags: Mapped[list["AppTagMap"]] = relationship(
        "AppTagMap",
        primaryjoin="and_(Tag.id == AppTagMap.tag_id, "
        "or_(AppTagMap.ended_at.is_(None), AppTagMap.ended_at > func.now()))",
        back_populates="active_tag",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )


class OktaGroupTagMap(Base):
    # See https://stackoverflow.com/a/60840921
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        autoincrement=True,
        primary_key=True,
    )
    tag_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("tag.id"))
    group_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("okta_group.id"))
    # If this tag is via a AppTagMap
    # See https://stackoverflow.com/a/60840921
    app_tag_map_id: Mapped[int | None] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("app_tag_map.id"),
    )

    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    ended_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    tag: Mapped[Tag] = relationship(
        "Tag",
        back_populates="all_group_tags",
        foreign_keys=[tag_id],
        lazy="raise_on_sql",
    )
    active_tag: Mapped[Tag] = relationship(
        "Tag",
        primaryjoin="and_(Tag.id == OktaGroupTagMap.tag_id, Tag.deleted_at.is_(None))",
        back_populates="active_group_tags",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    enabled_active_tag: Mapped[Tag] = relationship(
        "Tag",
        primaryjoin="and_(Tag.id == OktaGroupTagMap.tag_id, Tag.deleted_at.is_(None), Tag.enabled.is_(True))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        back_populates="all_group_tags",
        lazy="raise_on_sql",
    )
    active_group: Mapped[OktaGroup] = relationship(
        "OktaGroup",
        primaryjoin="and_(OktaGroup.id == OktaGroupTagMap.group_id, OktaGroup.deleted_at.is_(None))",
        back_populates="active_group_tags",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    app_tag_mapping: Mapped["AppTagMap"] = relationship(
        "AppTagMap",
        back_populates="group_tag_mappings",
        foreign_keys=[app_tag_map_id],
        lazy="raise_on_sql",
    )
    active_app_tag_mapping: Mapped["AppTagMap"] = relationship(
        "AppTagMap",
        primaryjoin="and_(AppTagMap.id == OktaGroupTagMap.app_tag_map_id, "
        "or_(AppTagMap.ended_at.is_(None), AppTagMap.ended_at > func.now()))",
        back_populates="active_group_tag_mappings",
        foreign_keys=[app_tag_map_id],
        viewonly=True,
        lazy="raise_on_sql",
    )


class AppTagMap(Base):
    # See https://stackoverflow.com/a/60840921
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        autoincrement=True,
        primary_key=True,
    )
    tag_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("tag.id"))
    app_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("app.id"))

    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    ended_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    tag: Mapped[Tag] = relationship(
        "Tag",
        back_populates="all_app_tags",
        foreign_keys=[tag_id],
        lazy="raise_on_sql",
    )
    active_tag: Mapped[Tag] = relationship(
        "Tag",
        primaryjoin="and_(Tag.id == AppTagMap.tag_id, Tag.deleted_at.is_(None))",
        back_populates="active_app_tags",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )
    enabled_active_tag: Mapped[Tag] = relationship(
        "Tag",
        primaryjoin="and_(Tag.id == AppTagMap.tag_id, Tag.deleted_at.is_(None), Tag.enabled.is_(True))",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    app: Mapped[App] = relationship(
        "App",
        back_populates="all_app_tags",
        lazy="raise_on_sql",
    )
    active_app: Mapped[App] = relationship(
        "App",
        primaryjoin="and_(App.id == AppTagMap.app_id, App.deleted_at.is_(None))",
        back_populates="active_app_tags",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )

    group_tag_mappings: Mapped[list[OktaGroupTagMap]] = relationship(
        "OktaGroupTagMap", back_populates="app_tag_mapping", lazy="raise_on_sql"
    )
    active_group_tag_mappings: Mapped[list[OktaGroupTagMap]] = relationship(
        "OktaGroupTagMap",
        primaryjoin="and_(AppTagMap.id == OktaGroupTagMap.app_tag_map_id, "
        "or_(OktaGroupTagMap.ended_at.is_(None), OktaGroupTagMap.ended_at > func.now()))",
        back_populates="active_app_tag_mapping",
        viewonly=True,
        lazy="raise_on_sql",
        innerjoin=True,
    )


class ServicePrincipalProvider(StrEnum):
    CLOUDFLARE = "cloudflare"


class ServicePrincipal(Base):
    """A non-human API caller authenticated by an external identity provider.

    Service principals are never users: they have no `okta_user` row, so they
    never appear in a membership or ownership record and fail every ownership
    and admin check.
    """

    ID_PREFIX = "sp_"

    @classmethod
    def is_service_principal_id(cls, caller_id: str | None) -> bool:
        """Whether `caller_id` is a service principal id rather than a user id."""
        return caller_id is not None and caller_id.startswith(cls.ID_PREFIX)

    # `ID_PREFIX` followed by random characters, so a service principal id can
    # never equal an Okta user id.
    id: Mapped[str] = mapped_column(Unicode(50), primary_key=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        NaiveUTCDateTime(), nullable=False, default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(NaiveUTCDateTime())

    display_name: Mapped[str] = mapped_column(Unicode(100), nullable=False)
    description: Mapped[str] = mapped_column(Unicode(1024), nullable=False, default="")
    provider: Mapped[ServicePrincipalProvider] = mapped_column(Enum(ServicePrincipalProvider), nullable=False)
    # The provider's identifier for the caller, e.g. a Cloudflare service token's client ID.
    subject: Mapped[str] = mapped_column(Unicode(255), nullable=False)

    __table_args__ = (
        Index(
            "idx_service_principal_provider_subject",
            "provider",
            "subject",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
    )

    owners: Mapped[list["ServicePrincipalOwner"]] = relationship(
        "ServicePrincipalOwner",
        back_populates="service_principal",
        cascade="all, delete-orphan",
        lazy="raise_on_sql",
    )


class ServicePrincipalOwner(Base):
    """A user or role accountable for a service principal.

    Informational only: nothing in Access authorizes from this table.
    """

    # See https://stackoverflow.com/a/60840921
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        autoincrement=True,
        primary_key=True,
    )
    service_principal_id: Mapped[str] = mapped_column(Unicode(50), ForeignKey("service_principal.id"), nullable=False)
    user_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("okta_user.id"))
    role_group_id: Mapped[str | None] = mapped_column(Unicode(50), ForeignKey("role_group.id"))
    created_at: Mapped[datetime] = mapped_column(NaiveUTCDateTime(), nullable=False, default=func.now())

    __table_args__ = (
        CheckConstraint(
            "(user_id IS NULL) != (role_group_id IS NULL)",
            name="exactly_one_owner",
        ),
    )

    service_principal: Mapped[ServicePrincipal] = relationship(
        "ServicePrincipal",
        back_populates="owners",
        lazy="raise_on_sql",
    )
    active_user: Mapped[OktaUser | None] = relationship(
        "OktaUser",
        primaryjoin="and_(OktaUser.id == ServicePrincipalOwner.user_id, OktaUser.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
    )
    active_role_group: Mapped[RoleGroup | None] = relationship(
        "RoleGroup",
        primaryjoin="and_(RoleGroup.id == ServicePrincipalOwner.role_group_id, RoleGroup.deleted_at.is_(None))",
        viewonly=True,
        lazy="raise_on_sql",
    )
