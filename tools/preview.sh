#!/bin/sh
# Local developer preview of an approved public demo snapshot, no private profiles.
set -eu
cd "$(dirname "$0")/.."
umask 077
test -x .venv/bin/python || { echo 'Use uv sync --locked --python 3.12 first' >&2; exit 1; }
test -f "${HUB_DATA:-data}/catalog.json" || { echo 'Provide a reviewed data/catalog.json first' >&2; exit 1; }
command -v deno >/dev/null || { echo 'Install Deno first' >&2; exit 1; }
scratch=$(mktemp -d /tmp/agent-hub.XXXXXXXX)
export HUB_BIND=127.0.0.1 HUB_DOMAIN=localhost HUB_PROFILES="$scratch/no-profiles" HUB_SOCKET="$scratch/worker.sock"
export HUB_REQUIRE_WORKER=1
.venv/bin/python -I -B runner/supervisor.py &
worker=$!
web=
cleanup() {
  if test -n "$web"; then kill "$web" 2>/dev/null || true; wait "$web" 2>/dev/null || true; fi
  kill "$worker" 2>/dev/null || true
  wait "$worker" 2>/dev/null || true
  if test -S "$HUB_SOCKET"; then unlink "$HUB_SOCKET"; fi
  rmdir "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' HUP TERM
.venv/bin/python -m agenthub gateway &
web=$!
wait "$web"
web=
