"""Tests for the embedded MCP server.

Covers the seams that aren't exercised by the REST test suite:

  - Provider-chain semantics: the middleware tries dev → cloudflare →
    oidc, and the first non-None ``MCPIdentity`` wins.
  - ``MCPAuthMiddleware`` 401 path when every provider defers.
  - ``require_scope`` enforcement on a representative read tool and on
    the only v1 write tool.
  - ``source="mcp"`` propagation into the ``RequestContext`` /
    ``AuditLogSchema`` payload during a write.

The MCP route is mounted as a Starlette ``Route`` whose handler is the
SDK's ``StreamableHTTPASGIApp``. Round-tripping a full Streamable HTTP
JSON-RPC session against an in-memory TestClient is fragile across MCP
SDK versions, so most tool-level tests call the registered tool
function directly with an ``MCPIdentity`` bound on the context — the
exact code path the SDK would take, minus the JSON-RPC framing.
"""

from __future__ import annotations

import asyncio
import gc
import json
from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import create_async_engine

from api.config import settings
from api.context import RequestContext, set_request_context
from api.extensions import Base, Db, _session_scope
from api.extensions import db as _db
from api.mcp.auth import (
    ALL_V1_SCOPES,
    MCP_SCOPE_CREATE_REQUESTS,
    MCP_SCOPE_READ_ALL,
    MCPIdentity,
    set_mcp_identity,
)
from api.models import App, AppGroup, OktaGroup, OktaUser, RoleGroup
from api.operations import DeleteUser, ModifyGroupUsers, ModifyRoleGroups
from tests.factories import OktaGroupFactory, RoleGroupFactory


