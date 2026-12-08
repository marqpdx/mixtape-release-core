from __future__ import annotations

import logging

from celery import shared_task
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist

logger = logging.getLogger(__name__)


def _load_object(content_type_id: int, object_id: str):
    ct = ContentType.objects.get_for_id(content_type_id)
    model_class = ct.model_class()
    if model_class is None:
        raise LookupError(f"ContentType {content_type_id} has no model class")
    return model_class.objects.get(pk=object_id)


@shared_task(bind=True, max_retries=3, default_retry_delay=15)
def ingest_object_task(self, *, content_type_id: int, object_id: str, reason: str, force: bool = False):
    try:
        obj = _load_object(content_type_id, object_id)
    except ObjectDoesNotExist:
        logger.info("Stackroom ingest target gone before task ran: ct=%s id=%s", content_type_id, object_id)
        return {"status": "missing"}

    try:
        from inkwell.stackroom_integration_service import ingest_object
        sync_state = ingest_object(obj, reason=reason, force=force)
        return {"status": sync_state.status, "object_id": object_id}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=2 ** self.request.retries)


@shared_task
def confirm_ingest_task(*, sync_state_id: str, run_id: str, attempt: int = 0):
    """Ask Stackroom whether an accepted ingest finished; re-queue itself, bounded, until it says."""
    from inkwell.stackroom_integration_service import CONFIRM_MAX_CHECKS, confirm_delay, confirm_ingest

    outcome = confirm_ingest(sync_state_id, run_id)
    if outcome == "waiting":
        if attempt + 1 < CONFIRM_MAX_CHECKS:
            confirm_ingest_task.apply_async(
                kwargs={"sync_state_id": sync_state_id, "run_id": run_id, "attempt": attempt + 1},
                countdown=confirm_delay(attempt + 1),
                queue="commons",
            )
        else:
            # Left pending on purpose: pending is re-sent on the next save, and a duplicate
            # of a run that did finish settles as already current.
            logger.warning("Stackroom run %s still unsettled after %d checks: sync_state %s",
                           run_id, CONFIRM_MAX_CHECKS, sync_state_id)
    return {"status": outcome, "sync_state_id": sync_state_id}


@shared_task(bind=True, max_retries=3, default_retry_delay=15)
def deactivate_object_task(self, *, content_type_id: int, object_id: str, reason: str):
    try:
        obj = _load_object(content_type_id, object_id)
    except ObjectDoesNotExist:
        logger.info("Stackroom deactivate target gone before task ran: ct=%s id=%s", content_type_id, object_id)
        return {"status": "missing"}

    try:
        from inkwell.stackroom_integration_service import deactivate_object
        sync_state = deactivate_object(obj, reason=reason)
        if sync_state is None:
            return {"status": "noop", "object_id": object_id}
        return {"status": sync_state.status, "object_id": object_id}
    except Exception as exc:
        raise self.retry(exc=exc, countdown=2 ** self.request.retries)
