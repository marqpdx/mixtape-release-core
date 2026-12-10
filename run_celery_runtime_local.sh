#!/usr/bin/env bash
# ./run_celery_runtime_local.sh
# The laptop's copy of crossroads-celery-runtime.service (Service Trust ST-3): the only worker
# that may run a person's Claude CLI as a pool user, through `sudo -n -H -u mxr-... claude`.
# Needs the laptop runtime user, /usr/local/bin/claude and /etc/sudoers.d/mixtape-runtimes
# (CTO-run steps; puddlejump zz/build-plan-course-interview-in-mixtape-2026-12-09.md, V0).
# One process at a time, as on Cass. /usr/local/bin comes first on PATH because core finds the CLI
# with shutil.which("claude"); the sudo rule allows only /usr/local/bin/claude, not ~/.local/bin.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ ! -x /usr/local/bin/claude ]; then
  echo "run_celery_runtime_local.sh: /usr/local/bin/claude is missing; install the runtime CLI first." >&2
  exit 1
fi

PATH="/usr/local/bin:$PATH" \
CELERY_POOL=prefork \
CELERY_CONCURRENCY=1 \
CELERY_QUEUES=runtime \
CELERY_NODE_NAME=runtime-worker@%h \
"$SCRIPT_DIR/run_celery_local.sh"
