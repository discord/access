#!/usr/bin/env bash
# Build the production frontend and serve it from FastAPI on a freshly seeded
# SQLite database, for the screenshot harness (`npm run screenshots`).
#
# Everything is local and fake: the database is recreated from
# scripts/screenshots/seed.py on every start, and Okta is not configured.
#
# Environment:
#   SCREENSHOTS_PORT        port to serve on (default 6070)
#   SCREENSHOTS_SKIP_BUILD  set to 1 to reuse an existing build/ directory
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PORT="${SCREENSHOTS_PORT:-6070}"
DB_PATH="$ROOT/instance/screenshots.db"

# The API reads `.env` from its working directory. Run the server from an empty
# directory so a developer's own `.env` (and its Okta credentials) is never
# picked up by the screenshot server.
RUN_DIR="$ROOT/instance/screenshots-run"
mkdir -p "$RUN_DIR"

export ENV=development
export DATABASE_URI="sqlite:///$DB_PATH"
export CURRENT_OKTA_USER_EMAIL="avery.admin@example.com"
export CLIENT_ORIGIN_URL="http://127.0.0.1:$PORT"
unset OKTA_DOMAIN OKTA_API_TOKEN

cd "$ROOT"
rm -f "$DB_PATH"
uv run alembic upgrade head
uv run python scripts/screenshots/seed.py

if [[ "${SCREENSHOTS_SKIP_BUILD:-0}" != "1" ]]; then
  # Same as `npm run build`, minus the operator's `.env.production`: an empty
  # API URL makes the app call the API on the origin that served it.
  VITE_API_SERVER_URL="" npx vite build --logLevel warn
fi

cd "$RUN_DIR"
exec uv run --project "$ROOT" uvicorn --app-dir "$ROOT" api.asgi:app --host 127.0.0.1 --port "$PORT"
