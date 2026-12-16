"""Seed a fresh SQLite database with the fixed data set the visual diff renders.

Usage: python seed.py <sqlite-file> <anchor-iso-datetime>

Run with the `api` package of the checkout being rendered on PYTHONPATH, so each side of the
diff builds its schema from its own models. Both sides are seeded by this one script, so it
sticks to columns that are stable across versions.

The data gives every page something realistic to show at every width: long names, groups with
many members, access granted directly and through roles, access ending soon or already ended, a
deleted user and group, a disabled tag, and access, role and group requests in every state. The
current user (`adminEmail` in fixtures.json) is an Access admin who also owns groups and a role
and has pending requests of their own, so pages render the approver, owner and requester views.

Ids are derived from names, except the requests', which come from fixtures.json. fixtures.json
lists every id the Playwright spec builds a URL from, and seeding fails if one of them was not
created. Every timestamp is an offset from the anchor rather than from the wall clock, so the
two sides hold identical rows and, with the browser clock frozen relative to the same anchor,
render identical relative dates. Nothing here talks to Okta.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

import api.models as _models
from api.extensions import Base
from api.models import (
    AccessRequest,
    AccessRequestStatus,
    App,
    AppGroup,
    AppTagMap,
    GroupRequest,
    OktaGroup,
    OktaGroupTagMap,
    OktaUser,
    OktaUserGroupMember,
    RoleGroup,
    RoleGroupMap,
    RoleRequest,
    Tag,
)

# Models the merge base may not have yet; their rows are seeded only on a side that does.
ServicePrincipal: Any = getattr(_models, "ServicePrincipal", None)
ServicePrincipalOwner: Any = getattr(_models, "ServicePrincipalOwner", None)
ServicePrincipalProvider: Any = getattr(_models, "ServicePrincipalProvider", None)
AppRequest: Any = getattr(_models, "AppRequest", None)
DeletionRequest: Any = getattr(_models, "DeletionRequest", None)
NamedGrants: Any = getattr(_models, "NamedGrants", None)

FIXTURES = json.loads((Path(__file__).parent / "fixtures.json").read_text())
# pages.spec.ts freezes the browser clock this long after the anchor, so the seed's "now" is the
# moment the pages show.
CLOCK_OFFSET = timedelta(hours=12)


def _slug(name: str) -> str:
    """Lower-case a name and hyphenate its spaces, for ids derived from names."""
    return name.lower().replace(" ", "-")


def _stamps(at: datetime) -> dict[str, datetime]:
    """Return created and updated timestamps that are both `at`."""
    return {"created_at": at, "updated_at": at}


def _app_group(app: str, suffix: str = AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX) -> str:
    """Return the name of an app's group with this suffix; its owners group by default."""
    return f"{AppGroup.APP_GROUP_NAME_PREFIX}{app}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{suffix}"


