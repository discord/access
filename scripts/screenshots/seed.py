"""Seed a local database with fake, deterministic data for UI screenshots.

Creates users, groups, roles, apps, tags and access, role and group requests in
every state, so each page the screenshot harness visits has something to show.
Every id and name is fixed so the same URLs work on every run. Timestamps are
relative to the moment the script runs, which keeps relative dates ("in 21
days", "2 hours ago") identical between runs taken a few minutes apart.

The current user (`CURRENT_OKTA_USER_EMAIL`) is an Access admin who owns some
groups and a role, so pages render the approver and owner views.

Usage, against an empty database that `alembic upgrade head` has created:

    DATABASE_URI=sqlite:///instance/screenshots.db uv run python scripts/screenshots/seed.py

It refuses to run against a database that already has users, so it can't mix
fake data into a real one. `scripts/screenshots/serve.sh` runs it for you.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from api.cli import app_context  # noqa: E402
from api.config import settings  # noqa: E402
from api.extensions import db  # noqa: E402
from api.models import (  # noqa: E402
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

NOW = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
DAY = timedelta(days=1)


def ago(**kwargs: float) -> datetime:
    return NOW - timedelta(**kwargs)


def ahead(**kwargs: float) -> datetime:
    return NOW + timedelta(**kwargs)


def slug(name: str) -> str:
    return name.lower().replace(" ", "-")


@dataclass
class Seeder:
    users: dict[str, OktaUser] = field(default_factory=dict)
    groups: dict[str, OktaGroup] = field(default_factory=dict)
    apps: dict[str, App] = field(default_factory=dict)
    tags: dict[str, Tag] = field(default_factory=dict)
    role_maps: dict[tuple[str, str, bool], RoleGroupMap] = field(default_factory=dict)
    rows: list[Any] = field(default_factory=list)

    def user(self, first: str, last: str, *, email: str | None = None, **profile: str) -> OktaUser:
        user = OktaUser(
            id=f"user-{slug(first)}-{slug(last)}",
            email=email or f"{slug(first)}.{slug(last)}@example.com",
            first_name=first,
            last_name=last,
            display_name=f"{first} {last}",
            profile={key.replace("_", " "): value for key, value in profile.items()},
            created_at=ago(days=400),
        )
        self.users[user.display_name or first] = user
        self.rows.append(user)
        return user

    def group(self, name: str, description: str, **kwargs: Any) -> OktaGroup:
        group = OktaGroup(
            id=f"group-{slug(name)}", type="okta_group", name=name, description=description, created_at=ago(days=300)
        )
        for key, value in kwargs.items():
            setattr(group, key, value)
        self.groups[name] = group
        self.rows.append(group)
        return group

    def role(self, name: str, description: str) -> RoleGroup:
        role = RoleGroup(
            id=f"role-{slug(name)}", type="role_group", name=name, description=description, created_at=ago(days=300)
        )
        self.groups[name] = role
        self.rows.append(role)
        return role

    def app(self, name: str, description: str, groups: dict[str, str]) -> App:
        app = App(id=f"app-{slug(name)}", name=name, description=description, created_at=ago(days=300))
        self.apps[name] = app
        self.rows.append(app)
        owners = AppGroup(
            id=f"appgroup-{slug(name)}-owners",
            type="app_group",
            app_id=app.id,
            is_owner=True,
            name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"
            f"{AppGroup.APP_OWNERS_GROUP_NAME_SUFFIX}",
            description=f"Owners of the {name} app",
            created_at=ago(days=300),
        )
        self.groups[owners.name] = owners
        self.rows.append(owners)
        for suffix, group_description in groups.items():
            app_group = AppGroup(
                id=f"appgroup-{slug(name)}-{slug(suffix)}",
                type="app_group",
                app_id=app.id,
                is_owner=False,
                name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}{suffix}",
                description=group_description,
                created_at=ago(days=300),
            )
            self.groups[app_group.name] = app_group
            self.rows.append(app_group)
        return app

    def tag(self, name: str, description: str, constraints: dict[str, Any], *, enabled: bool = True) -> Tag:
        tag = Tag(
            id=f"tag-{slug(name)}",
            name=name,
            description=description,
            constraints=constraints,
            enabled=enabled,
            created_at=ago(days=200),
        )
        self.tags[name] = tag
        self.rows.append(tag)
        return tag

    def tag_group(self, tag: str, group: str) -> None:
        self.rows.append(
            OktaGroupTagMap(tag_id=self.tags[tag].id, group_id=self.groups[group].id, created_at=ago(days=100))
        )

    def tag_app(self, tag: str, app: str) -> None:
        app_tag = AppTagMap(tag_id=self.tags[tag].id, app_id=self.apps[app].id, created_at=ago(days=100))
        self.rows.append(app_tag)
        for group in self.groups.values():
            if isinstance(group, AppGroup) and group.app_id == self.apps[app].id:
                self.rows.append(
                    OktaGroupTagMap(
                        tag_id=self.tags[tag].id, group_id=group.id, app_tag_mapping=app_tag, created_at=ago(days=100)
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
        role_map: RoleGroupMap | None = None,
    ) -> OktaUserGroupMember:
        member = OktaUserGroupMember(
            user_id=self.users[user].id,
            group_id=self.groups[group].id,
            is_owner=owner,
            created_at=started or ago(days=90),
            ended_at=ends,
            created_actor_id=self.users[added_by].id if added_by else None,
            ended_actor_id=self.users[ended_by].id if ended_by else None,
            created_reason=reason,
            should_expire=should_expire,
            role_group_mapping=role_map,
        )
        self.rows.append(member)
        return member

    def role_access(
        self,
        role: str,
        group: str,
        *,
        owner: bool = False,
        ends: datetime | None = None,
        added_by: str | None = None,
        reason: str = "",
        should_expire: bool = False,
    ) -> None:
        """Add a role to a group, and give each of the role's members the access it grants."""
        role_map = RoleGroupMap(
            role_group_id=self.groups[role].id,
            group_id=self.groups[group].id,
            is_owner=owner,
            created_at=ago(days=150),
            ended_at=ends,
            created_actor_id=self.users[added_by].id if added_by else None,
            created_reason=reason,
            should_expire=should_expire,
        )
        self.role_maps[(role, group, owner)] = role_map
        self.rows.append(role_map)
        for member in [r for r in self.rows if isinstance(r, OktaUserGroupMember)]:
            if member.group_id == self.groups[role].id and not member.is_owner and member.role_group_mapping is None:
                if member.ended_at is not None and member.ended_at < NOW:
                    continue
                user = next(u for u in self.users.values() if u.id == member.user_id)
                ends_at = min([e for e in (ends, member.ended_at) if e is not None], default=None)
                self.access(
                    user.display_name or "",
                    group,
                    owner=owner,
                    started=ago(days=150),
                    ends=ends_at,
                    added_by=added_by,
                    reason=reason,
                    role_map=role_map,
                )


