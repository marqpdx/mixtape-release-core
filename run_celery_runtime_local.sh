#!/usr/bin/env bash
# ./run_celery_runtime_local.sh
# The laptop's copy of crossroads-celery-runtime.service (Service Trust ST-3): the only worker
# that may run a person's Claude CLI as a pool user, through `sudo -n -H -u mxr-... claude`.
# Needs the laptop runtime user, /usr/local/bin/claude and /etc/sudoers.d/mixtape-runtimes
# (CTO-run steps; puddlejump zz/build-plan-course-interview-in-mixtape-2026-12-09.md, V0).
# Runs from /var/mxr, not your home folder: the login task starts the CLI with no cwd of its own, and
# the pool user cannot enter your home. One process at a time, as on Cass. /usr/local/bin comes first on PATH because core finds the CLI
# with shutil.which("claude"); the sudo rule allows only /usr/local/bin/claude, not ~/.local/bin.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# The test call and each turn run the CLI in a scratch or Dialogue folder. The default parent is
# $TMPDIR (/var/folders/..., mode 700, yours), which the pool user cannot enter, so both live under
# /var/mxr: owned by you, traversable by the pool user. Create them once (the CTO runs this):
#   sudo install -d -o "$USER" -g staff -m 755 /var/mxr/scratch /var/mxr/dialogues
for d in /var/mxr/scratch /var/mxr/dialogues; do
  if [ ! -d "$d" ] || [ ! -w "$d" ]; then
    echo "run_celery_runtime_local.sh: $d is missing or not writable by you; see the comment above." >&2
    exit 1
  fi
done

if [ ! -x /usr/local/bin/claude ]; then
  echo "run_celery_runtime_local.sh: /usr/local/bin/claude is missing; install the runtime CLI first." >&2
  exit 1
fi

PATH="/usr/local/bin:$PATH" \
CELERY_RUN_CWD=/var/mxr \
CLAUDE_SCRATCH_ROOT=/var/mxr/scratch \
ATRIUM_DIALOGUE_ROOT=/var/mxr/dialogues \
CELERY_POOL=prefork \
CELERY_CONCURRENCY=1 \
CELERY_QUEUES=runtime \
CELERY_NODE_NAME=runtime-worker@%h \
COURSE_INTERVIEW_STAGING=1 \
"$SCRIPT_DIR/run_celery_local.sh"