@dataclass
class _Seeder:
    """Collects the rows to insert, in foreign-key order, and looks entities up by name."""

    now: datetime
    users: dict[str, OktaUser] = field(default_factory=dict)
    groups: dict[str, OktaGroup] = field(default_factory=dict)
    apps: dict[str, App] = field(default_factory=dict)
    tags: dict[str, Tag] = field(default_factory=dict)
    rows: list[Any] = field(default_factory=list)
    # Integer keys for the mapping tables, assigned here so a row can refer to another before
    # either is inserted, and so both sides number them identically.
    _ids: dict[type, Iterator[int]] = field(default_factory=dict)

    def ago(self, **kwargs: float) -> datetime:
        """Return the time this long before the moment the pages show."""
        return self.now - timedelta(**kwargs)

    def ahead(self, **kwargs: float) -> datetime:
        """Return the time this long after the moment the pages show."""
        return self.now + timedelta(**kwargs)

    def _next_id(self, model: type) -> int:
        """Return the next integer key for a mapping table."""
        return next(self._ids.setdefault(model, count(1)))

    def add(self, row: Any) -> Any:
        """Queue a row for insertion and return it."""
        self.rows.append(row)
        return row

    def user(self, first: str, last: str, *, email: str | None = None, **profile: str) -> OktaUser:
        """Add a person. Each `profile` keyword becomes an Okta profile attribute, underscores as spaces."""
        name = f"{first} {last}"
        user = self.add(
            OktaUser(
                id=f"user-{_slug(name)}",
                email=email or f"{_slug(first)}.{_slug(last)}@example.com",
                first_name=first,
                last_name=last,
                display_name=name,
                profile={key.replace("_", " "): value for key, value in profile.items()},
                **_stamps(self.ago(days=400)),
            )
        )
        self.users[name] = user
        return user

    def group(self, name: str, description: str) -> OktaGroup:
        """Add a plain group."""
        group = self.add(
            OktaGroup(
                id=f"group-{_slug(name)}",
                type="okta_group",
                name=name,
                description=description,
                **_stamps(self.ago(days=300)),
            )
        )
        self.groups[name] = group
        return group

    def role(self, name: str, description: str) -> RoleGroup:
        """Add a role."""
        role = self.add(
            RoleGroup(id=f"group-{_slug(name)}", name=name, description=description, **_stamps(self.ago(days=300)))
        )
        self.groups[name] = role
        return role

    def app(self, name: str, description: str, groups: dict[str, str]) -> App:
        """Add an app, its owners group, and one app group per `groups` entry (name suffix to description)."""
        app = self.add(App(id=f"app-{_slug(name)}", name=name, description=description, **_stamps(self.ago(days=300))))
        self.apps[name] = app
        suffixes = {AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX: f"Owners of the {name} app", **groups}
        for suffix, group_description in suffixes.items():
            group_name = _app_group(name, suffix)
            self.groups[group_name] = self.add(
                AppGroup(
                    id=f"group-{_slug(group_name)}",
                    name=group_name,
                    description=group_description,
                    app_id=app.id,
                    is_owner=suffix == AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX,
                    **_stamps(self.ago(days=300)),
                )
            )
        return app

    def tag(self, name: str, description: str, constraints: dict[str, Any], *, enabled: bool = True) -> Tag:
        """Add a tag."""
        tag = self.add(
            Tag(
                id=f"tag-{_slug(name)}",
                name=name,
                description=description,
                constraints=constraints,
                enabled=enabled,
                **_stamps(self.ago(days=200)),
            )
        )
        self.tags[name] = tag
        return tag

    def tag_group(self, tag: str, group: str) -> None:
        """Tag a group directly."""
        self.add(
            OktaGroupTagMap(
                id=self._next_id(OktaGroupTagMap),
                tag_id=self.tags[tag].id,
                group_id=self.groups[group].id,
                **_stamps(self.ago(days=100)),
            )
        )

    def tag_app(self, tag: str, app: str) -> None:
        """Tag an app, and through it each of its groups."""
        app_tag = self.add(
            AppTagMap(
                id=self._next_id(AppTagMap),
                tag_id=self.tags[tag].id,
                app_id=self.apps[app].id,
                **_stamps(self.ago(days=100)),
            )
        )
        for group in list(self.groups.values()):
            if isinstance(group, AppGroup) and group.app_id == app_tag.app_id:
                self.add(
                    OktaGroupTagMap(
                        id=self._next_id(OktaGroupTagMap),
                        tag_id=app_tag.tag_id,
                        group_id=group.id,
                        app_tag_map_id=app_tag.id,
                        **_stamps(self.ago(days=100)),
                    )
                )

    def access(
        self,
        user: str,
        group: str,
        *,
        owner: bool = False,
        started: datetime | None = None,
        ends: datetime | None = None,
        added_by: str | None = None,
        reason: str = "",
        should_expire: bool = False,
        ended_by: str | None = None,
        role_map_id: int | None = None,
    ) -> OktaUserGroupMember:
        """Give a person membership or ownership of a group or role."""
        return self.add(
            OktaUserGroupMember(
                id=self._next_id(OktaUserGroupMember),
                user_id=self.users[user].id,
                group_id=self.groups[group].id,
                is_owner=owner,
                ended_at=ends,
                created_actor_id=self.users[added_by].id if added_by else None,
                ended_actor_id=self.users[ended_by].id if ended_by else None,
                created_reason=reason,
                should_expire=should_expire,
                role_group_map_id=role_map_id,
                **_stamps(started or self.ago(days=90)),
            )
        )

    def role_access(
        self,
        role: str,
        group: str,
        *,
        owner: bool = False,
        ends: datetime | None = None,
        added_by: str | None = None,
        reason: str = "",
    ) -> None:
        """Add a role to a group, and give each of the role's current members the access it grants."""
        role_map = self.add(
            RoleGroupMap(
                id=self._next_id(RoleGroupMap),
                role_group_id=self.groups[role].id,
                group_id=self.groups[group].id,
                is_owner=owner,
                ended_at=ends,
                created_actor_id=self.users[added_by].id if added_by else None,
                created_reason=reason,
                **_stamps(self.ago(days=150)),
            )
        )
        role_members = [
            row
            for row in self.rows
            if isinstance(row, OktaUserGroupMember)
            and row.group_id == role_map.role_group_id
            and not row.is_owner
            and row.role_group_map_id is None
            and (row.ended_at is None or row.ended_at > self.now)
        ]
        for member in role_members:
            user = next(u for u in self.users.values() if u.id == member.user_id)
            self.access(
                user.display_name or "",
                group,
                owner=owner,
                started=self.ago(days=150),
                ends=min([e for e in (ends, member.ended_at) if e is not None], default=None),
                added_by=added_by,
                reason=reason,
                role_map_id=role_map.id,
            )


