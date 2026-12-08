# inkwell/stackroom_integration_service.py
#
# Orchestrates Django → Stackroom ingest and deactivation.
# Called by Celery tasks; never called directly from views or signals.

from __future__ import annotations

import logging
from uuid import UUID

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from inkwell.models import StackroomSyncState
from inkwell.stackroom_adapters import get_adapter
from stackroom_client import StackroomClientError, delete_source_file, get_ingest_run, ingest_text

logger = logging.getLogger(__name__)

# Stackroom answers an ingest POST as soon as it has accepted the work; the pipeline
# (chunk, embed, index) runs afterwards. A filing is "synced" only once the run says
# success, so ingest_object leaves it "pending" and confirm_ingest settles it.
CONFIRM_MAX_CHECKS = 20  # about 14 minutes with the backoff below


def confirm_delay(attempt: int) -> int:
    """Seconds before check number `attempt` (0-based): 5, 10, ... capped at 60."""
    return min(5 * (attempt + 1), 60)


def _get_or_create_sync_state(obj, adapter_name: str) -> StackroomSyncState:
    ct = ContentType.objects.get_for_model(obj, for_concrete_model=False)
    sync_state, _ = StackroomSyncState.objects.get_or_create(
        content_type=ct,
        object_id=str(obj.pk),
        adapter_name=adapter_name,
        defaults={"status": StackroomSyncState.STATUS_PENDING},
    )
    return sync_state


def ingest_object(obj, *, reason: str, force: bool = False) -> StackroomSyncState:
    adapter = get_adapter(obj)
    sync_state = _get_or_create_sync_state(obj, adapter.adapter_name)

    if not adapter.should_reingest(sync_state, obj, force=force):
        return sync_state

    sync_state.status = StackroomSyncState.STATUS_PENDING
    sync_state.last_error = ""
    sync_state.save(update_fields=["status", "last_error", "updated_at"])

    try:
        text = adapter.build_text(obj)
        if not text.strip():
            logger.info("Stackroom ingest skipped — empty text: %s %s", adapter.adapter_name, obj.pk)
            return sync_state

        library_id = adapter.get_library_id(obj)
        result = ingest_text(
            library_id=library_id,
            source_path=adapter.get_source_path(obj),
            filename=adapter.get_filename(obj),
            text=text,
            artifact_type=adapter.artifact_type,
        )

        sync_state.stackroom_library_id = library_id
        if result.get("source_file_id"):
            sync_state.stackroom_source_file_id = UUID(result["source_file_id"])
        sync_state.last_error = ""
        metadata = {**(sync_state.metadata or {}), "reason": reason}
        content_hash = result.get("hash_sha256", adapter.current_hash(obj))
        run_id = result.get("run_id")

        if result.get("already_current"):
            # Stackroom already holds this exact content; nothing new to wait for.
            sync_state.status = StackroomSyncState.STATUS_SYNCED
            sync_state.last_ingested_at = timezone.now()
            sync_state.last_synced_hash = content_hash
            sync_state.metadata = metadata
        else:
            # Accepted, not done. Stay pending until the run reports.
            sync_state.status = StackroomSyncState.STATUS_PENDING
            sync_state.metadata = {**metadata, "run_id": run_id, "pending_hash": content_hash}
        sync_state.save(update_fields=[
            "status", "last_ingested_at", "last_synced_hash",
            "stackroom_library_id", "stackroom_source_file_id",
            "last_error", "metadata", "updated_at",
        ])

        if not result.get("already_current"):
            if run_id:
                from inkwell.tasks.stackroom_integration import confirm_ingest_task
                confirm_ingest_task.apply_async(
                    kwargs={"sync_state_id": str(sync_state.pk), "run_id": str(run_id), "attempt": 0},
                    countdown=confirm_delay(0),
                    queue="commons",
                )
            else:
                logger.warning(
                    "Stackroom accepted ingest with no run_id; cannot confirm: %s %s",
                    adapter.adapter_name, obj.pk,
                )

    except StackroomClientError as exc:
        logger.warning("Stackroom ingest failed: %s %s — %s", adapter.adapter_name, obj.pk, exc)
        sync_state.status = StackroomSyncState.STATUS_FAILED
        sync_state.last_error = str(exc)
        sync_state.save(update_fields=["status", "last_error", "updated_at"])

    return sync_state