def build() -> Seeder:
    s = Seeder()

    # --- People -------------------------------------------------------------
    s.user(
        "Avery",
        "Admin",
        email=settings.CURRENT_OKTA_USER_EMAIL,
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
    former = s.user("Morgan", "Former", Title="Contractor", Department="Engineering")
    former.deleted_at = ago(days=20)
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

    s.role("Role-SRE", "Site reliability engineers.")
    s.role("Role-Security-Engineer", "Security engineering, including application and platform security.")
    s.role("Role-Backend-Engineer", "Backend engineers across product teams.")
    s.role("Role-Data-Scientist", "Data science and analytics.")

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
    s.access(admin, "App-Access-Owners", started=ago(days=400))
    s.access(admin, "App-Access-Owners", owner=True, started=ago(days=400))
    s.access("Priya Natarajan", "App-Access-Owners", started=ago(days=300))
    s.access("Carmen Liu", "App-Grafana-Owners", owner=True)
    s.access("Gregory Perez", "App-Kubecost-Owners", owner=True)
    s.access("Marco Serrano", "App-Kubecost-Owners", owner=True)

    for group in [
        "Engineering-Platform-Security",
        "Prod-Kubernetes-Admins",
        "Data-Warehouse-Readers",
        "Role-SRE",
        "Incident-Review-Board",
    ]:
        s.access(admin, group, owner=True, started=ago(days=200))
    s.access("Priya Natarajan", "Engineering-Platform-Security", owner=True)
    s.access("Derek Morgan", "Engineering-Platform-Security", owner=True, ends=ahead(days=90), added_by=admin)
    s.access("Carmen Liu", "Role-Security-Engineer", owner=True)
    s.access("Carmen Liu", "Vault-Readers", owner=True)
    s.access("Jesse Bishop", "Vault-Readers", owner=True)
    s.access("Gregory Perez", "Prod-Kubernetes-Readers", owner=True)
    s.access("Kai Nakamura", "Role-Backend-Engineer", owner=True)
    s.access("Amanda Phillips", "Role-Data-Scientist", owner=True)
    for group in ["Design-Figma-Editors", "Grafana-Viewers", "Sentry-Team-Infra", "GitHub-Infra-Write"]:
        s.access("Marco Serrano", group, owner=True)
    s.access("Phillip Reese", "Support-Tier2-Tools", owner=True)

    # Role members first, so `role_access` below grants their access onwards.
    for user, ends in [
        ("Jamie Martinez", None),
        ("Diana Garcia", None),
        ("Brandon Bradley", ahead(days=95)),
        ("Gregory Perez", None),
        ("Avery Admin", None),
    ]:
        s.access(user, "Role-SRE", ends=ends, added_by=admin, reason="SRE on-call rotation.")
    for user in ["Priya Natarajan", "Derek Morgan", "Carmen Liu", "Oluwaseun Adeyemi-Whitfield"]:
        s.access(user, "Role-Security-Engineer", added_by="Carmen Liu")
    for user in ["Kai Nakamura", "Oluwaseun Adeyemi-Whitfield", "Marco Serrano"]:
        s.access(user, "Role-Backend-Engineer", added_by="Kai Nakamura")
    for user in ["Amanda Phillips", "Diana Garcia"]:
        s.access(user, "Role-Data-Scientist", added_by="Amanda Phillips")

    s.role_access("Role-SRE", "Prod-Kubernetes-Admins", owner=True, ends=ahead(days=95), added_by=admin)
    s.role_access("Role-SRE", "PagerDuty-SRE-Schedule", owner=True, added_by=admin)
    s.role_access("Role-SRE", "Grafana-Viewers", added_by=admin)
    s.role_access("Role-SRE", "App-Grafana-Editors", ends=ahead(days=3), added_by="Carmen Liu")
    s.role_access("Role-SRE", "Prod-Kubernetes-Readers", ends=ahead(days=29), added_by="Gregory Perez")
    s.role_access("Role-SRE", "Sentry-Team-Infra", added_by="Marco Serrano")
    s.role_access("Role-Security-Engineer", "Engineering-Platform-Security", added_by=admin)
    s.role_access("Role-Security-Engineer", "Vault-Readers", ends=ahead(days=14), added_by="Carmen Liu")
    s.role_access("Role-Backend-Engineer", "Data-Warehouse-Readers", added_by=admin)
    s.role_access("Role-Backend-Engineer", "Grafana-Viewers", added_by="Marco Serrano")
    s.role_access("Role-Data-Scientist", "Data-Warehouse-Readers", ends=ahead(days=6), added_by=admin)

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
        s.access(user, "App-Kubecost-Viewers", ends=ahead(days=20), added_by="Gregory Perez")
    s.access("Phillip Reese", "Support-Tier2-Tools", added_by="Phillip Reese")
    s.access("Richard Ochoa", "Legacy-Build-Agents", added_by=admin)

    # --- Requests -----------------------------------------------------------
    requests = []

    def access_request(request_id: str, user: str, group: str, **kwargs: Any) -> None:
        requests.append(
            AccessRequest(
                id=request_id,
                requester_user_id=s.users[user].id,
                requested_group_id=s.groups[group].id,
                **kwargs,
            )
        )

    pending = AccessRequestStatus.PENDING
    approved = AccessRequestStatus.APPROVED
    rejected = AccessRequestStatus.REJECTED
    access_request(
        "ar-pending",
        "Derek Morgan",
        "Engineering-Platform-Security",
        status=pending,
        request_reason="Joining the security on-call rotation next week.",
        request_ending_at=ahead(days=30, minutes=-7),
        created_at=ago(minutes=7),
    )
    access_request(
        "ar-pending-owner",
        "Amanda Phillips",
        "Data-Warehouse-Readers",
        status=pending,
        request_ownership=True,
        request_reason="Taking over the datasets from the analytics team.",
        created_at=ago(hours=2),
    )
    access_request(
        "ar-pending-limited",
        "Jesse Bishop",
        "Prod-Kubernetes-Admins",
        status=pending,
        request_reason="Investigating an incident.",
        request_ending_at=ahead(days=90, hours=-5),
        created_at=ago(hours=5),
    )
    access_request(
        "ar-pending-own",
        admin,
        "Vault-Readers",
        status=pending,
        request_reason="Auditing secret rotation.",
        request_ending_at=ahead(days=14, hours=-3),
        created_at=ago(hours=3),
    )
    access_request(
        "ar-pending-own-app",
        admin,
        "App-Kubecost-Viewers",
        status=pending,
        request_reason="Reviewing cluster costs.",
        request_ending_at=ahead(days=5, hours=-1),
        created_at=ago(hours=1),
    )
    access_request(
        "ar-pending-own-none",
        admin,
        "Legacy-Build-Agents",
        status=pending,
        request_reason="Decommissioning the old agents.",
        created_at=ago(days=1),
    )
    access_request(
        "ar-approved",
        "Kai Nakamura",
        "Prod-Kubernetes-Readers",
        status=approved,
        request_reason="Debugging a deploy.",
        request_ending_at=ahead(days=29),
        created_at=ago(days=1, hours=2),
        resolver_user_id=s.users["Gregory Perez"].id,
        resolved_at=ago(days=1),
        resolution_reason="Approved for the deploy investigation.",
        approval_ending_at=ahead(days=29),
    )
    access_request(
        "ar-rejected",
        "Richard Ochoa",
        "Design-Figma-Editors",
        status=rejected,
        request_reason="",
        created_at=ago(days=2, hours=3),
        resolver_user_id=s.users["Marco Serrano"].id,
        resolved_at=ago(days=2),
        resolution_reason="Please use the viewer group instead.",
    )

    def role_request(request_id: str, user: str, role: str, group: str, **kwargs: Any) -> None:
        requests.append(
            RoleRequest(
                id=request_id,
                requester_user_id=s.users[user].id,
                requester_role_id=s.groups[role].id,
                requested_group_id=s.groups[group].id,
                **kwargs,
            )
        )

    role_request(
        "rr-pending",
        "Kai Nakamura",
        "Role-Backend-Engineer",
        "Engineering-Platform-Security",
        status=pending,
        request_reason="Backend engineers need the security runbooks.",
        request_ending_at=ahead(days=90, minutes=-30),
        created_at=ago(minutes=30),
    )
    role_request(
        "rr-pending-own",
        admin,
        "Role-SRE",
        "Support-Tier2-Tools",
        status=pending,
        request_ownership=True,
        request_reason="SREs should co-own the support tooling.",
        created_at=ago(hours=6),
    )
    role_request(
        "rr-approved",
        "Amanda Phillips",
        "Role-Data-Scientist",
        "Data-Warehouse-Readers",
        status=approved,
        request_reason="Data scientists need warehouse access.",
        request_ending_at=ahead(days=6),
        created_at=ago(days=3),
        resolver_user_id=s.users[admin].id,
        resolved_at=ago(days=2, hours=20),
        resolution_reason="Approved for the quarter.",
        approval_ending_at=ahead(days=6),
    )
    role_request(
        "rr-rejected",
        "Kai Nakamura",
        "Role-Backend-Engineer",
        "Prod-Kubernetes-Admins",
        status=rejected,
        request_reason="Deploy access.",
        created_at=ago(days=4),
        resolved_at=ago(days=3),
        resolution_reason="",
    )

    def group_request(request_id: str, user: str, name: str, group_type: str, **kwargs: Any) -> None:
        requests.append(
            GroupRequest(
                id=request_id,
                requester_user_id=s.users[user].id,
                requested_group_name=name,
                requested_group_type=group_type,
                **kwargs,
            )
        )

    group_request(
        "gr-pending",
        "Diana Garcia",
        "Analytics-Dashboard-Editors",
        "okta_group",
        status=pending,
        requested_group_description="Edit shared analytics dashboards.",
        requested_group_tags=[s.tags["contractor-ok"].id],
        requested_ownership_ending_at=ahead(days=90, minutes=-12),
        request_reason="The analytics team needs a shared editors group.",
        created_at=ago(minutes=12),
    )
    group_request(
        "gr-pending-app",
        "Marco Serrano",
        "App-Kubecost-Budget-Owners",
        "app_group",
        status=pending,
        requested_app_id=s.apps["Kubecost"].id,
        requested_group_description="Approve Kubecost budget changes.",
        requested_group_tags=[s.tags["security-tools"].id],
        request_reason="Budget approvals need their own group.",
        created_at=ago(hours=4),
    )
    group_request(
        "gr-pending-own",
        admin,
        "Role-Incident-Commander",
        "role_group",
        status=pending,
        requested_group_description="Incident commanders for major incidents.",
        request_reason="Formalising the incident commander rotation.",
        created_at=ago(days=1, hours=1),
    )
    group_request(
        "gr-approved",
        "Priya Natarajan",
        "Security-Tooling-Admins",
        "okta_group",
        status=approved,
        requested_group_description="Admins for security tooling.",
        requested_group_tags=[s.tags["contractor-ok"].id],
        requested_ownership_ending_at=ahead(days=30),
        request_reason="We need a separate admin group for the new scanners.",
        created_at=ago(days=5),
        resolver_user_id=s.users[admin].id,
        resolved_at=ago(days=4),
        resolved_group_name="Security-Scanner-Admins",
        resolved_group_description="Admins for the security scanners.",
        resolved_group_type="okta_group",
        resolved_group_tags=[s.tags["security-tools"].id],
        resolved_ownership_ending_at=ahead(days=86),
        resolution_reason="Renamed to match the scanner naming scheme.",
    )
    group_request(
        "gr-rejected",
        "Richard Ochoa",
        "Design-Everyone",
        "okta_group",
        status=rejected,
        requested_group_description="Everyone in design.",
        request_reason="A group for the whole design team.",
        created_at=ago(days=6),
        resolver_user_id=s.users[admin].id,
        resolved_at=ago(days=6, hours=-2),
        resolution_reason="Use Role-Designer instead; roles should describe job functions.",
    )
    s.group("Security-Scanner-Admins", "Admins for the security scanners.")
    s.access("Priya Natarajan", "Security-Scanner-Admins", owner=True, ends=ahead(days=86), added_by=admin)
    s.tag_group("security-tools", "Security-Scanner-Admins")
    s.rows.extend(requests)

    return s


async def main() -> int:
    async with app_context(scope="screenshots-seed", log_source="screenshots-seed"):
        existing = await db.session.scalar(select(func.count(OktaUser.id))) or 0
        if existing > 0:
            print(
                f"Refusing to seed: the database at {settings.SQLALCHEMY_DATABASE_URI} already has {existing} users.",
                file=sys.stderr,
            )
            return 1
        seeder = build()
        db.session.add_all(seeder.rows)
        await db.session.commit()
    print(f"Seeded {len(seeder.rows)} rows into {settings.SQLALCHEMY_DATABASE_URI}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