def _rows(anchor: datetime) -> list[Any]:
    """Build every row to insert, in foreign-key order."""
    s = _Seeder(now=anchor + CLOCK_OFFSET)
    ago, ahead = s.ago, s.ahead
    sre, security, backend, data_science = (
        f"{RoleGroup.ROLE_GROUP_NAME_PREFIX}{job}"
        for job in ("SRE", "Security-Engineer", "Backend-Engineer", "Data-Scientist")
    )

    # --- People -------------------------------------------------------------
    s.user(
        "Avery",
        "Admin",
        email=FIXTURES["adminEmail"],
        Title="Access Administrator",
        Department="IT",
        Pronouns="they/them",
    )
    s.user(
        "Priya",
        "Natarajan",
        Title="Staff Security Engineer",
        Department="Security",
        Team="Platform Security",
        Location="Remote, US",
        Employee_Type="Full-time",
        Pronouns="she/her",
        Name_Pronunciation="PREE-yah",
    )
    s.user("Carmen", "Liu", Title="Director, Security Engineering", Department="Security")
    s.user("Derek", "Morgan", Title="Security Engineer", Department="Security")
    s.user("Jamie", "Martinez", Title="Site Reliability Engineer", Department="Infrastructure")
    s.user("Amanda", "Phillips", Title="Data Analyst", Department="Data")
    s.user("Oluwaseun", "Adeyemi-Whitfield", Title="Senior Backend Engineer", Department="Engineering")
    s.user("Kai", "Nakamura", Title="Backend Engineer", Department="Engineering")
    s.user("Richard", "Ochoa", Title="Product Designer", Department="Design")
    s.user("Diana", "Garcia", Title="Site Reliability Engineer", Department="Infrastructure")
    s.user("Marco", "Serrano", Title="Engineering Manager", Department="Engineering")
    s.user("Brandon", "Bradley", Title="Site Reliability Engineer", Department="Infrastructure")
    s.user("Phillip", "Reese", Title="Support Engineer", Department="Support")
    s.user("Jesse", "Bishop", Title="Security Analyst", Department="Security")
    s.user("Gregory", "Perez", Title="Infrastructure Lead", Department="Infrastructure")
    s.user("Morgan", "Former", Title="Contractor", Department="Engineering").deleted_at = ago(days=20)
    s.users["Priya Natarajan"].manager_id = s.users["Carmen Liu"].id

    # --- Apps, groups and roles ---------------------------------------------
    s.app(App.ACCESS_APP_RESERVED_NAME, f"The {App.ACCESS_APP_RESERVED_NAME} Portal", {})
    s.app("Grafana", "Dashboards and alerting for infrastructure metrics.", {"Editors": "Can edit dashboards."})
    s.app(
        "Kubecost",
        "Kubernetes cost dashboards.",
        {"Viewers": "Read-only Kubecost.", "Admins": "Manage Kubecost settings and budgets."},
    )

    for name, description in [
        ("Engineering-Platform-Security", "Platform security engineers with access to security tooling and runbooks."),
        ("Prod-Kubernetes-Admins", "Break-glass admin access to production clusters."),
        ("Prod-Kubernetes-Readers", "Read-only production cluster access."),
        ("Data-Warehouse-Readers", "Read-only access to analytics datasets."),
        ("Design-Figma-Editors", "Editors for the shared design workspace."),
        ("Vault-Readers", "Read secrets metadata."),
        ("Grafana-Viewers", "Read-only dashboards."),
        ("PagerDuty-SRE-Schedule", "SRE on-call schedule."),
        ("Sentry-Team-Infra", "Infra team in Sentry."),
        ("GitHub-Infra-Write", "Write access to infrastructure repositories."),
        ("Support-Tier2-Tools", "Elevated support tooling."),
        ("Legacy-Build-Agents", "Old build agents. No owners are left, so Access admins review requests."),
        ("Analytics-Sandbox", "Scratch space for analytics experiments."),
        ("Billing-Exports", "Monthly billing exports."),
        ("Customer-Data-Readers", "Read-only customer records for support escalations."),
        ("Feature-Flag-Editors", "Edit feature flags."),
        ("Incident-Review-Board", "Reviews post-incident reports."),
        ("Mobile-Release-Managers", "Ship mobile releases."),
    ]:
        s.group(name, description)
    s.groups["Analytics-Sandbox"].deleted_at = ago(days=10)

    s.role(sre, "Site reliability engineers.")
    s.role(security, "Security engineering, including application and platform security.")
    s.role(backend, "Backend engineers across product teams.")
    s.role(data_science, "Data science and analytics.")

    # --- Tags ---------------------------------------------------------------
    s.tag(
        "prod-access",
        "Production access: 30-day maximum, reason required.",
        {Tag.MEMBER_TIME_LIMIT_CONSTRAINT_KEY: 30 * 86400, Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY: True},
    )
    s.tag("security-tools", "Security tooling: reason required.", {Tag.REQUIRE_MEMBER_REASON_CONSTRAINT_KEY: True})
    s.tag(
        "owners-cant-self-add",
        "Owners can't add themselves as members.",
        {Tag.DISALLOW_SELF_ADD_MEMBERSHIP_CONSTRAINT_KEY: True},
    )
    s.tag("contractor-ok", "Membership allowed for contractors.", {})
    s.tag("legacy-oncall", "Old on-call rotation tag.", {}, enabled=False)
    s.tag_group("security-tools", "Engineering-Platform-Security")
    s.tag_group("legacy-oncall", "Engineering-Platform-Security")
    s.tag_group("prod-access", "Prod-Kubernetes-Admins")
    s.tag_group("prod-access", "Prod-Kubernetes-Readers")
    s.tag_group("owners-cant-self-add", "Vault-Readers")
    s.tag_group("contractor-ok", "Design-Figma-Editors")
    s.tag_app("prod-access", "Kubecost")

    # --- Access -------------------------------------------------------------
    admin = "Avery Admin"
    access_owners = _app_group(App.ACCESS_APP_RESERVED_NAME)
    # Membership in the Access owners group is what makes the current user an Access admin.
    s.access(admin, access_owners, started=ago(days=400))
    s.access(admin, access_owners, owner=True, started=ago(days=400))
    s.access("Priya Natarajan", access_owners, started=ago(days=300))
    s.access("Carmen Liu", _app_group("Grafana"), owner=True)
    s.access("Gregory Perez", _app_group("Kubecost"), owner=True)
    s.access("Marco Serrano", _app_group("Kubecost"), owner=True)

    for group in [
        "Engineering-Platform-Security",
        "Prod-Kubernetes-Admins",
        "Data-Warehouse-Readers",
        sre,
        "Incident-Review-Board",
    ]:
        s.access(admin, group, owner=True, started=ago(days=200))
    s.access("Priya Natarajan", "Engineering-Platform-Security", owner=True)
    s.access("Derek Morgan", "Engineering-Platform-Security", owner=True, ends=ahead(days=90), added_by=admin)
    s.access("Carmen Liu", security, owner=True)
    s.access("Carmen Liu", "Vault-Readers", owner=True)
    s.access("Jesse Bishop", "Vault-Readers", owner=True)
    s.access("Gregory Perez", "Prod-Kubernetes-Readers", owner=True)
    s.access("Kai Nakamura", backend, owner=True)
    s.access("Amanda Phillips", data_science, owner=True)
    for group in ["Design-Figma-Editors", "Grafana-Viewers", "Sentry-Team-Infra", "GitHub-Infra-Write"]:
        s.access("Marco Serrano", group, owner=True)
    s.access("Phillip Reese", "Support-Tier2-Tools", owner=True)

    # Role members first, so `role_access` below grants their access onwards.
    for user, ends in [
        ("Jamie Martinez", None),
        ("Diana Garcia", None),
        ("Brandon Bradley", ahead(days=95)),
        ("Gregory Perez", None),
        (admin, None),
    ]:
        s.access(user, sre, ends=ends, added_by=admin, reason="SRE on-call rotation.")
    for user in ["Priya Natarajan", "Derek Morgan", "Carmen Liu", "Oluwaseun Adeyemi-Whitfield"]:
        s.access(user, security, added_by="Carmen Liu")
    for user in ["Kai Nakamura", "Oluwaseun Adeyemi-Whitfield", "Marco Serrano"]:
        s.access(user, backend, added_by="Kai Nakamura")
    for user in ["Amanda Phillips", "Diana Garcia"]:
        s.access(user, data_science, added_by="Amanda Phillips")

    s.role_access(sre, "Prod-Kubernetes-Admins", owner=True, ends=ahead(days=95), added_by=admin)
    s.role_access(sre, "PagerDuty-SRE-Schedule", owner=True, added_by=admin)
    s.role_access(sre, "Grafana-Viewers", added_by=admin)
    s.role_access(sre, _app_group("Grafana", "Editors"), ends=ahead(days=3), added_by="Carmen Liu")
    s.role_access(sre, "Prod-Kubernetes-Readers", ends=ahead(days=29), added_by="Gregory Perez")
    s.role_access(sre, "Sentry-Team-Infra", added_by="Marco Serrano")
    s.role_access(security, "Engineering-Platform-Security", added_by=admin)
    s.role_access(security, "Vault-Readers", ends=ahead(days=14), added_by="Carmen Liu")
    s.role_access(backend, "Data-Warehouse-Readers", added_by=admin)
    s.role_access(backend, "Grafana-Viewers", added_by="Marco Serrano")
    s.role_access(data_science, "Data-Warehouse-Readers", ends=ahead(days=6), added_by=admin)

    reason = "Joining the on-call rotation for security tooling."
    # Direct access that is ending soon, reviewed, expired or ended, for the expiring and audit pages.
    direct_access: list[tuple[str, str, dict[str, Any]]] = [
        ("Jamie Martinez", "Engineering-Platform-Security", {"ends": ahead(days=21), "reason": reason}),
        ("Amanda Phillips", "Engineering-Platform-Security", {"ends": ahead(days=4), "reason": "Incident follow-up."}),
        ("Richard Ochoa", "Engineering-Platform-Security", {"ends": ahead(days=8)}),
        ("Marco Serrano", "Engineering-Platform-Security", {"ends": ahead(days=29)}),
        ("Phillip Reese", "Engineering-Platform-Security", {"ends": ahead(days=19)}),
        ("Jesse Bishop", "Engineering-Platform-Security", {"ends": ahead(days=5), "should_expire": True}),
        ("Kai Nakamura", "Engineering-Platform-Security", {"ends": ahead(days=60)}),
        ("Oluwaseun Adeyemi-Whitfield", "Engineering-Platform-Security", {}),
        ("Amanda Phillips", "Prod-Kubernetes-Admins", {"ends": ahead(days=4), "reason": "Migration support."}),
        ("Gregory Perez", "Prod-Kubernetes-Admins", {"ends": ahead(days=6), "owner": True}),
        ("Phillip Reese", "Prod-Kubernetes-Admins", {"ends": ahead(days=19)}),
        ("Diana Garcia", "Data-Warehouse-Readers", {"ends": ahead(days=9)}),
        ("Kai Nakamura", "Data-Warehouse-Readers", {"ends": ahead(days=25)}),
        ("Brandon Bradley", "Incident-Review-Board", {"ends": ahead(days=28), "owner": True}),
        ("Jamie Martinez", "Prod-Kubernetes-Admins", {"ends": ahead(days=12)}),
        ("Richard Ochoa", "Prod-Kubernetes-Admins", {"started": ago(days=60), "ends": ago(days=2)}),
        (
            "Phillip Reese",
            "Engineering-Platform-Security",
            {"started": ago(days=260), "ends": ago(days=50), "ended_by": "Derek Morgan"},
        ),
        ("Richard Ochoa", "Data-Warehouse-Readers", {"started": ago(days=400), "ends": ago(days=70), "owner": True}),
        ("Morgan Former", "Engineering-Platform-Security", {"started": ago(days=300), "ends": ago(days=20)}),
    ]
    for user, group, kwargs in direct_access:
        s.access(user, group, added_by=admin, **kwargs)
    for user in ["Derek Morgan", "Jamie Martinez", "Diana Garcia", "Brandon Bradley", "Kai Nakamura"]:
        s.access(user, "Grafana-Viewers", added_by="Marco Serrano")
    for user in ["Gregory Perez", "Marco Serrano"]:
        s.access(user, _app_group("Kubecost", "Viewers"), ends=ahead(days=20), added_by="Gregory Perez")
    s.access("Phillip Reese", "Support-Tier2-Tools", added_by="Phillip Reese")
    s.access("Richard Ochoa", "Legacy-Build-Agents", added_by=admin)

    # A group created by approving a group request below.
    s.group("Security-Scanner-Admins", "Admins for the security scanners.")
    s.access("Priya Natarajan", "Security-Scanner-Admins", owner=True, ends=ahead(days=86), added_by=admin)
    s.tag_group("security-tools", "Security-Scanner-Admins")

    # --- Service principals -------------------------------------------------
    if ServicePrincipal is not None:
        deploy = s.add(
            ServicePrincipal(
                id=FIXTURES["servicePrincipals"]["deploy"],
                display_name="Deploy bot",
                description="Ships releases and cleans up the groups it creates",
                provider=ServicePrincipalProvider.CLOUDFLARE,
                subject="vd0000000000000000000000000000001.access",
                **_stamps(ago(days=10)),
            )
        )
        s.add(
            ServicePrincipalOwner(
                id=1, service_principal_id=deploy.id, user_id=s.users["Gregory Perez"].id, created_at=ago(days=10)
            )
        )
        s.add(
            ServicePrincipalOwner(
                id=2, service_principal_id=deploy.id, role_group_id=s.groups[sre].id, created_at=ago(days=10)
            )
        )

    # --- Requests -----------------------------------------------------------
    pending, approved, rejected = (
        AccessRequestStatus.PENDING,
        AccessRequestStatus.APPROVED,
        AccessRequestStatus.REJECTED,
    )

    def resolved(by: str | None, at: datetime, reason: str) -> dict[str, Any]:
        """Return a resolved request's resolver, resolution time and reason."""
        return {"resolver_user_id": s.users[by].id if by else None, "resolved_at": at, "resolution_reason": reason}

    access_requests = FIXTURES["accessRequests"]
    for key, user, group, created, fields in [
        (
            "pending",
            "Derek Morgan",
            "Engineering-Platform-Security",
            ago(minutes=7),
            {
                "request_reason": "Joining the security on-call rotation next week.",
                "request_ending_at": ahead(days=30, minutes=-7),
            },
        ),
        (
            "pending-owner",
            "Amanda Phillips",
            "Data-Warehouse-Readers",
            ago(hours=2),
            {"request_ownership": True, "request_reason": "Taking over the datasets from the analytics team."},
        ),
        (
            "pending-limited",
            "Jesse Bishop",
            "Prod-Kubernetes-Admins",
            ago(hours=5),
            {"request_reason": "Investigating an incident.", "request_ending_at": ahead(days=90, hours=-5)},
        ),
        (
            "pending-own",
            admin,
            "Vault-Readers",
            ago(hours=3),
            {"request_reason": "Auditing secret rotation.", "request_ending_at": ahead(days=14, hours=-3)},
        ),
        (
            "pending-own-app",
            admin,
            _app_group("Kubecost", "Viewers"),
            ago(hours=1),
            {"request_reason": "Reviewing cluster costs.", "request_ending_at": ahead(days=5, hours=-1)},
        ),
        (
            "pending-own-none",
            admin,
            "Legacy-Build-Agents",
            ago(days=1),
            {"request_reason": "Decommissioning the old agents."},
        ),
        (
            "approved",
            "Kai Nakamura",
            "Prod-Kubernetes-Readers",
            ago(days=1, hours=2),
            {
                "status": approved,
                "request_reason": "Debugging a deploy.",
                "request_ending_at": ahead(days=29),
                "approval_ending_at": ahead(days=29),
                **resolved("Gregory Perez", ago(days=1), "Approved for the deploy investigation."),
            },
        ),
        (
            "rejected",
            "Richard Ochoa",
            "Design-Figma-Editors",
            ago(days=2, hours=3),
            {
                "status": rejected,
                "request_reason": "",
                **resolved("Marco Serrano", ago(days=2), "Please use the viewer group instead."),
            },
        ),
    ]:
        s.add(
            AccessRequest(
                id=access_requests[key],
                requester_user_id=s.users[user].id,
                requested_group_id=s.groups[group].id,
                **{"status": pending, "request_ownership": False, **fields},
                **_stamps(created),
            )
        )

    role_requests = FIXTURES["roleRequests"]
    for key, user, role, group, created, fields in [
        (
            "pending",
            "Kai Nakamura",
            backend,
            "Engineering-Platform-Security",
            ago(minutes=30),
            {
                "request_reason": "Backend engineers need the security runbooks.",
                "request_ending_at": ahead(days=90, minutes=-30),
            },
        ),
        (
            "pending-own",
            admin,
            sre,
            "Support-Tier2-Tools",
            ago(hours=6),
            {"request_ownership": True, "request_reason": "SREs should co-own the support tooling."},
        ),
        (
            "approved",
            "Amanda Phillips",
            data_science,
            "Data-Warehouse-Readers",
            ago(days=3),
            {
                "status": approved,
                "request_reason": "Data scientists need warehouse access.",
                "request_ending_at": ahead(days=6),
                "approval_ending_at": ahead(days=6),
                **resolved(admin, ago(days=2, hours=20), "Approved for the quarter."),
            },
        ),
        (
            "rejected",
            "Kai Nakamura",
            backend,
            "Prod-Kubernetes-Admins",
            ago(days=4),
            {"status": rejected, "request_reason": "Deploy access.", **resolved(None, ago(days=3), "")},
        ),
    ]:
        s.add(
            RoleRequest(
                id=role_requests[key],
                requester_user_id=s.users[user].id,
                requester_role_id=s.groups[role].id,
                requested_group_id=s.groups[group].id,
                **{"status": pending, "request_ownership": False, **fields},
                **_stamps(created),
            )
        )

    group_requests = FIXTURES["groupRequests"]
    for key, user, name, group_type, created, fields in [
        (
            "pending",
            "Diana Garcia",
            "Analytics-Dashboard-Editors",
            "okta_group",
            ago(minutes=12),
            {
                "requested_group_description": "Edit shared analytics dashboards.",
                "requested_group_tags": [s.tags["contractor-ok"].id],
                "requested_ownership_ending_at": ahead(days=90, minutes=-12),
                "request_reason": "The analytics team needs a shared editors group.",
            },
        ),
        (
            "pending-app",
            "Marco Serrano",
            _app_group("Kubecost", "Budget-Owners"),
            "app_group",
            ago(hours=4),
            {
                "requested_app_id": s.apps["Kubecost"].id,
                "requested_group_description": "Approve Kubecost budget changes.",
                "requested_group_tags": [s.tags["security-tools"].id],
                "request_reason": "Budget approvals need their own group.",
            },
        ),
        (
            "pending-own",
            admin,
            f"{RoleGroup.ROLE_GROUP_NAME_PREFIX}Incident-Commander",
            "role_group",
            ago(days=1, hours=1),
            {
                "requested_group_description": "Incident commanders for major incidents.",
                "request_reason": "Formalising the incident commander rotation.",
            },
        ),
        (
            "approved",
            "Priya Natarajan",
            "Security-Tooling-Admins",
            "okta_group",
            ago(days=5),
            {
                "status": approved,
                "requested_group_description": "Admins for security tooling.",
                "requested_group_tags": [s.tags["contractor-ok"].id],
                "requested_ownership_ending_at": ahead(days=30),
                "request_reason": "We need a separate admin group for the new scanners.",
                "resolved_group_name": "Security-Scanner-Admins",
                "resolved_group_description": "Admins for the security scanners.",
                "resolved_group_type": "okta_group",
                "resolved_group_tags": [s.tags["security-tools"].id],
                "resolved_ownership_ending_at": ahead(days=86),
                **resolved(admin, ago(days=4), "Renamed to match the scanner naming scheme."),
            },
        ),
        (
            "rejected",
            "Richard Ochoa",
            "Design-Everyone",
            "okta_group",
            ago(days=6),
            {
                "status": rejected,
                "requested_group_description": "Everyone in design.",
                "request_reason": "A group for the whole design team.",
                **resolved(
                    admin, ago(days=6, hours=-2), "Use Role-Designer instead; roles should describe job functions."
                ),
            },
        ),
    ]:
        s.add(
            GroupRequest(
                id=group_requests[key],
                requester_user_id=s.users[user].id,
                requested_group_name=name,
                requested_group_type=group_type,
                **{"status": pending, "requested_group_tags": [], **fields},
                **_stamps(created),
            )
        )

    if AppRequest is not None:
        s.add(
            AppRequest(
                id=FIXTURES["appRequests"]["pending"],
                status=pending,
                requester_user_id=s.users["Diana Garcia"].id,
                requested_app_name="Insights",
                requested_app_description="Self-serve analytics dashboards",
                requested_owners_group=NamedGrants(
                    owner_user_ids=[s.users["Diana Garcia"].id, s.users["Amanda Phillips"].id]
                ),
                requested_app_groups=[
                    {
                        "name": _app_group("Insights", "Editors"),
                        "description": "Build and publish dashboards",
                        "grants": {
                            "owner_user_ids": [],
                            "owner_role_ids": [],
                            "member_user_ids": [s.users["Kai Nakamura"].id],
                            "member_role_ids": [],
                        },
                    }
                ],
                requested_membership_ending_at=ahead(days=30, hours=-2),
                request_reason="The analytics team is launching self-serve dashboards",
                access_reason="Kai builds the first dashboards",
                **_stamps(ago(hours=2)),
            )
        )

    if DeletionRequest is not None and ServicePrincipal is not None:
        deletion_requests = FIXTURES["deletionRequests"]
        s.add(
            DeletionRequest(
                id=deletion_requests["pending"],
                status=pending,
                requester_service_principal_id=FIXTURES["servicePrincipals"]["deploy"],
                group_id=s.groups[_app_group("Grafana", "Editors")].id,
                request_reason="Dashboard editing moved to role-based access",
                **_stamps(ago(days=1)),
            )
        )
        s.add(
            DeletionRequest(
                id=deletion_requests["pending-app"],
                status=pending,
                requester_service_principal_id=FIXTURES["servicePrincipals"]["deploy"],
                app_id=s.apps["Grafana"].id,
                request_reason="Dashboards moved to the new metrics platform",
                **_stamps(ago(days=1)),
            )
        )

    return s.rows


