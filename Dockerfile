# Build step #1: build the React front end
FROM node:26-alpine AS build-step
WORKDIR /app
ENV PATH=/app/node_modules/.bin:$PATH
# Pin npm >= 11.16 so the v12 install defaults in .npmrc are enforced
# regardless of the npm bundled with the base image. Run before copying the
# project so this step isn't gated by package.json "engines".
RUN npm install -g npm@11.16.0
COPY .npmrc index.html package.json package-lock.json tsconfig.json vite.config.ts .env.production* ./
COPY ./src ./src
COPY ./public ./public
COPY ./config ./config

RUN npm install
RUN touch .env.production
# Set Vite environment variables
ENV VITE_API_SERVER_URL=""
ENV NODE_ENV=production
# The release the browser SDK reports on every event, and the release the uploaded source maps
# are filed under. Empty for a plain `docker build`, which reports events with no release.
ARG SENTRY_RELEASE=""
ENV SENTRY_RELEASE=$SENTRY_RELEASE
# Frontend halves of the REQUIRE_* toggles, which vite.config.ts reads at build time. Declared
# without defaults so that, when not passed, they stay unset rather than empty: vite.config.ts
# lets the process environment override .env.production, and an empty value would mask a
# toggle set there.
ARG REQUIRE_DESCRIPTIONS
ARG REQUIRE_REQUEST_REASONS
# One build produces both the assets that ship and the source maps that explain them. Uploading
# from a second build would file maps against a bundle nobody serves: @sentry/vite-plugin injects
# a debug id into every asset, which changes its content hash, so two builds of the same commit
# disagree on the hashed filenames Sentry matches against.
#
# Every secret here is optional and none are available on forks, where the loop below leaves the
# SENTRY_* variables unset, vite.config.ts skips the plugin, and this is an ordinary production
# build with no source maps. Likewise ACCESS_CONFIG_OVERRIDE: without it the frontend builds
# against config/config.default.json.
RUN --mount=type=secret,id=ACCESS_CONFIG_OVERRIDE \
  --mount=type=secret,id=SENTRY_AUTH_TOKEN \
  --mount=type=secret,id=SENTRY_ORG \
  --mount=type=secret,id=SENTRY_PROJECT \
  if [ -s /run/secrets/ACCESS_CONFIG_OVERRIDE ]; then \
    cp /run/secrets/ACCESS_CONFIG_OVERRIDE config/config.override.json; \
  fi; \
  for secret in SENTRY_AUTH_TOKEN SENTRY_ORG SENTRY_PROJECT; do \
    if [ -s "/run/secrets/$secret" ]; then export "$secret=$(cat "/run/secrets/$secret")"; fi; \
  done; \
  ACCESS_CONFIG_FILE=$(test -f config/config.override.json && echo config.override.json) npm run build

# Build step #2: build the API with the client as static files
# Keep the tag's version in step with .python-version; the docker-build workflow
# fails when they differ.
FROM python:3.13
ARG SENTRY_RELEASE=""
WORKDIR /app

# Pull the uv binary from its published image and point it at the base
# image's interpreter (UV_PYTHON_DOWNLOADS=0: no managed-Python download).
# The project venv lives at /app/.venv; putting it on PATH exposes both
# `gunicorn` and the `access` console script (entry point api.cli:cli)
# for CronJobs and other CLI invocations.
COPY --from=ghcr.io/astral-sh/uv:0.11.10 /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=0 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

COPY --from=build-step /app/build ./build

# Install dependencies first from the frozen lockfile (this layer is cached
# until pyproject.toml/uv.lock change), then the project itself. --no-dev
# keeps the dev/test dependency groups out of the production image.
#
# --python names the base image's interpreter by path because the image also
# carries Debian's system Python under /usr/bin, which uv would otherwise accept
# for a matching version. It is a flag rather than UV_PYTHON so that later
# `uv pip install`s (the plugins below, and images built FROM this one) still
# target /app/.venv instead of that interpreter.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project --no-dev --python /usr/local/bin/python3
COPY ./api ./api
COPY ./migrations ./migrations
COPY ./config ./config
COPY alembic.ini ./

RUN uv sync --frozen --no-dev --python /usr/local/bin/python3