def deactivate_object(obj, *, reason: str) -> StackroomSyncState | None:
    adapter = get_adapter(obj)
    ct = ContentType.objects.get_for_model(obj, for_concrete_model=False)
    sync_state = StackroomSyncState.objects.filter(
        content_type=ct,
        object_id=str(obj.pk),
        adapter_name=adapter.adapter_name,
    ).first()

    if sync_state is None:
        return None

    if sync_state.stackroom_source_file_id:
        try:
            delete_source_file(sync_state.stackroom_source_file_id)
        except StackroomClientError as exc:
            logger.warning(
                "Stackroom deactivate failed: %s %s — %s", adapter.adapter_name, obj.pk, exc
            )
    else:
        # source_file_id is null — ingest never completed or source_file_id was never
        # recorded. Stackroom cleanup is skipped; any SourceFile and blob that were
        # partially created will remain until a reconciliation pass (SR4-M2).
        logger.warning(
            "Stackroom deactivate skipped — no source_file_id recorded: adapter=%s object_pk=%s "
            "sync_status=%s library_id=%s",
            adapter.adapter_name, obj.pk,
            sync_state.status, sync_state.stackroom_library_id,
        )

    sync_state.status = StackroomSyncState.STATUS_DEACTIVATED
    sync_state.metadata = {**(sync_state.metadata or {}), "deactivation_reason": reason}
    sync_state.save(update_fields=["status", "metadata", "updated_at"])
    return sync_state


def confirm_ingest(sync_state_id, run_id) -> str:
    """
    Settle a pending filing from its Stackroom run. Returns one of:
      "synced"  the run succeeded; the filing is now synced
      "failed"  the run failed (or is gone); the filing is failed with the reason
      "waiting" the run is still going, or Stackroom could not be asked just now
      "stale"   the filing moved on (re-ingested, deactivated); nothing changed
    """
    sync_state = StackroomSyncState.objects.filter(pk=sync_state_id).first()
    if (
        sync_state is None
        or sync_state.status != StackroomSyncState.STATUS_PENDING
        or (sync_state.metadata or {}).get("run_id") != str(run_id)
    ):
        return "stale"

    try:
        run = get_ingest_run(library_id=sync_state.stackroom_library_id, run_id=run_id)
    except StackroomClientError as exc:
        if exc.status_code != 404:
            logger.warning("Stackroom run check failed, will retry: run %s — %s", run_id, exc)
            return "waiting"
        run = {"status": "failed", "errors": [{"code": "RUN_NOT_FOUND", "detail": "Stackroom has no such run"}]}

    status = run.get("status")
    if status == "success":
        metadata = dict(sync_state.metadata or {})
        sync_state.status = StackroomSyncState.STATUS_SYNCED
        sync_state.last_ingested_at = timezone.now()
        sync_state.last_synced_hash = metadata.pop("pending_hash", "") or sync_state.last_synced_hash
        sync_state.last_error = ""
        sync_state.metadata = metadata
        sync_state.save(update_fields=[
            "status", "last_ingested_at", "last_synced_hash", "last_error", "metadata", "updated_at",
        ])
        return "synced"
    if status not in ("pending", "running"):  # failed, or partial: it will not get better by waiting
        errors = run.get("errors") or []
        reason = "; ".join(f"{e.get('code', 'ERROR')}: {e.get('detail', '')}" for e in errors) or f"pipeline ended {status}"
        sync_state.status = StackroomSyncState.STATUS_FAILED
        sync_state.last_error = reason[:2000]
        sync_state.save(update_fields=["status", "last_error", "updated_at"])
        logger.warning("Stackroom pipeline failed: sync_state %s run %s — %s", sync_state.pk, run_id, reason)
        return "failed"
    return "waiting"
