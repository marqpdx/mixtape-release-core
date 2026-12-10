#!/usr/bin/env bash
# ./run_celery_local.sh
set -euo pipefail

# --- locate repo + app root ---
REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"
APP_ROOT="${APP_ROOT:-}"

if [[ -z "${APP_ROOT}" ]]; then
  if [[ -f "$REPO_ROOT/app/manage.py" ]]; then
    APP_ROOT="$REPO_ROOT/app"
  else
    APP_ROOT="$(dirname "$(find "$REPO_ROOT" -maxdepth 2 -name manage.py -print -quit || true)")"
  fi
fi

if [[ ! -f "$APP_ROOT/manage.py" ]]; then
  echo "❌ Could not find manage.py (APP_ROOT=$APP_ROOT). Set APP_ROOT and retry."
  exit 1
fi

# --- venv ---
if [[ ! -f "$REPO_ROOT/env/bin/activate" ]]; then
  echo "❌ venv not found at $REPO_ROOT/env. Create it first."
  exit 1
fi
# shellcheck disable=SC1091
source "$REPO_ROOT/env/bin/activate"

# --- load .env (optional) ---
if [[ -f "$REPO_ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$REPO_ROOT/.env"
  set +a
fi

cd "$APP_ROOT"

# --- Django + Python path ---
export DJANGO_ENV="${DJANGO_ENV:-dev}"
export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-mixtape.settings.dev}"
export PYTHONPATH="${APP_ROOT}${PYTHONPATH:+:${PYTHONPATH}}"

# Optional: run the worker from another folder. PYTHONPATH above is absolute, so imports still work.
# The runtime worker uses it: the CLI it starts as a pool user inherits this folder, and the pool
# user cannot enter your home folder (the fence the V0 check proved).
if [[ -n "${CELERY_RUN_CWD:-}" ]]; then
  cd "$CELERY_RUN_CWD"
fi

# --- CRITICAL: Force PyTorch CPU-only mode (prevents MPS crashes) ---
export PYTORCH_ENABLE_MPS_FALLBACK=0
export CUDA_VISIBLE_DEVICES=""
export OMP_NUM_THREADS=4

# --- queue naming ---
# SHARED_RABBIT_CHAT_QUEUE is the application default / Livewire queue.
# CELERY_QUEUES controls what this worker consumes.
export SHARED_RABBIT_CHAT_QUEUE="${SHARED_RABBIT_CHAT_QUEUE:-mixtape_shared_rabbit_chat_queue_stage}"
CELERY_QUEUES="${CELERY_QUEUES:-${SHARED_RABBIT_CHAT_QUEUE}}"

# --- show config snapshot ---
echo "📁 APP_ROOT:               $APP_ROOT"
echo "🌱 DJANGO_ENV:             $DJANGO_ENV"
echo "⚙️  DJANGO_SETTINGS_MODULE: $DJANGO_SETTINGS_MODULE"
echo "🧩 PYTHONPATH:             $PYTHONPATH"
echo "📬 Default queue:          $SHARED_RABBIT_CHAT_QUEUE"
echo "📬 Queues (consume):       $CELERY_QUEUES"
echo "🐰 Broker:                 ${CELERY_BROKER_URL:-<not set>}"

# --- worker tuning (local overrides) ---
# For transcription workers on macOS, run with: CELERY_POOL=solo CELERY_CONCURRENCY=1
CELERY_POOL="${CELERY_POOL:-prefork}"
CELERY_CONCURRENCY="${CELERY_CONCURRENCY:-4}"
CELERY_PREFETCH_MULTIPLIER="${CELERY_PREFETCH_MULTIPLIER:-1}"
CELERY_NODE_NAME="${CELERY_NODE_NAME:-local-worker@%h}"

# --- run worker ---
# Default: standard worker for general queues
exec celery -A mixtape.celery_app worker \
  --loglevel=info \
  --concurrency="$CELERY_CONCURRENCY" \
  --prefetch-multiplier="$CELERY_PREFETCH_MULTIPLIER" \
  -P "$CELERY_POOL" \
  -Q "$CELERY_QUEUES" \
  -n "$CELERY_NODE_NAME"





# #!/usr/bin/env bash
# # ./run_celery_local.sh
# set -euo pipefail

# # repo root is the directory of this script
# REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"

# # venv
# source "$REPO_ROOT/env/bin/activate"

# # Find project root (directory that contains manage.py)
# if [ -f "$REPO_ROOT/app/manage.py" ]; then
#   APP_ROOT="$REPO_ROOT/app"
# else
#   # fallback: search one level deep
#   APP_ROOT="$(dirname "$(find "$REPO_ROOT" -maxdepth 2 -name manage.py -print -quit)")"
# fi

# if [ ! -f "$APP_ROOT/manage.py" ]; then
#   echo "❌ Could not find manage.py. Set APP_ROOT manually."
#   exit 1
# fi

# cd "$APP_ROOT"

# # Project package (adjust if different)
# export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-mixtape.settings.dev}"

# # Ensure Python can import from APP_ROOT
# export PYTHONPATH="$APP_ROOT${PYTHONPATH:+:${PYTHONPATH}}"

# # Queue from env (fallback dev_queue)
# export SHARED_RABBIT_CHAT_QUEUE="${CELERY_TASK_DEFAULT_QUEUE:-stage_queue}"

# echo "📁 APP_ROOT: $APP_ROOT"
# echo "⚙️  DJANGO_SETTINGS_MODULE: $DJANGO_SETTINGS_MODULE"
# echo "🧩 PYTHONPATH: $PYTHONPATH"
# echo "📬 Queue: $CELERY_TASK_DEFAULT_QUEUE"

# # Start worker
# celery -A mixtape worker \
#   --loglevel=info \
#   --concurrency=5 \
#   --prefetch-multiplier=5 \
#   -Q "$CELERY_TASK_DEFAULT_QUEUE" \
#   -n release-worker@%h
