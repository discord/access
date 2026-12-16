<p align="center"><img src="https://raw.githubusercontent.com/discord/access/main/public/logo.png" width="350"></p>

# ACCESS

Meet Access, a centralized portal for employees to transparently discover, request, and manage their access to all internal systems needed to do their jobs. If you're interested in the project, come chat with us!

<p align="center"><a href="https://discord.gg/access-enjoyers"><img src="https://discordapp.com/api/guilds/1232815453907189922/widget.png?style=banner2" alt="Join our Discord!"></a></p>

## Purpose

The Access service exists to help answer the following questions for each persona:

- All Users
  - What do I have access to?
  - What does a teammate have access to that I don’t?
  - What groups and roles are available?
  - Can I request access?
- Team Leads
  - How do I give access to a new team member easily?
  - How do I give temporary access to an individual for a cross-functional effort?
  - Which roles do I administer?
  - How can I create, merge, or split a role based on a team re-org?
- Application Owners
  - Who has access to my application?
  - How do I setup access for a new application?
  - How do I create a new access group for my application?
  - How do I give a role access to one of my application's groups?

## Development Setup

Access is a React and Typescript single-page application (SPA) with a FastAPI backend that connects to the Okta API.

You'll need an Okta API Token from an Okta user with the `Group Admin` and `Application Admin`
Okta administrator roles granted as well as all Group permissions (ie. `Manage groups` checkbox checked)
in a custom Admin role. If you want to manage Groups which grant Okta Admin permissions, then the Okta API
Token will need to be created from an Okta user with the `Super Admin` Okta administrator role.

### Backend

Create a `.env` file in the repo root with the following variables:

```
CURRENT_OKTA_USER_EMAIL=<YOUR_OKTA_USER_EMAIL>
OKTA_DOMAIN=<YOUR_OKTA_DOMAIN> # For example, "mydomain.oktapreview.com"
OKTA_API_TOKEN=<YOUR_SANDBOX_API_TOKEN>
DATABASE_URI="sqlite:///access.db"
CLIENT_ORIGIN_URL=http://localhost:3000
VITE_API_SERVER_URL=
```

> **Note:** `VITE_API_SERVER_URL` is left empty so the frontend uses relative URLs. The Vite dev server proxies `/api` requests to the backend on port 6060.