# Constrain every later `uv pip install` (the plugin installs below, and any in an
# image built FROM this one) to the exact versions in uv.lock. `uv pip install`
# does not honor the app's own requirements, so without this a plugin that asks
# for a different version of a locked package silently replaces it in the venv.
# With it, that plugin fails the build instead. Packages not in the lock (a
# plugin's own dependencies) resolve freely. Unhashed, since plugin packages
# carry no hashes; the app's own installs above are already hash-checked.
RUN uv export --frozen --no-dev --no-hashes --no-emit-project --no-header -q -o /app/constraints.txt
ENV UV_CONSTRAINT=/app/constraints.txt

# --- Optional example plugins -------------------------------------------------
# The example plugins under examples/plugins/ are opt-in. Each installs into the
# app venv only when its build arg is set to "true" (default "false"), so the
# default image ships without them and derived images enable just what they want:
#   docker build --build-arg INSTALL_SLACK_NOTIFICATIONS_PLUGIN=true .
# Installs use `uv pip install` because the venv at /app/.venv has no `pip`;
# plain `pip` would install into the system interpreter where the app won't find
# it. A plugin's requirements.txt is installed first when present (no example
# ships one, but your own plugin may keep runtime deps there rather than in its
# project metadata). See examples/plugins/README.md for the full list and for
# how to bake in your own plugin. These installs are constrained to uv.lock via
# UV_CONSTRAINT above.
ARG INSTALL_AUDIT_LOGGER_PLUGIN="false"
ARG INSTALL_CONDITIONAL_ACCESS_PLUGIN="false"
ARG INSTALL_DATADOG_METRICS_PLUGIN="false"
ARG INSTALL_GOOGLE_GROUP_LIFECYCLE_PLUGIN="false"
ARG INSTALL_HEALTH_CHECK_PLUGIN="false"
ARG INSTALL_NOTIFICATIONS_PLUGIN="false"
ARG INSTALL_SLACK_NOTIFICATIONS_PLUGIN="false"
# Bind-mount the plugin sources for the length of this RUN only: enabled plugins
# are installed (non-editable) into /app/.venv, so nothing needs to persist in
# the final image and the default (all-false) build stays byte-identical.
# `rw` is required, not incidental: setuptools' build_wheel writes
# <name>.egg-info/ into the source directory, so a read-only mount fails the
# build with "could not create '<name>.egg-info': Read-only file system". That
# is a property of the setuptools backend, not of how a plugin declares its
# metadata, so it still holds now that every example uses pyproject.toml.
# BuildKit discards writes to an `rw` bind mount, so the scratch egg-info still
# never reaches the image.
RUN --mount=type=bind,source=examples/plugins,target=examples/plugins,rw \
    set -eu; \
    install_plugin() { \
        if [ -f "$1/requirements.txt" ]; then uv pip install -r "$1/requirements.txt"; fi; \
        uv pip install "$1"; \
    }; \
    if [ "$INSTALL_AUDIT_LOGGER_PLUGIN" = "true" ]; then install_plugin ./examples/plugins/app_group_lifecycle_audit_logger; else echo "Skipping app_group_lifecycle_audit_logger plugin"; fi; \
    if [ "$INSTALL_CONDITIONAL_ACCESS_PLUGIN" = "true" ]; then install_plugin ./examples/plugins/conditional_access; else echo "Skipping conditional_access plugin"; fi; \
    if [ "$INSTALL_DATADOG_METRICS_PLUGIN" = "true" ]; then install_plugin ./examples/plugins/datadog_metrics_reporter; else echo "Skipping datadog_metrics_reporter plugin"; fi; \
    if [ "$INSTALL_GOOGLE_GROUP_LIFECYCLE_PLUGIN" = "true" ]; then install_plugin ./examples/plugins/app_group_lifecycle_google; else echo "Skipping app_group_lifecycle_google plugin"; fi; \
    if [ "$INSTALL_HEALTH_CHECK_PLUGIN" = "true" ]; then install_plugin ./examples/plugins/health_check_plugin; else echo "Skipping health_check_plugin plugin"; fi; \
    if [ "$INSTALL_NOTIFICATIONS_PLUGIN" = "true" ]; then install_plugin ./examples/plugins/notifications; else echo "Skipping notifications plugin"; fi; \
    if [ "$INSTALL_SLACK_NOTIFICATIONS_PLUGIN" = "true" ]; then install_plugin ./examples/plugins/notifications_slack; else echo "Skipping notifications_slack plugin"; fi

ENV ENV=production
ENV SENTRY_RELEASE=$SENTRY_RELEASE

EXPOSE 3000

CMD ["gunicorn", "-w", "4", "-t", "600", "-b", ":3000", "-k", "uvicorn.workers.UvicornWorker", "--access-logfile", "-", "api.asgi:app"]