@asynccontextmanager
async def _mcp_client(a: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """In-process client for an MCP-enabled app with its lifespan running.

    ``httpx.AsyncClient`` over ``ASGITransport`` does not run the app
    lifespan, but the MCP ``StreamableHTTPSessionManager``'s task group only
    exists while the lifespan is entered (the old sync ``TestClient`` context
    manager did this implicitly) — so enter it manually around the request
    phase.
    """
    async with a.router.lifespan_context(a):
        transport = httpx.ASGITransport(app=a, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


@pytest.fixture
def with_mcp_enabled() -> Generator[None]:
    """Flip ENABLE_MCP for the test, clearing the cached server singleton
    on both sides so create_app rebuilds it cleanly."""
    prev = settings.ENABLE_MCP
    settings.ENABLE_MCP = True
    # Reset the cached server singleton so subsequent create_app() calls
    # construct a fresh MCPServer rather than reusing a stale one.
    from api.mcp import server as _srv

    _srv._mcp_server = None
    yield
    settings.ENABLE_MCP = prev
    _srv._mcp_server = None


@pytest.fixture
def override_mcp_auth(with_mcp_enabled: None, monkeypatch: pytest.MonkeyPatch) -> Generator[Any]:
    """Stub every built-in provider so the middleware sees exactly what
    the test sets. Returns a setter — tests call it with an
    ``MCPIdentity`` (or ``None`` to simulate the 401 path).
    """
    holder: dict[str, MCPIdentity | None] = {"identity": None}

    async def _stub(_scope: Any) -> MCPIdentity | None:
        return holder["identity"]

    # Patch all three providers as the middleware imports them. Any of
    # them returning identity is enough; patching all three keeps the
    # test independent of which provider's gating condition would
    # normally fire under ENV=test.
    monkeypatch.setattr("api.mcp.auth.dev.resolve_identity", _stub)
    monkeypatch.setattr("api.mcp.auth.cloudflare.resolve_identity", _stub)
    monkeypatch.setattr("api.mcp.auth.oidc.resolve_identity", _stub)

    def _set(identity: MCPIdentity | None) -> None:
        holder["identity"] = identity

    yield _set


def test_mcp_route_absent_when_disabled(app: FastAPI) -> None:
    """The /mcp route only exists when ENABLE_MCP is on. Default
    operators pay nothing — no route, no middleware."""
    paths = [getattr(r, "path", None) for r in app.routes]
    assert "/mcp" not in paths, f"/mcp route should not be mounted by default, got: {paths}"


def test_mcp_route_present_when_enabled(with_mcp_enabled: None) -> None:
    """ENABLE_MCP=True mounts the /mcp Starlette Route."""
    from api.app import create_app

    a = create_app(testing=True)
    paths = [getattr(r, "path", None) for r in a.routes]
    assert "/mcp" in paths


async def test_unauthenticated_request_returns_401(
    override_mcp_auth: Any,
) -> None:
    """When every provider defers (returns None), the middleware emits a
    401 with a WWW-Authenticate Bearer challenge."""
    override_mcp_auth(None)
    from api.app import create_app

    a = create_app(testing=True)
    async with _mcp_client(a) as client:
        r = await client.post("/mcp", json={})
        assert r.status_code == 401
        assert r.headers.get("WWW-Authenticate", "").startswith("Bearer ")


async def test_authenticated_request_proceeds_past_middleware(
    db: Db,
    user: OktaUser,
    override_mcp_auth: Any,
) -> None:
    """An identity returned by any provider gets us past the 401 gate.
    We only verify that the response is NOT a 401 — the actual MCP
    JSON-RPC framing isn't part of this contract; that's tested by the
    direct-call tool tests below."""
    db.session.add(user)
    await db.session.commit()
    override_mcp_auth(MCPIdentity(user_id=user.id, scopes=ALL_V1_SCOPES))
    from api.app import create_app

    a = create_app(testing=True)
    async with _mcp_client(a) as client:
        r = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        # We accept any non-401 — the SDK may 400/406 on a malformed
        # body, but it's past the auth gate, which is what we care about.
        assert r.status_code != 401, f"Auth gate rejected a valid identity: {r.status_code} {r.text}"


async def test_provider_chain_first_non_none_wins(
    with_mcp_enabled: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The middleware walks dev → cloudflare → oidc in that order and
    takes the first non-None identity. Exercises the chain logic
    directly against ``MCPAuthMiddleware`` rather than an HTTP client so
    each iteration is independent of the session-manager lifecycle
    (which can only ``.run()`` once per instance).
    """
    dev_id = MCPIdentity(user_id="dev-user", scopes=ALL_V1_SCOPES)
    cf_id = MCPIdentity(user_id="cf-user", scopes=ALL_V1_SCOPES)
    oidc_id = MCPIdentity(user_id="oidc-user", scopes=ALL_V1_SCOPES)

    def _resolves_to(identity: MCPIdentity | None) -> Any:
        # The middleware awaits each provider's resolve_identity, so the
        # stubs must be coroutine functions.
        async def _resolve(_scope: Any) -> MCPIdentity | None:
            return identity

        return _resolve

    captured: dict[str, Any] = {}

    async def _inner_app(_scope: Any, _recv: Any, _send: Any) -> None:
        # The middleware sets the identity ContextVar before delegating
        # — capture it here so the test can assert which provider's
        # result won.
        from api.mcp.auth import get_mcp_identity

        captured["identity"] = get_mcp_identity()

    from api.mcp.server import MCPAuthMiddleware

    middleware = MCPAuthMiddleware(_inner_app)

    async def _async_send(_msg: Any) -> None:
        return None

    async def _async_receive() -> Any:
        return {"type": "http.request"}

    async def _run() -> MCPIdentity | None:
        captured.clear()
        await middleware({"type": "http", "path": "/mcp", "headers": []}, _async_receive, _async_send)
        return captured.get("identity")

    # Dev wins outright; CF and OIDC don't get called.
    monkeypatch.setattr("api.mcp.auth.dev.resolve_identity", _resolves_to(dev_id))
    monkeypatch.setattr("api.mcp.auth.cloudflare.resolve_identity", _resolves_to(cf_id))
    monkeypatch.setattr("api.mcp.auth.oidc.resolve_identity", _resolves_to(oidc_id))
    assert await _run() == dev_id

    # Dev defers → CF wins; OIDC doesn't get called.
    monkeypatch.setattr("api.mcp.auth.dev.resolve_identity", _resolves_to(None))
    assert await _run() == cf_id

    # Dev + CF defer → OIDC wins.
    monkeypatch.setattr("api.mcp.auth.cloudflare.resolve_identity", _resolves_to(None))
    assert await _run() == oidc_id

    # All defer → identity remains None (the middleware short-circuits
    # with 401 in that case; the inner app is not called, so 'identity'
    # is missing from captured rather than set to None).
    monkeypatch.setattr("api.mcp.auth.oidc.resolve_identity", _resolves_to(None))
    assert await _run() is None


async def _call_tool(mcp_server: Any, tool_name: str, **kwargs: Any) -> str:
    """Invoke a registered tool's Python function directly, bypassing
    the JSON-RPC framing. The tool's authorization checks fire as they
    would in production because they consult the active ContextVar."""
    tool = mcp_server._tool_manager._tools[tool_name]
    return await tool.fn(**kwargs)


async def test_read_tool_over_http_returns_its_db_connection(
    override_mcp_auth: Any,
    tmp_path: Any,
) -> None:
    """A read tool invoked over the real Streamable-HTTP transport must
    return its pooled DB connection to the pool.

    Regression test for the connection leak where MCP tools run in the
    SDK's session-manager task (not the ``/mcp`` request task), so the
    request task's ``RequestIdMiddleware`` teardown closes the session
    from the wrong task and the connection is never checked back in —
    surfacing later as SQLAlchemy's "garbage collector is trying to clean
    up non-checked-in connection" warning. ``requires_scope`` now scopes
    and removes the session inside the tool's own task; see
    ``api.mcp.db.tool_session_scope``.

    Uses a file-backed aiosqlite engine so the pool is a real
    ``AsyncAdaptedQueuePool`` (the in-memory ``StaticPool`` the ``db``
    fixture uses never returns connections, hiding the bug), and drives
    the tool through an actual JSON-RPC ``tools/call`` so the decoupled
    server task is exercised.
    """
    override_mcp_auth(MCPIdentity(user_id="u", scopes=ALL_V1_SCOPES))
    from api.app import create_app

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'mcp_leak.db'}")
    _db.init_app(engine=engine)
    # `_db` is process-global; dispose the engine no matter what so a failed
    # assertion below can't leak it into unrelated downstream tests (mirrors
    # the `db` fixture's own teardown).
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        app = create_app(testing=True)
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_groups", "arguments": {}},
        }

        # A fresh /mcp request owns its session scope in production; make the
        # ambient scope the default so RequestIdMiddleware behaves the same here.
        token = _session_scope.set("__default__")
        try:
            async with _mcp_client(app) as client:
                for _ in range(3):
                    r = await client.post("/mcp", headers=headers, content=json.dumps(body))
                    assert r.status_code == 200, r.text
        finally:
            _session_scope.reset(token)

        # Force finalization of anything that a leak would have orphaned, then
        # assert every checked-out connection made it back to the pool.
        gc.collect()
        await asyncio.sleep(0.05)
        assert engine.pool.checkedout() == 0, "MCP tool call leaked a pooled DB connection"
    finally:
        await engine.dispose()


async def test_cancelled_tool_returns_its_db_connection(tmp_path: Any) -> None:
    """A tool cancelled mid-call (the client dropped the session) must still
    return its pooled connection; ``tool_session_scope`` shields its teardown."""
    import anyio

    from api.mcp.db import tool_session_scope

    # File-backed so the pool is a real AsyncAdaptedQueuePool; see above.
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'mcp_cancel.db'}")
    _db.init_app(engine=engine)
    try:
        checked_out = anyio.Event()

        async def _hung_tool() -> None:
            async with tool_session_scope():
                await _db.session.execute(select(1))
                checked_out.set()
                await anyio.sleep_forever()

        async with anyio.create_task_group() as tg:
            tg.start_soon(_hung_tool)
            await checked_out.wait()
            assert engine.pool.checkedout() == 1
            tg.cancel_scope.cancel()

        assert engine.pool.checkedout() == 0, "cancelled MCP tool leaked a pooled DB connection"
    finally:
        await engine.dispose()


async def test_read_tool_requires_read_all_scope(
    with_mcp_enabled: None,
    db: Db,
    okta_group: OktaGroup,
    user: OktaUser,
) -> None:
    """A token without read_all gets an error envelope from a read tool;
    a token with read_all gets data."""
    db.session.add_all([user, okta_group])
    await db.session.commit()
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    # No scope → error envelope.
    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset()))
    try:
        result = await _call_tool(mcp, "list_groups")
    finally:
        from api.mcp.auth import reset_mcp_identity

        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" in payload, f"expected error envelope, got: {payload}"
    assert "read_all" in payload["error"]

    # With read_all → data.
    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL})))
    try:
        result = await _call_tool(mcp, "list_groups")
    finally:
        from api.mcp.auth import reset_mcp_identity

        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "results" in payload
    assert isinstance(payload["results"], list)


async def test_list_users_tool_include_profile(
    with_mcp_enabled: None,
    db: Db,
    user: OktaUser,
) -> None:
    """`list_users` matches `GET /api/users`: rows carry no `profile` unless
    `include_profile` is set, and then only the attributes `get_user` shows."""
    user.profile = {"Title": "Engineer", "Manager": "boss@example.com", "Secret": "shh"}
    db.session.add(user)
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL})))
    try:
        default = json.loads(await _call_tool(mcp, "list_users", q=user.email))
        included = json.loads(await _call_tool(mcp, "list_users", q=user.email, include_profile=True))
    finally:
        reset_mcp_identity(token)

    default_row = next(r for r in default["results"] if r["id"] == user.id)
    assert "profile" not in default_row
    included_row = next(r for r in included["results"] if r["id"] == user.id)
    # Defaults are "Title,Manager"
    assert included_row["profile"] == {"Title": "Engineer", "Manager": "boss@example.com"}


async def test_get_group_tool_role_grants_do_not_reload_own_group(
    with_mcp_enabled: None,
    db: Db,
    access_app: App,
    app_group: AppGroup,
    user: OktaUser,
) -> None:
    # Same bug as the REST regression test in tests/test_group.py: the
    # `get_group` MCP tool shares `_group_load_options()` with the REST
    # router's default loader.
    db.session.add_all([user, access_app])
    await db.session.commit()
    app_group.app_id = access_app.id
    db.session.add(app_group)
    await db.session.commit()

    for _ in range(5):
        granting_role = RoleGroupFactory.build()
        db.session.add(granting_role)
        await db.session.commit()
        await ModifyRoleGroups(
            role_group=granting_role,
            groups_to_add=[app_group.id],
            owner_groups_to_add=[],
            sync_to_okta=False,
        ).execute()

    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    queries: list[str] = []

    def _record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        queries.append(statement)

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL})))
    # `db.engine` is an AsyncEngine; Core cursor events attach to the wrapped
    # sync engine, which async queries still flow through via the greenlet bridge.
    event.listen(db.engine.sync_engine, "before_cursor_execute", _record)
    try:
        result = await _call_tool(mcp, "get_group", group_id_or_name=app_group.id)
    finally:
        event.remove(db.engine.sync_engine, "before_cursor_execute", _record)
        from api.mcp.auth import reset_mcp_identity

        reset_mcp_identity(token)

    payload = json.loads(result)
    assert payload["id"] == app_group.id
    own_group_reloads = [q for q in queries if "FROM okta_group JOIN app_group" in q]
    assert len(own_group_reloads) == 1, (
        f"expected exactly one app_group/app load, got {len(own_group_reloads)} -- "
        "a group granted by multiple roles is re-fetching its own row once per "
        "role mapping instead of reusing the already-loaded group"
    )


async def test_write_tool_requires_create_requests_scope(
    with_mcp_enabled: None,
    db: Db,
    okta_group: OktaGroup,
    user: OktaUser,
) -> None:
    """create_access_request enforces the create_requests scope. A
    read-only token gets an error envelope; granting the scope produces
    a request."""
    db.session.add_all([user, okta_group])
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    # Read-only token — cannot create.
    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL})))
    try:
        result = await _call_tool(mcp, "create_access_request", group_id=okta_group.id, reason="testing")
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" in payload
    assert "create_requests" in payload["error"]

    # Token that carries both scopes — request goes through.
    token = set_mcp_identity(
        MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL, MCP_SCOPE_CREATE_REQUESTS}))
    )
    try:
        result = await _call_tool(mcp, "create_access_request", group_id=okta_group.id, reason="legitimate ask")
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" not in payload, f"unexpected error from create_access_request: {payload}"
    assert payload["requester_user_id"] == user.id
    assert payload["requested_group_id"] == okta_group.id
    assert payload["status"] == "PENDING"


async def test_create_access_request_requires_reason_when_configured(
    with_mcp_enabled: None,
    db: Db,
    okta_group: OktaGroup,
    user: OktaUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REQUIRE_REQUEST_REASONS applies to MCP request creation as it does to the REST route."""
    db.session.add_all([user, okta_group])
    await db.session.commit()
    monkeypatch.setattr(settings, "REQUIRE_REQUEST_REASONS", True)
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()
    token = set_mcp_identity(
        MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL, MCP_SCOPE_CREATE_REQUESTS}))
    )
    try:
        result = await _call_tool(mcp, "create_access_request", group_id=okta_group.id)
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "A reason is required" in payload["error"]