Access uses [uv](https://docs.astral.sh/uv/) to manage the Python toolchain and dependencies. [Install uv](https://docs.astral.sh/uv/getting-started/installation/) first; it reads the pinned interpreter from [`.python-version`](.python-version) and will download Python 3.13 automatically if it isn't already present, so there's no manual `venv` step.

The included [Makefile](Makefile) wraps the rest. Install Python deps — `make dev` runs `uv sync`, which creates `.venv`, installs the locked dependencies from [`uv.lock`](uv.lock), and installs the `access` CLI:

```
make dev
```

Seed the DB and create the built-in Access app:

```
make db-migrate
make db-init email=<YOUR_OKTA_USER_EMAIL>
```

Run the API on port 6060:

```
make run-backend
```

Go to [http://localhost:6060/api/users](http://localhost:6060/api/users) to view the API.

`make run` boots the backend and the Vite dev server together. `make help` lists every target (`sync`, `notify`, `db-revision msg=…`, `pytest`, etc.).

### Node

In a separate window, set up and run the React frontend:

```
make run-frontend
```

Go to [http://localhost:3000/](http://localhost:3000/) to view the React SPA.

#### Generating Typescript React Query API Client

We use [openapi-codegen](https://github.com/fabien0102/openapi-codegen) to generate a TypeScript React-Query (v5) API client — typed schemas, fetchers, and hooks — from our OpenAPI schema, which FastAPI auto-publishes at [http://localhost:6060/api/openapi.json](http://localhost:6060/api/openapi.json) when running in development mode (`ENV=development`). The codegen CLI and generator are pinned in `devDependencies` and the config in [openapi-codegen.config.ts](openapi-codegen.config.ts) points at that live URL, so to regenerate after a backend schema change just run the dev backend and then:

```
npm install
npm run codegen
```

Re-running codegen overwrites the generated files (`src/api/apiComponents.ts`, `apiSchemas.ts`) but preserves the hand-customized `apiFetcher.ts`, `apiContext.ts`, and `apiUtils.ts`.

A CI check ([openapi-client-drift.yml](.github/workflows/openapi-client-drift.yml)) regenerates the client from the spec on every PR and fails if `src/api/` is out of sync, so remember to commit the regenerated files when you change a route or schema. (That workflow dumps the spec to a file and points the config at it via the `OPENAPI_SPEC_FILE` env var, so it needs no running server.)

## Tests

```
make pytest          # run pytest
make test            # run ruff + ty + pytest
```

Under the hood these run `uv run pytest` / `uv run ruff` / `uv run ty`; the Makefile is just a thin wrapper. Run any of them directly with `uv run` if you prefer.

### Visual diff

```
npm run visual-diff
```

Renders every page of the frontend on your branch and on its merge base with `origin/main`, then lists the pages whose screenshots changed and any console, network, or render errors that only your branch has. Run it before opening a PR that upgrades a frontend dependency or changes layout or theming. It needs `uv` and an `npm ci --ignore-scripts` install, seeds its own throwaway databases (no Okta access), and leaves any dev server you have running alone. Add `--widths all` to render at phone and tablet widths too, or `--capture` to save your branch's screenshots without diffing. CI captures every page at 375px and 768px on each pull request and fails on a page that doesn't render or has a layout problem, such as a table that scrolls sideways on a phone; the screenshots are uploaded as the `screenshots` artifact. See [scripts/visual-diff/README.md](scripts/visual-diff/README.md) for details.

## Linting

```
make ruff            # ruff check + ruff format --check
make ty              # ty check (type checking)
```

## Production Setup

Create a `.env.production` file in the repo root with the following variables. Access supports running against PostgreSQL 14 and above.

```
OKTA_DOMAIN=<YOUR_OKTA_DOMAIN> # For example, "mydomain.okta.com"
OKTA_API_TOKEN=<YOUR_OKTA_API_TOKEN>
DATABASE_URI=<YOUR_DATABASE_URI> # For example, "postgresql://postgres:postgres@localhost:5432/access"
CLIENT_ORIGIN_URL=http://localhost:3000
VITE_API_SERVER_URL=""
FASTAPI_SENTRY_DSN=https://<key>@sentry.io/<project>
REACT_SENTRY_DSN=https://<key>@sentry.io/<project>
```

### Google Cloud Cloud SQL Configuration

If you want to use the Cloud SQL Python Connector, set the following variables in your `.env.production` file:

```
CLOUDSQL_CONNECTION_NAME=<YOUR_CLOUDSQL_CONNECTION_NAME> # For example, "project:region:instance-name"
DATABASE_URI="postgresql://"
DATABASE_USER=<YOUR_DATABASE_USER> # For a service account, this is the service account's email without the .gserviceaccount.com domain suffix.
DATABASE_NAME=<YOUR_DATABASE_NAME>
DATABASE_USES_PUBLIC_IP=[True|False]
```

### Authentication

Authentication is required when running Access in production. Currently, we support
[OpenID Connect (OIDC)](https://openid.net/developers/how-connect-works/) (including Okta)
and [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/applications/configure-apps/self-hosted-apps/) as methods to authenticate users to Access.

#### OpenID Connect (OIDC)

To use OpenID Connect (OIDC) authentication, such as with Okta:

Go to your Okta Admin dashboard -> Applications -> Create App Integration.

In the Create a new app integration, select:
- Sign-in method: `OIDC - OpenID Connect`
- Application type: `Web Application`

Then on the New Web App Integration page:
- App integration name: `Access`
- Logo: (optional)
- Grant type:
  - Client acting on behalf of user: `Authorization Code`
- Sign-in redirect URIs: `https://<YOUR_ACCESS_DEPLOYMENT_DOMAIN_NAME>/oidc/authorize`
- Sign-out redirect URIs: `https://<YOUR_ACCESS_DEPLOYMENT_DOMAIN_NAME>/oidc/logout`

Then click `Save` and go to the General tab of the new app integration to find
the `Client ID` and `Client secret`. You'll need these for the next step.

Create a `client_secrets.json` file containing your OIDC client secrets, that looks something like the following:
```
{
  "secrets": {
    "client_id":"<YOUR_OKTA_APPLICATION_CLIENT_ID>",
    "client_secret":"<YOUR_OKTA_APPLICATION_CLIENT_SECRET>",
    "issuer": "https://<YOUR_OKTA_INSTANCE>.okta.com/"
  }
}
```

Then set the following variables in your `.env.production` file:
```
# Generate a secure secret key using `python -c 'import secrets; print(secrets.token_hex())'`
# this is used to sign the OIDC session cookie
SECRET_KEY=<YOUR_SECRET_KEY>
# The path to your client_secrets.json file or if you prefer, inline the entire JSON string
OIDC_CLIENT_SECRETS=./client_secrets.json or '{"secrets":..'
```

When deployed behind a proxy or load balancer, also pin the OIDC callback and
validate the Host header so the `redirect_uri` sent to your IdP cannot be
poisoned by a spoofed `Host`:
```
# Fixed callback URL; matches the Sign-in redirect URI registered above
OIDC_OVERWRITE_REDIRECT_URI=https://<YOUR_ACCESS_DEPLOYMENT_DOMAIN_NAME>/oidc/authorize
# Comma-separated Host header allowlist (required outside development/test)
ALLOWED_HOSTS=<YOUR_ACCESS_DEPLOYMENT_DOMAIN_NAME>
```

#### Cloudflare Access

To use Cloudflare Access authentication, set up a
[Self-Hosted Cloudflare Access Application](https://developers.cloudflare.com/cloudflare-one/applications/configure-apps/self-hosted-apps/)
using a Cloudflare Tunnel. Next, set the following variables in your `.env.production` file:

```
# Your Cloudflare "Team domain" under Zero Trust -> Settings -> Custom Pages in the Cloudflare dashboard
# For example, "mydomain.cloudflareaccess.com"
CLOUDFLARE_TEAM_DOMAIN=<CLOUDFLARE_ACCESS_TEAM_DOMAIN>
# Your Cloudflare "Audience" tag under Zero Trust -> Access -> Applications -> <Your Application> -> Overview in the Cloudflare dashboard
# found under "Application Audience (AUD) Tag"
CLOUDFLARE_APPLICATION_AUDIENCE=<CLOUDFLARE_ACCESS_AUDIENCE_TAG>
```

##### Service principals

Services can call the Access API with a
[Cloudflare service token](https://developers.cloudflare.com/cloudflare-one/identity/service-tokens/). An Access
admin registers each service as a **service principal** on the Service Principals page (or
`POST /api/service-principals`), giving it a display name, an optional description, the service token's client ID as
its subject, and one or more owning users or roles. Owners are recorded for accountability only and gain no
permissions. A role that owns a service principal can't be converted to another group type. Replace it as the
principal's owner first; the principal must keep at least one owner.

A request authenticated with a registered token acts as that service principal. A service principal never owns,
joins, or approves anything, so it fails every ownership and admin check. A token that matches no active service
principal, including the token of a deleted service principal and a token replaced by changing a service principal's
subject, is refused with a 403. Revoke a retired token in Cloudflare Access, which is what stops it reaching Access at
all.

Access 2.0 removed the `APP_CREATOR_ID`, `APP_GROUP_DELETER_ID`, and `ALLOW_UNREGISTERED_SERVICE_TOKENS` settings, along
with the unregistered-token access they granted. Before upgrading, register each service that calls Access as a service
principal and move it onto app requests and deletion requests in place of those allowlists.

Like any authenticated user, a service principal can read everything Access shows: groups, roles, apps, requests,
and their history. A service principal's subject (its token's client ID) is shown only to Access admins.

A service principal changes things only by filing the same requests users file, each routed to the usual approvers:

- **Group requests** (`POST /api/group-requests`) and **app requests** (`POST /api/app-requests`) create a group or
  an app with the owners and members the request names. A service principal's request must name at least one owner,
  since a service principal never owns anything. The created group or app records the service principal in
  `created_by_service_principal_id`.
- **Deletion requests** (`POST /api/deletion-requests`) delete a group or an app, and are approved by anyone who could
  delete it directly, on the request's page under Deletion Requests or through the API. Deleting an app deletes all of
  its groups, including groups people added after a service created the app.

A [conditional-access plugin](#plugins) can approve or deny these requests as they are created, for example to let a
service create groups in one app, or delete only what it created (for an app, checking each of its groups). Without
one, every request waits for a human approver. Requester-facing notifications are not sent to service principals; a
service reads the request to learn its outcome.

### Docker Build and Run

Build the Docker image:

```
docker build -t access .
```

Or build and run it using Docker Compose:

```
docker compose up --build
```

The command above will build and run the container.

Go to [http://localhost:3000/](http://localhost:3000/) to view the application.

### Docker configuration

Before launching the container with Docker, make sure to configure `.env.psql` and `.env.production`:

#### Configuration for `.env.psql`

The `.env.psql` file is where you configure the PostgreSQL server credentials, which is also Dockerized.

- `POSTGRES_USER`: Specifies the username for the PostgreSQL server.
- `POSTGRES_PASSWORD`: Specifies the password for the PostgreSQL server.

#### Configuration for `.env.production`

The `.env.production` file is where you configure the application.

- `OKTA_DOMAIN`: Specifies the [Okta](https://okta.com) domain to use.
- `OKTA_API_TOKEN`: Specifies the [Okta](https://okta.com) [API Token](https://developer.okta.com/docs/api/openapi/okta-management/management/tag/ApiToken/) to use.
- `DATABASE_URI`: Specifies the Database connection URI. **Example:** `postgresql://<POSTGRES_USER>:<POSTGRES_PASSWORD>@postgres:5432/<DB_NAME>`. The app runs on async SQLAlchemy: `postgresql://` (and legacy `postgresql+pg8000://`) URIs are normalized to the `asyncpg` driver, `sqlite://` to `aiosqlite`. libpq-style `sslmode=` parameters are translated to asyncpg's `ssl=` connect arg; `verify-ca`/`verify-full` require `sslrootcert` (and, for mutual TLS, `sslcert`/`sslkey`). Deployments behind transaction-mode PgBouncer should disable asyncpg's prepared-statement cache (`statement_cache_size=0`).
- `CLIENT_ORIGIN_URL`: Specifies the origin URL used by plugins (e.g. for building notification URLs).
- `VITE_API_SERVER_URL`: Specifies the API base URL which is used by the frontend. Set to an empty string "" to use the same URL as the frontend.
- `FASTAPI_SENTRY_DSN`: See the [Sentry documentation](https://docs.sentry.io/product/sentry-basics/concepts/dsn-explainer/). **[OPTIONAL] You can safely remove this from your env file**
- `REACT_SENTRY_DSN`: See the [Sentry documentation](https://docs.sentry.io/product/sentry-basics/concepts/dsn-explainer/). **[OPTIONAL] You can safely remove this from your env file**
- `CLOUDFLARE_TEAM_DOMAIN`: Specifies the Team Domain used by [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/).
- `CLOUDFLARE_APPLICATION_AUDIENCE`: Specifies the Audience Tag used by [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/).
- `SECRET_KEY`: Specifies the secret key used to sign the OIDC session cookie. WARNING: Ensure this is something secure you can generate a good secret key using `python -c 'import secrets; print(secrets.token_hex())'`.
- `OIDC_CLIENT_SECRETS`: Specifies the path to your client_secrets.json file or if you prefer, inline the entire JSON string.
- `ALLOWED_HOSTS`: **[REQUIRED for OIDC deployments outside development/test; recommended otherwise]** Comma-separated allowlist of `Host` header values accepted by the app (wildcards like `*.example.com` supported). Rejects spoofed `Host` headers, which would otherwise poison URLs derived from the request (notably the OIDC `redirect_uri`). Cloudflare Access deployments don't hit that path and aren't required to set it, but it remains useful defense-in-depth. Set to your public host, e.g. `access.example.com`.
- `OIDC_OVERWRITE_REDIRECT_URI`: **[OPTIONAL, recommended for OIDC behind a proxy]** Pins the OIDC callback URL handed to your IdP instead of deriving it from the request `Host` header. Set to your registered sign-in redirect URI, e.g. `https://access.example.com/oidc/authorize`.
- `ENABLE_API_DOCS`: **[OPTIONAL]** Set to `true` to expose the auto-generated OpenAPI docs (`/api/docs`) and schema (`/api/openapi.json`) in staging/production. Off by default; the docs are always available in development (`ENV=development`). Both routes stay behind the app's authentication gate, so they're only reachable by authenticated users.
- `ENABLE_MCP`: **[OPTIONAL]** Set to `true` to mount the embedded Model Context Protocol server at `/mcp`. Off by default. See [MCP Server (optional)](#mcp-server-optional) below.
- `MCP_FALLBACK_SCOPES`: **[OPTIONAL]** Comma-separated scopes granted to MCP tokens that carry no `scope` claim. Defaults to `read_all,create_requests` (read + filing requests). Set to `read_all` for read-only MCP sessions, or `""` to fail closed. Only relevant when `ENABLE_MCP=true`.
- `OIDC_MCP_AUDIENCE`: **[REQUIRED when `ENABLE_MCP=true` and `OIDC_SERVER_METADATA_URL` is set]** The OAuth audience to validate against the `aud` claim on incoming MCP bearer tokens. Typically the OAuth client identifier of the MCP application registered with your IdP, e.g. `access-mcp`.
- `MCP_RESOURCE_URL`: **[OPTIONAL]** Canonical public URL of the MCP resource (e.g. `https://access.example.com/mcp`), published in the RFC 9728 metadata document and the 401 `resource_metadata` pointer. Derived from the request when unset; set it explicitly behind a proxy that rewrites Host. Only relevant when `ENABLE_MCP=true`.
- `LOG_LEVEL`: **[OPTIONAL]** Root log level. Defaults to `INFO`.
- `LOG_FORMAT`: **[OPTIONAL]** How application log lines are written to stdout. `plain` (default) writes the bare message. `text` prefixes each line with its source and origin: `[cli:sync] [plugin:my_plugin] WARNING my_plugin: ...`. `json` writes one JSON object per line with `timestamp`, `severity`, `logger`, `source`, `origin`, `message`, and, inside a request, `request_id`. `source` is who invoked the work (`web` or `mcp` for a request, otherwise `server` or `cli:<command>`); `origin` is whose code logged it (`app`, `plugin:<package>`, or `lib:<library>`). Audit log lines (the `access.audit` logger) are written as bare JSON in every format.

**Check out `.env.psql.example` or `.env.production.example` for an example configuration file structure**.

**NOTE:**

If you are using Cloudflare Access, ensure that you configure `CLOUDFLARE_TEAM_DOMAIN` and `CLOUDFLARE_APPLICATION_AUDIENCE`. `SECRET_KEY` and `OIDC_CLIENT_SECRETS` do not need to be set and can be removed from your env file.

Else, if you are using a generic OIDC identity provider (such as Okta), then you should configure `SECRET_KEY` and `OIDC_CLIENT_SECRETS`. `CLOUDFLARE_TEAM_DOMAIN` and `CLOUDFLARE_APPLICATION_AUDIENCE` do not need to be set and can be removed from your env file. Make sure to also mount your `client-secrets.json` file to the container if you don't have it inline.

##### Request expiration

The `access sync` cronjob closes pending requests that have sat too long. Two
environment variables control it, both in seconds, both defaulting to one week:

| Variable | Governs | Default |
| --- | --- | --- |
| `MAX_ACCESS_REQUEST_AGE_SECONDS` | access requests **and** role requests | `604800` |
| `MAX_GROUP_REQUEST_AGE_SECONDS` | group requests | `604800` |

These are environment variables; setting them in an `ACCESS_CONFIG_FILE` JSON
config has no effect.

Set either to `never` to switch off age-based expiration for the request types
it governs:

```
MAX_ACCESS_REQUEST_AGE_SECONDS=never
```

Three things worth knowing:

- **The two are independent.** Raising `MAX_ACCESS_REQUEST_AGE_SECONDS` does not
  raise the group cutoff; set both if you want both changed.
- **Access and role requests share one cutoff.** Disabling
  `MAX_ACCESS_REQUEST_AGE_SECONDS` stops role requests aging out too.
- **`never` does not mean nothing is ever closed.** Access and role requests are
  also closed when the end date the requester asked for has already passed,
  which is a separate check that `never` does not affect. Group requests have no
  such check, so `never` stops their expiration entirely.

A value of `0` or less is rejected at startup: it would close every pending
request on the next sync, and is almost always a mistaken attempt to disable
expiration. Use `never` for that.

Closing a request notifies its requester and its assigned reviewers. A sync run
that closes many requests at once sends a correspondingly large number of
notifications, so on a busy instance it is worth knowing how many requests are
pending past a cutoff or past their requested end date.

##### Requiring request reasons

Set `REQUIRE_REQUEST_REASONS=true` to reject any access, role, or group request
submitted without a reason, whatever tags its target carries. It applies to
every requester, Access admins included, and to requests made through the MCP
server. A reason made only of whitespace counts as missing.

It governs the requester's reason only. Approvers' reasons, and reasons for
adding members or owners directly, still follow the `require_member_reason` and
`require_owner_reason` tag constraints.

The frontend reads the same variable when it is built, to mark the reason field
required, so set it in the build environment as well as at runtime. For the
Docker image, pass it as a build argument
(`docker build --build-arg REQUIRE_REQUEST_REASONS=true .`); `REQUIRE_DESCRIPTIONS`
works the same way. A frontend built without it still works; requests without a
reason are then rejected by the server instead of the form.

### Access application configuration

_All front-end and back-end configuration overrides are **optional**._

The default config for the application is at [`config/config.default.json`](config/config.default.json).

The file is structured with two keys, `FRONTEND` and `BACKEND`, which contain the configuration overrides for the
front-end and back-end respectively.

If you want to override either front-end or back-end values, create your own config file based on 
[`config/config.default.json`](config/config.default.json). Any values that you don't override will fall back to 
the values in the default config.

To use your custom config file, set the `ACCESS_CONFIG_FILE` environment variable to the name of your config
override file in the project-level `config` directory.

### Sample Usage

To override environment variables, create an override config file in the `config` directory. (You can name
this file whatever you want because the name of the file is specified by your `ACCESS_CONFIG_FILE` environment
variable.)

For example, if you want to set the default access time to 5 days in production, you might create a file named
`config.production.json` in the `config` directory:

```json
{
  "FRONTEND": {
    "DEFAULT_ACCESS_TIME": "432000"
  }
}
```

Then, in your `.env.production` file, set the `ACCESS_CONFIG_FILE` environment variable to the name of your
config file:

```
ACCESS_CONFIG_FILE=config.production.json
```

This tells the application to use `config.production.json` for configuration overrides.

#### Frontend Configuration

To override values on the front-end, modify these key-value pairs inside the `FRONTEND` key in your custom config file.

| Name                      | Details                                                                                                                                                                                                  | Example                                                        |
|---------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------|
| `ACCESS_TIME_LABELS`      | Specifies the time access labels to use for dropdowns on the front end. Contains a JSON object of the format `{"NUM_SECONDS": "LABEL"}`.                                                                 | `{"86400": "1 day", "604800": "1 week", "2592000": "1 month"}` |
| `DEFAULT_ACCESS_TIME`     | Specifies the default time access label to use for dropdowns on the front end. Contains a string with a number of seconds corresponding to a key in the access time labels.                              | `"86400"`                                                      |
| `NAME_VALIDATION_PATTERN` | Specifies the regex pattern to use for validating role, group, and tag names.  Should include preceding `^` and trailing `$` but is not a regex literal so omit `/`  at beginning and end of the pattern | `"^[a-zA-Z0-9-]*$"`                                            |
| `NAME_VALIDATION_ERROR`   | Specifies the error message to display when a name does not match the validation pattern.                                                                                                                | `"Name must contain only letters, numbers, and underscores."`  |

The front-end config is loaded in [`vite.config.ts`](vite.config.ts). See
[`src/config/loadAccessConfig.js`](src/config/loadAccessConfig.js) for more details.

#### Backend Configuration

To override values on the back-end, modify these key-value pairs inside the `BACKEND` key in your custom config file.

| Name                      | Details                                                                                                                                                                                            | Example                                                                                |
|---------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------|
| `NAME_VALIDATION_PATTERN` | PCRE regex used for validating role, group, and tag names. Should not explicitly declare pattern boundaries: depending on context, may be used with or without a preceding `^` and a trailing `$`. | `[A-Z][A-Za-z0-9-]*`                                                                   |
| `NAME_VALIDATION_ERROR`   | Error message to display when a name does not match the validation pattern.                                                                                                                        | `Name must start with a capital letter and contain only letters, numbers, and hypens.` |

The back-end config is loaded in [`api/access_config.py`](api/access_config.py).

See [`api/schemas/core_schemas.py`](api/schemas/core_schemas.py) for details about how the pattern override
supplied here will be used.

#### Database Setup

After `docker compose up --build`, you can run the following commands to setup the database:

Create the database in the postgres container:
```
docker compose exec postgres createdb -U <POSTGRES_USER> <DB_NAME>
```

Run the initial migrations and seed the initial data from Okta:
```
docker compose exec discord-access /bin/bash
```

Then run the following commands inside the container:

```
alembic upgrade head
access init <YOUR_OKTA_USER_EMAIL>
```

Visit [http://localhost:3000/](http://localhost:3000/) to view your running version of Access!

### Interactive shell

`access shell` opens a Python REPL with the application context bootstrapped: the database
engine is bound, plugins are loaded, and `db.session` is ready. Use it for one-off inspection
and for repairs that don't yet have a command of their own.

```
access shell
```

In a running container, that is `docker compose exec discord-access access shell` (or
`kubectl exec ... -- access shell`).

The session starts with `db`, every ORM model and operation class, and the query and eager-load
helpers (`select`, `func`, `joinedload`, `selectinload`, ...) already in scope. Statements may
use top-level `await`, which they need to -- the session, the operation classes, and the Okta
service are all async:

```python
>>> group = (await db.session.scalars(
...     select(OktaGroup).where(OktaGroup.name == "App-Example-Owners")
...     .options(selectinload(OktaGroup.active_group_memberships))
... )).one()
>>> [m.user_id for m in group.active_group_memberships]
```

Two things to keep in mind:

- **Work commits when the session ends.** Call `await db.session.rollback()` to discard instead.
- **Relationships are `lazy="raise_on_sql"`.** Reading one you did not eagerly load raises rather
  than emitting a query, so reach for `joinedload` / `selectinload` in the query itself.

Operations run here exactly as they do under the API server, including their Okta calls and
notification hooks -- outside an HTTP request those drain inline, so `await
SomeOperation(...).execute()` returns only once its fan-out has finished. A repair you expect to
run more than once belongs in `api/integrity.py` behind a CLI command with a `--dry-run` flag
(see `fix-unmanaged-groups`), not in shell history.

### CLI commands

Installing the package (`make dev`, or the container image) puts an `access` command on the path.
`access <command> --help` prints the full option list for any of them.

**Setup**, run once when standing up a deployment:

| Command | What it does |
|---|---|
| `access init <admin email>` | Import users, groups, and memberships from Okta, then create the built-in Access app owned by that user. The other two below are its halves, for re-running one without the other. |
| `access import-from-okta` | Import users, groups, and memberships from Okta. Skips each of the three if that table is already populated. |
| `access init-builtin-apps <admin email>` | Create the built-in Access app and its owner group. No-ops if they already exist. |

**Scheduled jobs**, wired up as cronjobs (see [examples/kubernetes](https://github.com/discord/access/tree/main/examples/kubernetes)):

| Command | What it does |
|---|---|
| `access sync` | Reconcile users, groups, and memberships with Okta, and expire requests that have sat too long. Okta is the source of truth by default; `--sync-groups-authoritatively` and `--sync-group-memberships-authoritatively` reverse that and make Access push its state to Okta instead, so reach for them deliberately. `--group-fetch-concurrency` bounds how many groups are fetched from Okta at once. |
| `access notify` | Send expiring-access notifications to the users losing access. `--owner` notifies group owners instead, and `--role-owner` notifies role owners about expiring role-to-group attachments; run all three to cover every audience. |
| `access sync-app-groups` | Invoke the periodic `sync_group` hook for every group of every app with an app-group-lifecycle plugin configured. Each group is its own unit of work, so one failure cannot strand the rest; the command still exits non-zero if any group failed. |

**Repair and cleanup**, run as needed. Each takes `--dry-run` to report without changing anything,
except `prune-redundant-direct-access`, which reports by default and needs `--apply` to commit:

| Command | What it does |
|---|---|
| `access fix-unmanaged-groups` | Re-apply unmanaged status to every group Access has marked unmanaged, which ends the memberships and role associations Access no longer owns and rejects the requests against them. |
| `access fix-role-memberships` | Reconcile each role's memberships against the groups it grants, adding the group memberships a role implies and ending the ones it no longer does. |
| `access cap-role-memberships` | Shorten role memberships that outlast the time limit their role's associated groups impose. The grant-time path bounds a membership as it is granted, so this covers the ones granted before a tag's limit applied. Safe to re-run; a membership already under its limit is skipped. |
| `access prune-redundant-direct-access` | Remove a user's direct grant to a group when a role they hold already grants the same access; the duplicate obscures why they have access and outlives their role membership. By default only grants ending no later than the role coverage are removed, so nobody loses access sooner than they otherwise would; `--allow-shortening` lifts that. Okta group membership is untouched, since the role-based grant survives. |

`access shell` is also available for one-off inspection and repairs that have no command of their
own; see [Interactive shell](#interactive-shell) above.

### Kubernetes Deployment and CronJobs

As Access is a web application packaged with Docker, it can easily be deployed to a Kubernetes cluster. We've included example Kubernetes yaml objects you can use to deploy Access in the [examples/kubernetes](https://github.com/discord/access/tree/main/examples/kubernetes) directory.

These examples include a Deployment, Service, Namespace, and Service Account object for serving the stateless web application. Additionally there are examples for deploying the `access sync` and `access notify` commands as cronjobs to periodically synchronize users, groups, and their memberships and send expiring access notifications respectively.

## MCP Server (optional)

Access can embed a [Model Context Protocol](https://modelcontextprotocol.io/) server alongside the REST API so that MCP-compatible LLM clients (Claude Code, Claude.ai, Cursor, Zed, self-hosted models, …) can browse groups, roles, apps, and requests, and file access requests on the authenticated user's behalf. The feature is **off by default** — operators who don't run LLM tooling pay nothing at runtime.

### Enabling

Set `ENABLE_MCP=true` in your `.env.production`. When the flag is on, Access mounts the MCP server at `POST /mcp` and activates the MCP auth middleware. When off, the `/mcp` route is not registered and the MCP code path is never imported.

`mcp[cli]` is pinned in [`pyproject.toml`](pyproject.toml) and imported unconditionally; only the runtime wiring is gated by the flag.

### Tool surface (v1)

Reads (`list_*` / `get_*`) cover groups, roles, apps, users, tags, audit entries, group memberships, and all five request types. Writes are limited to filing requests — approval, rejection, and direct mutation of groups/roles/apps are intentionally **not** exposed via MCP:

- `create_access_request` — user requests membership or ownership for themselves
- `create_role_request` — role owner requests that a role be granted access to a group
- `create_group_request` — user requests creation of a new group, role, or app group
- `create_app_request` — request an app with owners and initial groups
- `create_deletion_request` — request deletion of an app and its groups

Every tool runs the same authorization predicate and operation pipeline the matching REST endpoint uses, so MCP cannot grant an LLM agent more than the user it's authenticating as.

### App request client contract

Call `create_app_request` as the signed-in user. For example, a client linking an optional Access app to a skill can send these arguments.

```json
{
  "app_name": "Reports",
  "description": "Controls who can read and edit reports",
  "app_groups": [{"name": "Readers"}, {"name": "Editors"}],
  "reason": "Separate report viewing from editing"
}
```

Access creates the Owners group on approval. Omitting owners makes the requester the owner. To specify owners explicitly, pass `owners_group` with `owner_user_ids` or `owner_role_ids` and include the requester if they should remain an owner. Each entry in `app_groups` takes a name, optional description and optional `grants`. Both `grants` and `owners_group` accept arrays of Access IDs under `owner_user_ids`, `owner_role_ids`, `member_user_ids` and `member_role_ids`.

Only `app_name` is always required. Other optional inputs are `tags_to_apply` (tag IDs), `ownership_ending_at` and `membership_ending_at` (ISO timestamps), `access_reason` for the grants, `app_group_lifecycle_plugin` and `plugin_data` (object). REST description, reason, tag and plugin requirements apply.

1. Save the returned `id` with the client record. Poll `get_app_request(app_request_id)` while `status` is `PENDING`. Existing policy can return `APPROVED` or `REJECTED` immediately.
2. On approval, save `approved_app_id`. Resolve the full names in `requested_app_groups` and the generated Owners group (here `App-Reports-Owners`) with `get_group(group_id_or_name)`. Check the app association before saving each group ID.
3. To retire the linked app, call `create_deletion_request(app_id, reason)` with the saved app ID. The reason defaults to an empty string. Save the separate deletion request `id` and poll `get_deletion_request(deletion_request_id)`. Check `app_id` and `status` before removing the link. A rejection leaves the app in place.

Submission and lookup return JSON strings matching the REST detail responses for `/api/app-requests` and `/api/deletion-requests`, including `resolution_reason`. Tool errors use `{"error":"..."}`. Poll by ID instead of resubmitting. A valid retry replaces the same user's pending request for the same app name (case insensitive) or deletion target.

### Scopes (`MCP_FALLBACK_SCOPES`)

Two coarse scopes:

| Scope             | Required by                                                            |
|-------------------|------------------------------------------------------------------------|
| `read_all`        | every `list_*` / `get_*` tool                                          |
| `create_requests` | `create_access_request`, `create_role_request`, `create_group_request`, `create_app_request`, `create_deletion_request` |

When an MCP token carries an explicit `scope` (space-separated) or `scp` (list) claim, that set controls the session. When the claim is absent — the typical case under Cloudflare Managed OAuth today, which does not currently issue scope claims — the operator-configured `MCP_FALLBACK_SCOPES` value is applied. Three meaningful settings:

- `MCP_FALLBACK_SCOPES=read_all,create_requests` *(default)* — read tools plus all request submission tools. Per-tool authorization still applies, so users get no capability beyond what they have via REST.
- `MCP_FALLBACK_SCOPES=read_all` — read-only sessions; LLM agents can browse but cannot file any request via MCP.
- `MCP_FALLBACK_SCOPES=""` — fail-closed; tokens with no scope claim cannot call any tool. The right setting once your provider starts emitting scope claims.

Scopes attenuate — they never grant. A token with `create_requests` still cannot file a role request for a role the user does not own; the per-tool authorization check fires after the scope check.

### Authentication

MCP ships with two built-in auth providers: **Cloudflare Access** and **OIDC**. Each opts in automatically when its config is set. They are mutually exclusive for the MCP surface — the app refuses to start if both `CLOUDFLARE_TEAM_DOMAIN` and `OIDC_SERVER_METADATA_URL` are configured with `ENABLE_MCP=true`.

Both providers do **credential verification** only. Access is a *resource server*: it verifies bearer tokens and publishes discovery metadata (see below), but the OAuth/OIDC flow — `/authorize`, `/token`, dynamic client registration, callbacks — runs on the operator's authorization server (a Cloudflare-Access-style proxy or your IdP), not in Access.

**Cloudflare Access.** Activates when `CLOUDFLARE_TEAM_DOMAIN` is set. Reads the CF-issued JWT from `Cf-Access-Jwt-Assertion`, `Cf-Access-Token`, or `Authorization: Bearer`, verifies it via `verify_cloudflare_token`, and resolves the `email` claim to an `OktaUser`. CF deployments using [Managed OAuth for Access](https://developers.cloudflare.com/cloudflare-one/applications/configure-apps/mcp-servers/) need no extra wiring — enable Managed OAuth on the Access application in the CF dashboard and any MCP-compliant client connects with just the `/mcp` URL.

**OIDC.** Activates when `OIDC_SERVER_METADATA_URL` is set. Reads an OIDC bearer token from `Authorization: Bearer`, fetches the IdP's JWKS via the discovery document, and verifies signature, `iss`, `exp`, and `aud` against `OIDC_MCP_AUDIENCE`. `OIDC_MCP_AUDIENCE` is **required** when OIDC is enabled — skipping audience validation would let a token issued for another resource server authenticate to Access MCP. The MCP OIDC integration is intentionally different from the REST OIDC integration: REST uses a browser session-cookie flow (`api/auth/oidc.py`), MCP uses bearer-token verification (`api/mcp/auth/oidc.py`), because MCP clients aren't browsers and the MCP OAuth spec uses bearer tokens.

For local development there's also a dev provider that activates when `ENV` is `development` or `test`. It resolves `CURRENT_OKTA_USER_EMAIL` to an `OktaUser` and grants the full v1 scope set, so you can exercise tools locally without faking a token.

When every provider defers (no credential present, or the credential is invalid), the MCP middleware emits a `401` whose `WWW-Authenticate` header carries an RFC 9728 `resource_metadata` pointer (see below).

### Client discovery (RFC 9728)

To let a spec-compliant client connect cold with just the `/mcp` URL, Access implements the resource-server half of the [MCP authorization flow](https://modelcontextprotocol.io/docs/tutorials/security/authorization):

- The `401` challenge advertises `WWW-Authenticate: Bearer realm="access", resource_metadata="<url>"`.
- That URL serves a [Protected Resource Metadata](https://datatracker.ietf.org/doc/html/rfc9728) document at `/.well-known/oauth-protected-resource` (and `/.well-known/oauth-protected-resource/mcp`), listing the `resource`, the `authorization_servers` (derived from `OIDC_SERVER_METADATA_URL` / `CLOUDFLARE_TEAM_DOMAIN`), and the supported scopes. It is served unauthenticated so a token-less client can read it.

The client then discovers the authorization server, registers, and runs the `/authorize` + `/token` dance against *that* server — Access never sees those steps. Set `MCP_RESOURCE_URL` to your public `/mcp` URL when running behind a proxy that rewrites Host or terminates TLS; otherwise it's derived from the request. (Cloudflare Managed OAuth handles discovery at the edge, so CF deployments don't depend on this.)

### Audit logging

Every MCP-originated mutation is tagged with `source: "mcp"` in the audit log payload (REST traffic is tagged `source: "web"`). The tag is injected automatically from the active request context — no per-tool plumbing — so an admin investigating an incident can distinguish agent activity from interactive use.

### Endpoint

  `POST https://<your-access-deployment>/mcp`

Standard MCP Streamable HTTP. Any MCP-compliant client connects with just this URL plus the auth credential your registered provider expects.

### Local development

A dev MCP auth provider ships in `api/mcp/auth/dev.py` and activates only when `ENV` is `development` or `test`. In those modes it resolves `CURRENT_OKTA_USER_EMAIL` to an `OktaUser` and grants the full v1 scope set — the same shortcut the REST path takes in `api/auth/dependencies.py`. The Cloudflare provider stays registered but opts out automatically when `CLOUDFLARE_TEAM_DOMAIN` is unset, so the two don't compete.

To exercise the MCP server locally, add to your `.env`:

```
ENABLE_MCP=true
```

Then run `make run-backend` and point an MCP client (Claude Code, mcp-inspector, etc.) at `http://localhost:6060/mcp` with no auth credential. The dev provider grants both `read_all` and `create_requests`, so every tool is reachable.

This path is gated on `ENV` and explicitly defers in any production-style environment, so the dev provider is safe to ship alongside the Cloudflare default.

## Plugins

Access uses the [Python pluggy framework](https://pluggy.readthedocs.io/en/latest/) to allow for new functionality to be added to the system. Plugins are Python packages that are installed into the Access Docker container. For example, a notification plugin could add a new type of notification such as Email, SMS, or a Discord message for when new access requests are made and resolved.

### Creating a Plugin

Plugins in Access follow the conventions defined by the [Python pluggy framework](https://pluggy.readthedocs.io/en/latest/). Access defines several hook specifications you can implement; runnable example plugins for each live under [examples/plugins](https://github.com/discord/access/tree/main/examples/plugins):

| Plugin type | Hook spec | Example(s) |
|-------------|-----------|------------|
| **Notifications** — send messages (Email, SMS, Discord, Slack, …) when access requests are made and resolved | [`NotificationPluginSpec`](https://github.com/discord/access/blob/main/api/plugins/notifications.py) | [notifications](https://github.com/discord/access/tree/main/examples/plugins/notifications), [notifications_slack](https://github.com/discord/access/tree/main/examples/plugins/notifications_slack) |
| **Conditional access** — conditionally approve or deny requests | [`ConditionalAccessPluginSpec`](https://github.com/discord/access/blob/main/api/plugins/conditional_access.py) | [conditional_access](https://github.com/discord/access/tree/main/examples/plugins/conditional_access) |
| **Metrics reporter** — emit counters and histograms to an external metrics backend | [`MetricsReporterPluginSpec`](https://github.com/discord/access/blob/main/api/plugins/metrics_reporter.py) | [datadog_metrics_reporter](https://github.com/discord/access/tree/main/examples/plugins/datadog_metrics_reporter) |
| **App group lifecycle** — expose configurable properties and react to the creation/deletion of app-owned groups | [`AppGroupLifecyclePluginSpec`](https://github.com/discord/access/blob/main/api/plugins/app_group_lifecycle.py) | [app_group_lifecycle_audit_logger](https://github.com/discord/access/tree/main/examples/plugins/app_group_lifecycle_audit_logger) |

Plugins can also extend the `access` CLI with new commands via setuptools entry points — see [health_check_plugin](https://github.com/discord/access/tree/main/examples/plugins/health_check_plugin), which adds an `access health` command.

### Async hook interface (Access 2.0)

As of Access 2.0 the plugin hooks are **async** — Access is an async application and awaits each hook directly on the event loop, with no thread/greenlet bridge. When writing a plugin:

- **Declare hook implementations with `async def`.** This applies to the notification hooks, the conditional-access hooks, the metrics `record_counter` / `record_histogram` hooks, and the app-group-lifecycle *lifecycle* hooks (`group_created`, `group_updated`, `group_deleted`, `group_members_added`, `group_members_removed`, `sync_group`). Access fails fast at startup with a clear error if one of these is registered as a plain `def`.
- **Implement only the hooks Access defines.** Access also fails at startup if a plugin implements a hook its hookspec doesn't define, such as a metrics hook Access 2.0 removed, rather than load it and never call it. To keep an implementation for an Access version that does define the hook, mark it `@hookimpl(optionalhook=True)`.
- **Do blocking I/O off the event loop.** Prefer a native async client — `httpx`, `aiohttp`, or an SDK's async client (e.g. Slack's `AsyncWebClient`, as in [notifications_slack](https://github.com/discord/access/tree/main/examples/plugins/notifications_slack)). Only when a dependency is synchronous-only (no async client available) should you wrap its blocking calls in `await asyncio.to_thread(...)`. Never run blocking network calls directly in an `async def` hook.
- **Plugins integrate with Access only through the plugin interface.** A plugin is self-contained: it never imports `api.operations` or `api.services`, never builds a query, and never touches a database session. `api.models` is fine — the hookspecs are written in terms of those types. If your plugin needs something Access can do, open an issue so it can be added to the interface as a general capability rather than reaching past it.
- **Access owns the transaction: never commit or roll back in a hook.** Access commits after your hook returns and rolls back if it raises. Because that rollback expires every ORM instance Access holds, mutate state only through what the hook was given, and don't hold ORM objects across hook calls.
- **App-group-lifecycle hooks receive an `AppGroupLifecycleContext` rather than a session.** It is bound to your plugin's id — so you never pass `plugin_id` to a capability call, and can't touch another plugin's `plugin_data` — and it carries every Access interaction the hook is allowed. Its method docstrings are the contract, including which status writes survive a failed hook and which deliberately do not. [app_group_lifecycle_google](https://github.com/discord/access/tree/main/examples/plugins/app_group_lifecycle_google) is a full reference implementation.
- **App-group-lifecycle hooks run *after* the HTTP response, not during it.** Access commits the change, answers the request, and then reconciles, so your hook may take as long as the external system needs without holding a user waiting. Outside a request — the `sync-app-groups` CronJob, other CLI commands — hooks still run inline.
- **So write those hooks as reconciliations of current state, not as applications of the delta they are handed.** The group is re-loaded when the hook runs, so it reflects committed state rather than a snapshot (and a group deleted in between is skipped, not reconciled), but the delta arguments are not re-derived: `old_name`/`old_description` are snapshots that may no longer bracket a single rename, and fires from *different* requests are not ordered relative to each other, so "added" and "removed" for the same user can arrive in either order. Take `ctx.lock` if you need mutual exclusion — it is the only mechanism that holds across workers. Treat `members` and the before/after values as a hint about what changed.
- **Delivery is not guaranteed, and `sync_group` is only as much of a safety net as you make it.** A worker killed between the response and the drain drops the fire, as does a request that fails after queuing one. Access does not police what `sync_group` does, so a plugin that implements it as a full idempotent reconciliation converges afterwards and one that does not, does not. One gap it cannot close either way: it sees only current membership, so a delta-based revoke cannot recover a lost `group_members_removed`. If your plugin records events rather than converging state — an audit or notification plugin — expect gaps.
- **`group_deleted` is the exception and runs inline, on the request.** The sweep skips soft-deleted groups, so nothing would revisit a delete that went missing, and the external group would outlive the Access one. Your `group_deleted` therefore blocks the API response — keep it as quick as the external system allows — and the only way to lose it is to raise.
- **Whatever a hook writes is absent from the create/update response the user just got.** Declare `pending_values` on the status property that carries your reconcile state (e.g. `pending_values=("pending",)` on a `sync_status`) and the UI keeps refreshing the group until it moves off them. If you declare them, write a status on *every* reconcile outcome, including the ones where you decide there is nothing to do — an empty status reads as "the hook has not run yet" and the UI will poll for it.
- **Request-path notification hooks receive read-only, detached ORM snapshots.** Every notification raised from an HTTP request — the `*_created` and `*_completed` hooks for access, role, and group requests — runs in a post-response background task, after the request's DB session has been torn down, so Access detaches (`expunge`s) the objects it passes. Read only the attributes Access already loaded — the request, its group/role, a group request's `requested_app`, the requester, and the approvers, and their columns — and don't trigger a lazy load / re-query (there's no live session behind them) or expect mutations to persist. `approvers` is the request's assigned reviewers in every request hook; see `NotificationPluginSpec`. If your notifier needs a wider object graph than what's passed, open an issue so the operation can eager-load it. (The `access_expiring_*` hooks are the exception — they run inline in the syncer CronJob.)
- **Log through `logging.getLogger(__name__)`.** Access attributes a log line to your plugin by matching the logger name against your plugin's top-level package, so lines from the root logger (`logging.warning(...)`) or a logger named outside your package show up as `lib:<name>` instead of `plugin:<package>`. See `LOG_FORMAT` above.
- **These hooks stay synchronous:** the app-group-lifecycle metadata/config-schema/status-schema/validation hooks (`get_plugin_metadata`, `get_plugin_*_config_properties`, `validate_plugin_*_config`, `get_plugin_*_status_properties`). They are pure schema accessors with no I/O.
- **Plugin-contributed CLI commands** (the `access.commands` entry point) run as ordinary Click commands, so they must drive their own async boundary — write an `async def` body and run it with `asyncio.run(...)`, as [health_check_plugin](https://github.com/discord/access/tree/main/examples/plugins/health_check_plugin) does.

### Conditional access for group requests

A group request names the users and roles to make owners and members of the new group; a user's request that names
no owners names its requester, and a service principal is never made an owner. When a `group_request_created` hook approves a request, Access creates the group with
those owners and members, as an approver would. The response's `ending_at` caps the owner grants and
`membership_ending_at` caps the member grants: each can shorten the end date the request asked for but never extend
it, and the new group's tag limits still apply. A rule written when an approval only made the requester the owner
now approves every owner and member the request names, so check `group_request.requested_grants` if a rule should
only approve some of them. The tags' self-add and reason constraints still apply to each grant.

#### Service principal requesters

Once an Access admin registers a service principal, conditional-access and notification plugins receive it as the
`requester` of the group requests it files: a `ServicePrincipal`, not an `OktaUser`. It has a `display_name` and
`owners` but no `email` or other user attributes. A conditional-access rule that reads one of those raises; Access logs
the error and leaves the request pending for its reviewers. A rule that decides only on the group or app approves a
service principal's request as it would a user's. Check `isinstance(requester, ServicePrincipal)` in rules and
notifiers that need to tell them apart.

### Installing a Plugin in the Docker Container

See [Installing into a built image](https://github.com/discord/access/blob/main/examples/plugins/README.md#installing-a-plugin-in-the-docker-container) in the example plugins guide. It covers enabling a bundled example via its default-`false` `--build-arg`, and baking a plugin of your own into an image that builds `FROM` the Access [Dockerfile](https://github.com/discord/access/blob/main/Dockerfile). Installs go into the application virtualenv at `/app/.venv` (the environment gunicorn and the `access` CLI run from) with `uv pip install`.

## License

```
Copyright (C) 2024 Discord Inc.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

For code dependencies, libraries, and frameworks used by this project that are dual-licensed or allow the option under their terms to select either the Apache Version 2.0 License, MIT License, or BSD 3-Clause License, this project selects those licenses for use of those dependencies in that order of preference.