def _check_fixture_ids(rows: list[Any]) -> None:
    """Exit with an error if fixtures.json names an id that no seeded row has."""
    seeded = {row.id for row in rows if isinstance(row.id, str)}
    sections = ["users", "apps", "groups", "tags", "accessRequests", "roleRequests", "groupRequests"]
    if ServicePrincipal is not None:
        sections.append("servicePrincipals")
    if AppRequest is not None:
        sections.append("appRequests")
    if DeletionRequest is not None and ServicePrincipal is not None:
        sections.append("deletionRequests")
    wanted = {id_ for section in sections for id_ in FIXTURES[section].values()}
    if missing := sorted(wanted - seeded):
        sys.exit(f"seed.py: fixtures.json names ids that were not seeded: {', '.join(missing)}")


async def main(db_file: str, anchor: datetime) -> None:
    rows = _rows(anchor)
    _check_fixture_ids(rows)
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with engine.begin() as conn:
        # Insert one row at a time, in order, so joined-table subclasses and foreign keys land
        # without relying on the unit of work to sort a whole session.
        def insert(sync_conn: Any) -> None:
            with Session(bind=sync_conn) as session:
                for row in rows:
                    session.add(row)
                    session.flush()
                session.commit()

        await conn.run_sync(insert)
    await engine.dispose()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: seed.py <sqlite-file> <anchor-iso-datetime>")
    asyncio.run(main(sys.argv[1], datetime.fromisoformat(sys.argv[2]).replace(tzinfo=None)))