async def _make_access_admin(db: Db) -> OktaUser:
    """Return the bootstrap Access admin (seeded by the `db` fixture).
    Conftest's setup adds them as a *member* (not owner) of
    App-Access-Owners — that's the membership pattern is_access_admin
    checks for, so no additional wiring is needed."""
    admin = (
        await db.session.scalars(select(OktaUser).where(OktaUser.email == settings.CURRENT_OKTA_USER_EMAIL))
    ).first()
    assert admin is not None
    return admin


async def test_cloudflare_fallback_read_only_opt_in(
    db: Db,
    user: OktaUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Operators can pin `MCP_FALLBACK_SCOPES=read_all` to get
    read-only MCP sessions — useful for operators who don't want LLM
    agents filing requests via MCP. Verifies the read-only configuration
    actually disables write capability."""
    db.session.add(user)
    await db.session.commit()

    # CF provider gates on CLOUDFLARE_TEAM_DOMAIN being set.
    monkeypatch.setattr(settings, "CLOUDFLARE_TEAM_DOMAIN", "example.cloudflareaccess.com")
    # Operator-pinned read-only fallback.
    monkeypatch.setattr(settings, "MCP_FALLBACK_SCOPES", "read_all")

    from api.mcp.auth.cloudflare import resolve_identity

    # Bypass JWT verification + fake a CF-Access-Jwt-Assertion header.
    monkeypatch.setattr(
        "api.mcp.auth.cloudflare.verify_cloudflare_token",
        lambda token: {"email": user.email},
    )
    scope: dict[str, Any] = {
        "headers": [(b"cf-access-jwt-assertion", b"any-token")],
    }
    identity = await resolve_identity(scope=scope)
    assert identity is not None
    assert identity.scopes == frozenset({MCP_SCOPE_READ_ALL})
    # Critical: writes are NOT in this read-only fallback.
    assert MCP_SCOPE_CREATE_REQUESTS not in identity.scopes


async def test_cloudflare_fallback_honours_operator_config(
    db: Db,
    user: OktaUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default fallback: `MCP_FALLBACK_SCOPES=read_all,create_requests`
    grants both scopes on CF-issued tokens that don't carry a scope
    claim, enabling read and write tools. Mirrors the shipped default."""
    db.session.add(user)
    await db.session.commit()

    monkeypatch.setattr(settings, "CLOUDFLARE_TEAM_DOMAIN", "example.cloudflareaccess.com")
    monkeypatch.setattr(settings, "MCP_FALLBACK_SCOPES", "read_all,create_requests")

    from api.mcp.auth.cloudflare import resolve_identity

    monkeypatch.setattr(
        "api.mcp.auth.cloudflare.verify_cloudflare_token",
        lambda token: {"email": user.email},
    )
    scope: dict[str, Any] = {
        "headers": [(b"cf-access-jwt-assertion", b"any-token")],
    }
    identity = await resolve_identity(scope=scope)
    assert identity is not None
    assert identity.scopes == frozenset({MCP_SCOPE_READ_ALL, MCP_SCOPE_CREATE_REQUESTS})


async def test_cloudflare_fallback_empty_string_fails_closed(
    db: Db,
    user: OktaUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MCP_FALLBACK_SCOPES="" is the strict-mode posture: tokens
    without an explicit scope claim get an empty scope set and every
    require_scope check fails. Right answer once the provider starts
    emitting scope claims."""
    db.session.add(user)
    await db.session.commit()

    monkeypatch.setattr(settings, "CLOUDFLARE_TEAM_DOMAIN", "example.cloudflareaccess.com")
    monkeypatch.setattr(settings, "MCP_FALLBACK_SCOPES", "")

    from api.mcp.auth.cloudflare import resolve_identity

    monkeypatch.setattr(
        "api.mcp.auth.cloudflare.verify_cloudflare_token",
        lambda token: {"email": user.email},
    )
    scope: dict[str, Any] = {
        "headers": [(b"cf-access-jwt-assertion", b"any-token")],
    }
    identity = await resolve_identity(scope=scope)
    assert identity is not None
    assert identity.scopes == frozenset()


async def test_cloudflare_explicit_scope_claim_overrides_fallback(
    db: Db,
    user: OktaUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the token carries an explicit scope claim, the fallback
    is irrelevant — token wins. Sanity check for the day CF Managed
    OAuth ships scope claims; nothing in our code needs to change at
    that point, the fallback just stops firing."""
    db.session.add(user)
    await db.session.commit()

    monkeypatch.setattr(settings, "CLOUDFLARE_TEAM_DOMAIN", "example.cloudflareaccess.com")
    # Permissive fallback — but the token's explicit scope should win.
    monkeypatch.setattr(settings, "MCP_FALLBACK_SCOPES", "read_all,create_requests")

    from api.mcp.auth.cloudflare import resolve_identity

    monkeypatch.setattr(
        "api.mcp.auth.cloudflare.verify_cloudflare_token",
        lambda token: {"email": user.email, "scope": "read_all"},
    )
    scope: dict[str, Any] = {
        "headers": [(b"cf-access-jwt-assertion", b"any-token")],
    }
    identity = await resolve_identity(scope=scope)
    assert identity is not None
    assert identity.scopes == frozenset({MCP_SCOPE_READ_ALL})
    assert MCP_SCOPE_CREATE_REQUESTS not in identity.scopes


async def test_dev_provider_resolves_in_development(
    db: Db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In ENV=development, the dev provider resolves CURRENT_OKTA_USER_EMAIL
    to an OktaUser and grants the full v1 scope set so local testing can
    exercise both read and write tools without a faked CF JWT."""
    admin = await _make_access_admin(db)

    monkeypatch.setattr(settings, "ENV", "development")

    from api.mcp.auth.dev import resolve_identity

    identity = await resolve_identity(scope={"headers": []})
    assert identity is not None
    assert identity.user_id == admin.id
    assert identity.scopes == ALL_V1_SCOPES


async def test_dev_provider_defers_outside_dev_or_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In any production-style ENV, the dev provider returns None so the
    CF or OIDC provider gets a chance. The dev provider is safe to call
    unconditionally because of this guard."""
    monkeypatch.setattr(settings, "ENV", "production")

    from api.mcp.auth.dev import resolve_identity

    assert await resolve_identity(scope={"headers": []}) is None


async def test_oidc_provider_defers_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without OIDC_SERVER_METADATA_URL, the OIDC provider returns None
    immediately so it doesn't fight a CF deployment."""
    monkeypatch.setattr(settings, "OIDC_SERVER_METADATA_URL", None)
    from api.mcp.auth.oidc import resolve_identity

    assert await resolve_identity(scope={"headers": []}) is None


async def test_oidc_provider_defers_when_no_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OIDC configured but no Authorization header → defer (None)."""
    monkeypatch.setattr(settings, "OIDC_SERVER_METADATA_URL", "https://idp.example/.well-known/openid-configuration")
    monkeypatch.setattr(settings, "OIDC_MCP_AUDIENCE", "access-mcp")
    from api.mcp.auth.oidc import resolve_identity

    assert await resolve_identity(scope={"headers": []}) is None
    # Also: a non-bearer Authorization header → still defer.
    assert await resolve_identity(scope={"headers": [(b"authorization", b"Basic abc")]}) is None


async def test_oidc_provider_resolves_valid_token(
    db: Db,
    user: OktaUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path: a verified token's email claim resolves to an
    OktaUser; the token's scope claim becomes the identity's scopes."""
    db.session.add(user)
    await db.session.commit()
    monkeypatch.setattr(settings, "OIDC_SERVER_METADATA_URL", "https://idp.example/.well-known/openid-configuration")
    monkeypatch.setattr(settings, "OIDC_MCP_AUDIENCE", "access-mcp")

    from api.mcp.auth import oidc as oidc_provider

    # Bypass the JWKS fetch + JWT verification — we're testing the
    # post-verify resolution, not crypto.
    monkeypatch.setattr(
        oidc_provider,
        "_get_metadata_and_jwks",
        lambda: (
            {"issuer": "https://idp.example", "jwks_uri": "x", "id_token_signing_alg_values_supported": ["RS256"]},
            None,
        ),
    )

    class _Key:
        key = "fake-key"

    class _StubJWKS:
        def get_signing_key_from_jwt(self, _token: str) -> Any:
            return _Key()

    # Patch the JWKS client so signing-key lookup doesn't hit the network.
    monkeypatch.setattr(
        oidc_provider,
        "_get_metadata_and_jwks",
        lambda: (
            {"issuer": "https://idp.example", "jwks_uri": "x", "id_token_signing_alg_values_supported": ["RS256"]},
            _StubJWKS(),
        ),
    )

    import jwt as _jwt

    monkeypatch.setattr(
        _jwt,
        "decode",
        lambda *args, **kwargs: {"email": user.email, "scope": "read_all create_requests"},
    )

    scope: dict[str, Any] = {
        "headers": [(b"authorization", b"Bearer any-token")],
    }
    identity = await oidc_provider.resolve_identity(scope=scope)
    assert identity is not None
    assert identity.user_id == user.id
    assert identity.scopes == ALL_V1_SCOPES


async def test_oidc_provider_rejects_invalid_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A token that fails verification → defer (None), no raise."""
    monkeypatch.setattr(settings, "OIDC_SERVER_METADATA_URL", "https://idp.example/.well-known/openid-configuration")
    monkeypatch.setattr(settings, "OIDC_MCP_AUDIENCE", "access-mcp")

    from api.mcp.auth import oidc as oidc_provider

    class _Key:
        key = "fake-key"

    class _StubJWKS:
        def get_signing_key_from_jwt(self, _token: str) -> Any:
            return _Key()

    monkeypatch.setattr(
        oidc_provider,
        "_get_metadata_and_jwks",
        lambda: (
            {"issuer": "https://idp.example", "jwks_uri": "x", "id_token_signing_alg_values_supported": ["RS256"]},
            _StubJWKS(),
        ),
    )

    import jwt as _jwt

    def _raise(*_a: Any, **_k: Any) -> Any:
        raise _jwt.InvalidAudienceError("audience mismatch")

    monkeypatch.setattr(_jwt, "decode", _raise)

    scope: dict[str, Any] = {
        "headers": [(b"authorization", b"Bearer any-token")],
    }
    assert await oidc_provider.resolve_identity(scope=scope) is None


def test_config_validation_rejects_both_cf_and_oidc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ENABLE_MCP with both CLOUDFLARE_TEAM_DOMAIN and
    OIDC_SERVER_METADATA_URL set is a configuration mistake — pick
    one auth model for /mcp."""
    from api.config import Settings, _validate_mcp_auth_settings

    s = Settings()
    monkeypatch.setattr(s, "ENABLE_MCP", True)
    monkeypatch.setattr(s, "CLOUDFLARE_TEAM_DOMAIN", "example.cloudflareaccess.com")
    monkeypatch.setattr(s, "OIDC_SERVER_METADATA_URL", "https://idp.example/.well-known/openid-configuration")
    monkeypatch.setattr(s, "OIDC_MCP_AUDIENCE", "access-mcp")
    with pytest.raises(ValueError, match="pick one"):
        _validate_mcp_auth_settings(s)


def test_config_validation_requires_oidc_audience(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ENABLE_MCP with OIDC_SERVER_METADATA_URL but no OIDC_MCP_AUDIENCE
    is rejected at startup — skipping aud validation is a confused-deputy
    foot-gun."""
    from api.config import Settings, _validate_mcp_auth_settings

    s = Settings()
    monkeypatch.setattr(s, "ENABLE_MCP", True)
    monkeypatch.setattr(s, "CLOUDFLARE_TEAM_DOMAIN", None)
    monkeypatch.setattr(s, "OIDC_SERVER_METADATA_URL", "https://idp.example/.well-known/openid-configuration")
    monkeypatch.setattr(s, "OIDC_MCP_AUDIENCE", None)
    with pytest.raises(ValueError, match="OIDC_MCP_AUDIENCE"):
        _validate_mcp_auth_settings(s)


def test_config_validation_no_op_when_mcp_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When ENABLE_MCP=false, the MCP auth validators don't fire — an
    operator running plain REST under both CF and OIDC for their REST
    surface is fine, only the MCP path imposes the mutual-exclusion."""
    from api.config import Settings, _validate_mcp_auth_settings

    s = Settings()
    monkeypatch.setattr(s, "ENABLE_MCP", False)
    monkeypatch.setattr(s, "CLOUDFLARE_TEAM_DOMAIN", "example.cloudflareaccess.com")
    monkeypatch.setattr(s, "OIDC_SERVER_METADATA_URL", "https://idp.example/.well-known/openid-configuration")
    monkeypatch.setattr(s, "OIDC_MCP_AUDIENCE", None)
    # Should not raise.
    _validate_mcp_auth_settings(s)


async def test_create_role_request_denies_non_owner(
    with_mcp_enabled: None,
    db: Db,
    role_group: RoleGroup,
    okta_group: OktaGroup,
    user: OktaUser,
) -> None:
    """A user who does not own the role gets a 403-equivalent error
    envelope — mirrors POST /api/role-requests behaviour. The Access
    admin seeded by the test harness is intentionally not assigned as
    a role owner here, so the user has no path to authorization."""
    db.session.add_all([user, role_group, okta_group])
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        result = await _call_tool(
            mcp,
            "create_role_request",
            role_id=role_group.id,
            group_id=okta_group.id,
            reason="non-owner test",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" in payload, f"expected 403-equivalent error, got: {payload}"
    assert payload["error"] == "Current user is not allowed to perform this action"


async def test_create_role_request_allowed_for_role_owner(
    with_mcp_enabled: None,
    db: Db,
    role_group: RoleGroup,
    okta_group: OktaGroup,
    user: OktaUser,
) -> None:
    """A user who owns the role can submit a role request — same path
    POST /api/role-requests takes."""
    db.session.add_all([user, role_group, okta_group])
    await db.session.commit()
    await ModifyGroupUsers(
        group=role_group,
        members_to_add=[user.id],
        owners_to_add=[user.id],
        sync_to_okta=False,
    ).execute()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        result = await _call_tool(
            mcp,
            "create_role_request",
            role_id=role_group.id,
            group_id=okta_group.id,
            reason="legitimate role-to-group grant",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" not in payload, payload
    assert payload["requester_user_id"] == user.id
    assert payload["requester_role_id"] == role_group.id
    assert payload["requested_group_id"] == okta_group.id
    assert payload["status"] == "PENDING"


async def test_create_role_request_allowed_for_access_admin(
    with_mcp_enabled: None,
    db: Db,
    role_group: RoleGroup,
    okta_group: OktaGroup,
) -> None:
    """Access admins can submit role requests against any role even
    without being an owner of it — can_manage_group falls through to
    is_access_admin."""
    db.session.add_all([role_group, okta_group])
    await db.session.commit()
    admin = await _make_access_admin(db)
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=admin.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        result = await _call_tool(
            mcp,
            "create_role_request",
            role_id=role_group.id,
            group_id=okta_group.id,
            reason="admin override",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" not in payload, payload
    assert payload["requester_user_id"] == admin.id


async def test_create_role_request_rejects_role_as_target(
    with_mcp_enabled: None,
    db: Db,
    role_group: RoleGroup,
    user: OktaUser,
) -> None:
    """A role cannot be the target of a role request — roles cannot
    contain other roles. Use a second role as the target to exercise
    the check; the requester is a role owner of the first role so the
    authorization check passes and we reach the type guard."""
    other_role = RoleGroupFactory.build(name="Role-OtherRole", description="other role for testing")
    db.session.add_all([user, role_group, other_role])
    await db.session.commit()
    await ModifyGroupUsers(
        group=role_group,
        members_to_add=[user.id],
        owners_to_add=[user.id],
        sync_to_okta=False,
    ).execute()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        result = await _call_tool(
            mcp,
            "create_role_request",
            role_id=role_group.id,
            group_id=other_role.id,
            reason="should be rejected",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" in payload, payload
    assert "role" in payload["error"].lower()


async def test_create_role_request_requires_create_requests_scope(
    with_mcp_enabled: None,
    db: Db,
    role_group: RoleGroup,
    okta_group: OktaGroup,
    user: OktaUser,
) -> None:
    """A read-only token cannot submit role requests even if the user
    is a role owner — scope check fires before authorization."""
    db.session.add_all([user, role_group, okta_group])
    await db.session.commit()
    await ModifyGroupUsers(
        group=role_group,
        members_to_add=[user.id],
        owners_to_add=[user.id],
        sync_to_okta=False,
    ).execute()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL})))
    try:
        result = await _call_tool(
            mcp,
            "create_role_request",
            role_id=role_group.id,
            group_id=okta_group.id,
            reason="should be blocked by scope",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" in payload
    assert "create_requests" in payload["error"]


async def test_create_group_request_allowed_for_authenticated_user(
    with_mcp_enabled: None,
    db: Db,
    user: OktaUser,
) -> None:
    """Group requests are open to any authenticated, non-deleted user
    — same gate as POST /api/group-requests."""
    db.session.add(user)
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        result = await _call_tool(
            mcp,
            "create_group_request",
            group_name="SomeNewGroup",
            group_type="okta_group",
            reason="need a new team group",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" not in payload, payload
    assert payload["requested_group_name"] == "SomeNewGroup"
    assert payload["requested_group_type"] == "okta_group"
    assert payload["status"] == "PENDING"


async def test_create_group_request_with_taken_name_returns_error(
    with_mcp_enabled: None,
    db: Db,
    user: OktaUser,
) -> None:
    """A name a live group already uses comes back as an error envelope,
    matching the 409 from POST /api/group-requests."""
    db.session.add(user)
    await OktaGroupFactory.create_async(name="AlreadyTaken")
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        result = await _call_tool(
            mcp,
            "create_group_request",
            group_name="AlreadyTaken",
            group_type="okta_group",
            reason="need a new team group",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert payload == {"error": "A group named 'AlreadyTaken' already exists."}


async def test_create_group_request_requires_app_id_for_app_group(
    with_mcp_enabled: None,
    db: Db,
    user: OktaUser,
) -> None:
    """app_group requests must carry a valid app_id — REST handler
    raises 400 here, the MCP tool returns an error envelope with the
    same message."""
    db.session.add(user)
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        # Missing app_id on app_group request — fails at body validation
        # because the discriminated union variant requires it.
        result = await _call_tool(
            mcp,
            "create_group_request",
            group_name="App-Foo-Newgrp",
            group_type="app_group",
            reason="missing app_id",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" in payload, payload


async def test_create_group_request_rejects_unknown_app_id(
    with_mcp_enabled: None,
    db: Db,
    user: OktaUser,
) -> None:
    """A well-formed app_group request whose app_id doesn't resolve
    surfaces 'App not found' — mirrors POST /api/group-requests."""
    db.session.add(user)
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    try:
        result = await _call_tool(
            mcp,
            "create_group_request",
            group_name="App-Foo-Newgrp",
            group_type="app_group",
            app_id="does-not-exist",
            reason="unknown app",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert payload.get("error") == "App not found"


async def test_create_group_request_for_app_group(
    with_mcp_enabled: None,
    db: Db,
    user: OktaUser,
    access_app: App,
) -> None:
    """Happy-path for an app_group request: well-formed body, real
    app_id, returns a PENDING GroupRequest pointing at the app."""
    db.session.add_all([user, access_app])
    await db.session.commit()
    access_app_id = access_app.id
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    token = set_mcp_identity(MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_CREATE_REQUESTS})))
    # Use the prefix matching this app so it passes the name pattern.
    target_name = f"{AppGroup.APP_GROUP_NAME_PREFIX}{access_app.name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Newgrp"
    try:
        result = await _call_tool(
            mcp,
            "create_group_request",
            group_name=target_name,
            group_type="app_group",
            app_id=access_app_id,
            reason="want this app group",
        )
    finally:
        reset_mcp_identity(token)
    payload = json.loads(result)
    assert "error" not in payload, payload
    assert payload["requested_group_type"] == "app_group"
    assert payload["requested_app_id"] == access_app_id


async def test_mcp_write_tags_audit_log_with_source_mcp(
    with_mcp_enabled: None,
    db: Db,
    okta_group: OktaGroup,
    user: OktaUser,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The create_access_request operation emits its own audit log entry;
    we bind a RequestContext with source='mcp' the same way the ASGI
    middleware does in prod, then verify the resulting log carries
    source='mcp' rather than the default 'web'."""
    import logging

    db.session.add_all([user, okta_group])
    await db.session.commit()
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()

    ctx = RequestContext(
        request_id="test-req-id",
        user_agent="mcp-test-agent",
        ip="127.0.0.1",
        source="mcp",
    )
    ctx_token = set_request_context(ctx)
    id_token = set_mcp_identity(
        MCPIdentity(user_id=user.id, scopes=frozenset({MCP_SCOPE_READ_ALL, MCP_SCOPE_CREATE_REQUESTS}))
    )
    try:
        with caplog.at_level(logging.INFO, logger="access.audit"):
            result = await _call_tool(mcp, "create_access_request", group_id=okta_group.id, reason="audit-source-test")
    finally:
        reset_mcp_identity(id_token)
        from api.context import reset_request_context

        reset_request_context(ctx_token)
    payload = json.loads(result)
    assert "error" not in payload, payload

    # The operation logged at least one audit entry — find it and
    # confirm source was injected automatically from the ContextVar.
    audit_records = [r for r in caplog.records if r.name == "access.audit"]
    assert audit_records, "expected at least one access.audit log entry"
    audit_payload = json.loads(audit_records[-1].message)
    assert audit_payload.get("source") == "mcp", audit_payload


# --- RFC 9728 Protected Resource Metadata (auth-flow steps 1 & 2) -----------


def test_prm_route_absent_when_disabled(app: FastAPI) -> None:
    """The well-known PRM routes only exist when ENABLE_MCP is on."""
    paths = [getattr(r, "path", None) for r in app.routes]
    assert "/.well-known/oauth-protected-resource" not in paths
    assert "/.well-known/oauth-protected-resource/mcp" not in paths


async def test_prm_document_served_unauthenticated(
    override_mcp_auth: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Step 2: the PRM document is reachable with no credential (the
    client fetches it before it has a token) and advertises the
    configured authorization server, the resource URL, and the v1 scopes.
    """
    # Make every provider defer, proving the PRM route sits outside the
    # auth lane: a /mcp hit would 401, but the well-known path must 200.
    override_mcp_auth(None)
    monkeypatch.setattr(settings, "OIDC_SERVER_METADATA_URL", "https://idp.example/.well-known/openid-configuration")
    from api.app import create_app

    a = create_app(testing=True)
    async with _mcp_client(a) as client:
        # /mcp is gated...
        assert (await client.post("/mcp", json={})).status_code == 401
        # ...the metadata document is not.
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            r = await client.get(path)
            assert r.status_code == 200, (path, r.text)
            body = r.json()
            assert body["resource"] == "http://testserver/mcp"
            # The configured discovery URL is reduced to its bare issuer.
            assert body["authorization_servers"] == ["https://idp.example"]
            assert body["scopes_supported"] == ["create_requests", "read_all"]
            assert body["bearer_methods_supported"] == ["header"]


async def test_prm_resource_url_honours_config_override(
    with_mcp_enabled: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When MCP_RESOURCE_URL is set (the behind-a-proxy case) the document
    reflects it instead of the request's Host header."""
    monkeypatch.setattr(settings, "MCP_RESOURCE_URL", "https://access.example.com/mcp/")
    monkeypatch.setattr(settings, "CLOUDFLARE_TEAM_DOMAIN", "https://team.cloudflareaccess.com")
    monkeypatch.setattr(settings, "OIDC_SERVER_METADATA_URL", None)
    from api.app import create_app

    a = create_app(testing=True)
    async with _mcp_client(a) as client:
        body = (await client.get("/.well-known/oauth-protected-resource")).json()
        # Trailing slash trimmed; Host header ignored in favour of config.
        assert body["resource"] == "https://access.example.com/mcp"
        assert body["authorization_servers"] == ["https://team.cloudflareaccess.com"]


async def test_401_advertises_resource_metadata(
    override_mcp_auth: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Step 1: the 401 challenge points at the PRM document via the
    RFC 9728 ``resource_metadata`` parameter, with the well-known segment
    inserted ahead of the resource's path component."""
    override_mcp_auth(None)
    monkeypatch.setattr(settings, "MCP_RESOURCE_URL", "https://access.example.com/mcp")
    from api.app import create_app

    a = create_app(testing=True)
    async with _mcp_client(a) as client:
        r = await client.post("/mcp", json={})
        assert r.status_code == 401
        challenge = r.headers.get("WWW-Authenticate", "")
        assert challenge.startswith("Bearer ")
        assert 'resource_metadata="https://access.example.com/.well-known/oauth-protected-resource/mcp"' in challenge


async def test_list_group_requests_filters_by_service_principal_requester(with_mcp_enabled: None, db: Db) -> None:
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server
    from api.models import NamedGrants, ServicePrincipalOwner
    from api.operations import CreateGroupRequest
    from tests.factories import OktaUserFactory, ServicePrincipalFactory

    owner = await OktaUserFactory.create_async()
    owner_id = owner.id
    sp = ServicePrincipalFactory.build()
    sp.owners = [ServicePrincipalOwner(user_id=owner_id)]
    db.session.add(sp)
    await db.session.commit()
    sp_id = sp.id
    gr = await CreateGroupRequest(
        requester=sp_id,
        requested_group_name="Bot-Listed",
        requested_group_type="okta_group",
        requested_grants=NamedGrants(owner_user_ids=[owner_id]),
    ).execute()
    assert gr is not None
    gr_id = gr.id

    mcp = create_mcp_server()
    token = set_mcp_identity(MCPIdentity(user_id=owner_id, scopes=frozenset({MCP_SCOPE_READ_ALL})))
    try:
        result = await _call_tool(mcp, "list_group_requests", requester_user_id=sp_id)
    finally:
        reset_mcp_identity(token)
    assert [r["id"] for r in json.loads(result)["results"]] == [gr_id]


async def _call_as(user_id: str, scopes: frozenset[str], tool_name: str, **kwargs: Any) -> Any:
    """Call a tool as `user_id` holding `scopes` and return its decoded JSON result."""
    from api.mcp.auth import reset_mcp_identity
    from api.mcp.server import create_mcp_server

    mcp = create_mcp_server()
    token = set_mcp_identity(MCPIdentity(user_id=user_id, scopes=scopes))
    try:
        return json.loads(await _call_tool(mcp, tool_name, **kwargs))
    finally:
        reset_mcp_identity(token)


_WRITE_ONLY = frozenset({MCP_SCOPE_CREATE_REQUESTS})
_READ_ONLY = frozenset({MCP_SCOPE_READ_ALL})


async def test_create_app_request_makes_the_caller_its_owner(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id

    payload = await _call_as(user_id, _WRITE_ONLY, "create_app_request", app_name="NewTool", reason="new tool")
    assert "error" not in payload, payload
    assert payload["status"] == "PENDING"
    assert payload["requested_app_name"] == "NewTool"
    assert payload["requester"]["id"] == user_id
    assert payload["requested_owners_group"]["owner_user_ids"] == [user_id]
    assert [u["id"] for u in payload["named_users"]] == [user_id]


async def test_create_app_request_requires_create_requests_scope(with_mcp_enabled: None, db: Db) -> None:
    from api.models import AppRequest
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id

    payload = await _call_as(user_id, _READ_ONLY, "create_app_request", app_name="NewTool")
    assert "create_requests" in payload["error"]
    assert (await db.session.scalars(select(AppRequest))).first() is None


async def test_create_app_request_with_taken_name_returns_error(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import AppFactory, OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    await AppFactory.create_async(name="Taken")

    payload = await _call_as(user_id, _WRITE_ONLY, "create_app_request", app_name="Taken")
    assert payload == {"error": "An app named 'Taken' already exists."}


async def test_create_app_request_retry_replaces_the_pending_request(with_mcp_enabled: None, db: Db) -> None:
    from api.models import AppRequest
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id

    first = await _call_as(user_id, _WRITE_ONLY, "create_app_request", app_name="NewTool")
    second = await _call_as(user_id, _WRITE_ONLY, "create_app_request", app_name="newtool")
    assert second["status"] == "PENDING"
    db.session.expire_all()
    prior = await db.session.get(AppRequest, first["id"])
    assert prior is not None
    assert prior.status == "REJECTED"


async def test_create_deletion_request_for_a_group(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    group_id = (await OktaGroupFactory.create_async()).id

    payload = await _call_as(user_id, _WRITE_ONLY, "create_deletion_request", group_id=group_id, reason="unused")
    assert "error" not in payload, payload
    assert payload["status"] == "PENDING"
    assert payload["group"]["id"] == group_id
    assert payload["app_id"] is None
    assert payload["requester"]["id"] == user_id
    # Filing the request deletes nothing.
    db.session.expire_all()
    group = await db.session.get(OktaGroup, group_id)
    assert group is not None
    assert group.deleted_at is None


async def test_create_deletion_request_for_an_app(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import AppFactory, OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    app_id = (await AppFactory.create_async()).id

    payload = await _call_as(user_id, _WRITE_ONLY, "create_deletion_request", app_id=app_id)
    assert "error" not in payload, payload
    assert payload["app"]["id"] == app_id
    assert payload["group_id"] is None


@pytest.mark.parametrize("targets", [{}, {"group_id": "g", "app_id": "a"}])
async def test_create_deletion_request_needs_exactly_one_target(
    with_mcp_enabled: None, db: Db, targets: dict[str, str]
) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id

    payload = await _call_as(user_id, _WRITE_ONLY, "create_deletion_request", **targets)
    assert "exactly one of group_id and app_id" in payload["error"]


async def test_create_deletion_request_rejects_an_unmanaged_group(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    group_id = (await OktaGroupFactory.create_async(is_managed=False)).id

    payload = await _call_as(user_id, _WRITE_ONLY, "create_deletion_request", group_id=group_id)
    assert payload == {"error": "Groups not managed by Access cannot be modified"}


async def test_create_deletion_request_requires_create_requests_scope(with_mcp_enabled: None, db: Db) -> None:
    from api.models import DeletionRequest
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    group_id = (await OktaGroupFactory.create_async()).id

    payload = await _call_as(user_id, _READ_ONLY, "create_deletion_request", group_id=group_id)
    assert "create_requests" in payload["error"]
    assert (await db.session.scalars(select(DeletionRequest))).first() is None


async def test_list_and_get_app_and_deletion_requests(with_mcp_enabled: None, db: Db) -> None:
    from api.operations import CreateAppRequest, CreateDeletionRequest
    from tests.factories import AppFactory, OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    other_id = (await OktaUserFactory.create_async()).id
    group_id = (await OktaGroupFactory.create_async(name="DoomedGroup")).id
    app_id = (await AppFactory.create_async()).id
    mine_app = (await CreateAppRequest(requester=user_id, requested_app_name="MineApp").execute()).id
    theirs_app = (await CreateAppRequest(requester=other_id, requested_app_name="TheirsApp").execute()).id
    mine_deletion = (await CreateDeletionRequest(requester=user_id, group_id=group_id).execute()).id
    theirs_deletion = (await CreateDeletionRequest(requester=other_id, app_id=app_id).execute()).id

    listed = await _call_as(user_id, _READ_ONLY, "list_app_requests")
    assert {r["id"] for r in listed["results"]} == {mine_app, theirs_app}
    listed = await _call_as(user_id, _READ_ONLY, "list_app_requests", requester_user_id="@me")
    assert [r["id"] for r in listed["results"]] == [mine_app]
    listed = await _call_as(user_id, _READ_ONLY, "list_app_requests", q="Theirs")
    assert [r["id"] for r in listed["results"]] == [theirs_app]
    listed = await _call_as(user_id, _READ_ONLY, "list_app_requests", status="APPROVED")
    assert listed["results"] == []
    assert await _call_as(user_id, _READ_ONLY, "list_app_requests", page=-1) == {"error": "page must be >= 0"}
    got = await _call_as(user_id, _READ_ONLY, "get_app_request", app_request_id=theirs_app)
    assert [u["id"] for u in got["named_users"]] == [other_id]

    listed = await _call_as(user_id, _READ_ONLY, "list_deletion_requests", group_id=group_id)
    assert [r["id"] for r in listed["results"]] == [mine_deletion]
    listed = await _call_as(user_id, _READ_ONLY, "list_deletion_requests", q="Doomed")
    assert [r["id"] for r in listed["results"]] == [mine_deletion]
    listed = await _call_as(user_id, _READ_ONLY, "list_deletion_requests", app_id=app_id)
    assert [r["id"] for r in listed["results"]] == [theirs_deletion]
    listed = await _call_as(user_id, _READ_ONLY, "list_deletion_requests", requester_user_id="@me", status="pending")
    assert [r["id"] for r in listed["results"]] == [mine_deletion]
    assert await _call_as(user_id, _READ_ONLY, "list_deletion_requests", size=0) == {"error": "size must be >= 1"}
    got = await _call_as(user_id, _READ_ONLY, "get_deletion_request", deletion_request_id=mine_deletion)
    assert got["group"]["name"] == "DoomedGroup"

    assert await _call_as(user_id, _READ_ONLY, "get_app_request", app_request_id="nope") == {
        "error": "App request not found"
    }
    assert await _call_as(user_id, _READ_ONLY, "get_deletion_request", deletion_request_id="nope") == {
        "error": "Deletion request not found"
    }


@pytest.mark.parametrize(
    "tool_name",
    [
        "list_access_requests",
        "list_role_requests",
        "list_group_requests",
        "list_app_requests",
        "list_deletion_requests",
    ],
)
async def test_list_request_tools_validate_status_and_page(with_mcp_enabled: None, db: Db, tool_name: str) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id

    payload = await _call_as(user_id, _READ_ONLY, tool_name, status="pending")
    assert payload["results"] == []
    payload = await _call_as(user_id, _READ_ONLY, tool_name, status="OPEN")
    assert payload == {"error": "status must be one of PENDING/APPROVED/REJECTED"}
    assert await _call_as(user_id, _READ_ONLY, tool_name, page=-1) == {"error": "page must be >= 0"}


async def test_access_request_tools_return_requests_of_deleted_requester(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import AccessRequestFactory, OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    requester_id = (await OktaUserFactory.create_async()).id
    group_id = (await OktaGroupFactory.create_async()).id
    access_request = await AccessRequestFactory.create_async(
        requester_user_id=requester_id, requested_group_id=group_id
    )
    access_request_id = access_request.id
    await DeleteUser(user=requester_id, sync_to_okta=False).execute()

    payload = await _call_as(user_id, _READ_ONLY, "list_access_requests")
    assert payload["total"] == 1
    assert [r["id"] for r in payload["results"]] == [access_request_id]

    detail = await _call_as(user_id, _READ_ONLY, "get_access_request", access_request_id=access_request_id)
    for result in (payload["results"][0], detail):
        assert result["requester"]["id"] == requester_id
        assert result["active_requester"] is None


async def test_create_group_request_names_owners_members_and_plugin_data(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import AppFactory, OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    member_id = (await OktaUserFactory.create_async()).id
    role_id = (await RoleGroupFactory.create_async()).id
    app = await AppFactory.create_async()
    app_id, app_name = app.id, app.name

    payload = await _call_as(
        user_id,
        _WRITE_ONLY,
        "create_group_request",
        group_name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Team",
        group_type="app_group",
        app_id=app_id,
        owner_user_ids=[user_id],
        member_user_ids=[member_id],
        member_role_ids=[role_id],
        membership_ending_at="2099-01-01T00:00:00Z",
        plugin_data={"setting": "value"},
        access_reason="the team needs it",
    )
    assert "error" not in payload, payload
    assert payload["requested_grants"] == {
        "owner_user_ids": [user_id],
        "owner_role_ids": [],
        "member_user_ids": [member_id],
        "member_role_ids": [role_id],
    }
    assert payload["requested_membership_ending_at"].startswith("2099-01-01")
    assert payload["requested_plugin_data"] == {"setting": "value"}
    assert payload["access_reason"] == "the team needs it"


async def test_create_group_request_reports_an_unknown_app_plugin(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import AppFactory, OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    app = await AppFactory.create_async(app_group_lifecycle_plugin="unregistered_plugin")
    app_id, app_name = app.id, app.name

    payload = await _call_as(
        user_id,
        _WRITE_ONLY,
        "create_group_request",
        group_name=f"{AppGroup.APP_GROUP_NAME_PREFIX}{app_name}{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}Team",
        group_type="app_group",
        app_id=app_id,
    )
    assert payload == {"error": "The plugin unregistered_plugin is not known"}


async def test_create_app_request_names_owners_and_app_groups(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id
    owner_id = (await OktaUserFactory.create_async()).id
    member_id = (await OktaUserFactory.create_async()).id
    prefix = f"{AppGroup.APP_GROUP_NAME_PREFIX}NewTool{AppGroup.APP_NAME_GROUP_NAME_SEPARATOR}"

    payload = await _call_as(
        user_id,
        _WRITE_ONLY,
        "create_app_request",
        app_name="NewTool",
        owner_user_ids=[owner_id],
        app_groups=[
            {"name": f"{prefix}Users", "description": "users", "grants": {"member_user_ids": [member_id]}},
        ],
        ownership_ending_at="2098-01-01T00:00:00Z",
        membership_ending_at="2099-01-01T00:00:00Z",
        access_reason="new team tool",
    )
    assert "error" not in payload, payload
    assert payload["requested_owners_group"]["owner_user_ids"] == [owner_id]
    assert payload["requested_ownership_ending_at"].startswith("2098-01-01")
    assert [(g["name"], g["grants"]["member_user_ids"]) for g in payload["requested_app_groups"]] == [
        (f"{prefix}Users", [member_id])
    ]
    assert payload["requested_membership_ending_at"].startswith("2099-01-01")
    assert payload["access_reason"] == "new team tool"
    assert {u["id"] for u in payload["named_users"]} == {owner_id, member_id}


async def test_create_app_request_rejects_a_malformed_app_group(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id

    payload = await _call_as(
        user_id, _WRITE_ONLY, "create_app_request", app_name="NewTool", app_groups=[{"description": "no name"}]
    )
    assert payload["error"].startswith("requested_app_groups.0.name:")


async def test_create_app_request_reports_an_unknown_plugin(with_mcp_enabled: None, db: Db) -> None:
    from tests.factories import OktaUserFactory

    user_id = (await OktaUserFactory.create_async()).id

    payload = await _call_as(
        user_id, _WRITE_ONLY, "create_app_request", app_name="NewTool", app_group_lifecycle_plugin="unregistered_plugin"
    )
    assert payload == {"error": "The plugin unregistered_plugin is not known"}


async def test_only_the_deletion_request_tool_is_marked_destructive(with_mcp_enabled: None) -> None:
    from api.mcp.server import create_mcp_server

    tools = create_mcp_server()._tool_manager._tools.values()
    destructive = {t.name for t in tools if t.annotations is not None and t.annotations.destructive_hint}
    assert destructive == {"create_deletion_request"}
