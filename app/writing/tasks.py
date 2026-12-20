# writing/tasks.py

import json
import logging
import hashlib
import os
import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from celery import shared_task

from concord.services.whisper import transcribe_audio
from writing.models import Seed

logger = logging.getLogger(__name__)


@shared_task(queue="polling")
def publish_scheduled_leaf_placements():
    from writing.models import LeafPlacement
    from writing.producers import on_leaf_appeared

    now = timezone.now()
    with transaction.atomic():
        due = list(LeafPlacement.objects.select_for_update(skip_locked=True).filter(
            status='scheduled', scheduled_for__lte=now, deleted_at__isnull=True,
            leaf__deleted_at__isnull=True,
        ).order_by('scheduled_for', 'pk')[:100])
        for placement in due:
            placement.status = 'active'
            placement.appeared_at = now
            placement.save(update_fields=['status', 'appeared_at', 'updated_at'])
            transaction.on_commit(lambda placement=placement: on_leaf_appeared(placement))
    return {'published': len(due)}


@shared_task(queue="polling")
def publish_due_follow_notifications():
    from fundamentals.models import Follow
    from writing.follow_feed import notify_follow
    count = 0
    for follow_id in Follow.objects.filter(deleted_at__isnull=True).values_list('pk', flat=True).iterator():
        count += notify_follow(follow_id)
    return {'notified': count}


@shared_task(queue="polling")
def publish_scheduled_pieces():
    """
    Beat task: flip WritingPieces from status='scheduled' to 'published'
    when their scheduled_for time has arrived.
    Runs every 60s.
    """
    from django.utils.timezone import now
    from writing.models import WritingPiece

    due = WritingPiece.objects.filter(
        status="scheduled",
        scheduled_for__lte=now(),
    ).select_related("author")

    count = 0
    for piece in due:
        try:
            piece.publish()
            count += 1
            logger.info("[scheduler] Published piece %s (%s)", piece.id, piece.slug)
        except Exception as exc:
            logger.error("[scheduler] Failed to publish piece %s: %s", piece.id, exc, exc_info=True)

    return {"published": count}


def _notify_seed_transcribed(seed: Seed) -> None:
    """Push seed:transcribed to the owner's socket via Livewire /notify. Fire-and-forget."""
    livewire_url = getattr(settings, "LIVEWIRE_INTERNAL_URL", "http://127.0.0.1:5001")
    secret = getattr(settings, "LIVEWIRE_NOTIFY_SECRET", "")
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["X-Notify-Secret"] = secret
    try:
        requests.post(
            f"{livewire_url}/notify",
            json={
                "event": "seed:transcribed",
                "username": seed.author.username,
                "payload": {"seed_id": str(seed.id), "body_text": seed.body_text or ""},
            },
            headers=headers,
            timeout=3,
        )
    except Exception as exc:
        logger.warning("[seeds] Failed to notify livewire of transcription: %s", exc)


@shared_task(bind=True, max_retries=3, default_retry_delay=10, queue="transcription")
def transcribe_seed_task(self, seed_id: str):
    """
    Background transcription for voice seeds.
    """
    try:
        seed = Seed.objects.select_related("author").get(id=seed_id)
    except Seed.DoesNotExist:
        logger.error("[seeds] Seed %s not found", seed_id)
        return {"status": "missing"}

    if seed.kind != "voice":
        return {"status": "skipped", "reason": "not_voice"}

    if not seed.audio_file or not seed.audio_file.file_path:
        seed.status = "failed"
        seed.transcript_error = "Missing audio file."
        seed.save(update_fields=["status", "transcript_error", "updated_at"])
        return {"status": "failed", "reason": "missing_audio"}

    try:
        seed.status = "processing"
        seed.save(update_fields=["status", "updated_at"])
        result = transcribe_audio(seed.audio_file.file_path)
        transcript = (result.text or "").strip()
        transcript_hash = hashlib.sha256(transcript.encode("utf-8")).hexdigest() if transcript else ""

        seed.transcript_text = transcript
        seed.body_text = transcript
        seed.transcript_hash = transcript_hash
        seed.body_hash = transcript_hash
        seed.edited_after_transcription = False
        seed.status = "ready"
        seed.transcript_provider = result.backend or "whisper"
        seed.transcript_model = result.model_name
        seed.transcript_backend = result.backend
        seed.transcript_created_at = timezone.now()
        seed.transcript_error = ""
        seed.save(update_fields=[
            "transcript_text",
            "body_text",
            "transcript_hash",
            "body_hash",
            "edited_after_transcription",
            "status",
            "transcript_provider",
            "transcript_model",
            "transcript_backend",
            "transcript_created_at",
            "transcript_error",
            "updated_at",
        ])
        _notify_seed_transcribed(seed)
        return {"status": "ok", "chars": len(transcript)}
    except Exception as exc:
        logger.error("[seeds] Transcription failed for %s: %s", seed_id, exc, exc_info=True)
        seed.status = "failed"
        seed.transcript_error = str(exc)
        seed.save(update_fields=["status", "transcript_error", "updated_at"])
        raise self.retry(exc=exc)


@shared_task(
    name="writing.tasks.generate_split_suggestion_task",
    bind=True,
    max_retries=2,
    default_retry_delay=30,
)
def generate_split_suggestion_task(self, suggestion_id: str):
    """
    Ask Claude to find natural split points in a WritingPiece.
    Receives a SplitSuggestion ID already created as 'pending'.
    Extracts plain text from WorkingDocument.body_json, sends to Claude,
    parses JSON response, updates suggestion to 'ready'.
    """
    from writing.models import SplitSuggestion, WorkingDocument
    from utils.writing.writing_utils import extract_text_from_prosemirror

    try:
        suggestion = SplitSuggestion.objects.select_related("piece__author").get(id=suggestion_id)
    except SplitSuggestion.DoesNotExist:
        logger.error("[split] SplitSuggestion %s not found", suggestion_id)
        return

    if suggestion.status != "pending":
        logger.info("[split] Suggestion %s is no longer pending (%s), skipping", suggestion_id, suggestion.status)
        return

    piece = suggestion.piece

    wc = WorkingDocument.objects.filter(piece=piece, user=piece.author).first()
    if not wc or not wc.body_json:
        logger.error("[split] No working document for piece %s", piece.id)
        suggestion.status = "dismissed"
        suggestion.save(update_fields=["status", "updated_at"])
        return

    plain_text = extract_text_from_prosemirror(wc.body_json)
    if not plain_text or len(plain_text.split()) < 50:
        logger.info("[split] Piece %s too short for split analysis", piece.id)
        suggestion.status = "dismissed"
        suggestion.save(update_fields=["status", "updated_at"])
        return

    paragraphs = [p.strip() for p in plain_text.split("\n") if p.strip()]
    if len(paragraphs) < 3:
        logger.info("[split] Piece %s has too few paragraphs to split", piece.id)
        suggestion.status = "dismissed"
        suggestion.save(update_fields=["status", "updated_at"])
        return

    numbered = "\n".join(f"{i}: {p}" for i, p in enumerate(paragraphs))
    prompt = (
        f"You are a writing editor. Analyze the following article ({len(paragraphs)} paragraphs, "
        f"numbered 0 to {len(paragraphs) - 1}) and identify 1-2 natural split points where it "
        f"could be divided into separate, complete pieces.\n\n"
        f"Look for: transitions in subject matter, perspective shifts, or natural chapter-like breaks. "
        f"Each resulting piece should stand on its own.\n\n"
        f"ARTICLE:\n{numbered}\n\n"
        f"Respond with ONLY a JSON array (no markdown, no explanation):\n"
        f'[{{"after_paragraph_index": <int>, "rationale": "<one sentence>"}}]\n\n'
        f"Return 1 or 2 split points, or [] if the article does not have clear split points."
    )

    try:
        import anthropic
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY not set")

        client = anthropic.Anthropic(api_key=api_key)
        message = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=512,
            messages=[{"role": "user", "content": prompt}],
        )

        raw = message.content[0].text.strip()
        parsed = json.loads(raw)

        validated = []
        for item in parsed:
            if isinstance(item, dict) and "after_paragraph_index" in item and "rationale" in item:
                idx = int(item["after_paragraph_index"])
                if 0 <= idx < len(paragraphs) - 1:
                    validated.append({
                        "after_paragraph_index": idx,
                        "rationale": str(item["rationale"])[:500],
                    })

        suggestion.suggestions = validated
        suggestion.status = "ready"
        suggestion.generated_at = timezone.now()
        suggestion.save(update_fields=["suggestions", "status", "generated_at", "updated_at"])
        logger.info("[split] Generated %d split point(s) for piece %s", len(validated), piece.id)

    except json.JSONDecodeError as exc:
        logger.error("[split] AI returned invalid JSON for piece %s: %s", piece.id, exc)
        suggestion.status = "dismissed"
        suggestion.save(update_fields=["status", "updated_at"])

    except Exception as exc:
        logger.error("[split] Task failed for piece %s: %s", piece.id, exc, exc_info=True)
        suggestion.status = "dismissed"
        suggestion.save(update_fields=["status", "updated_at"])
        raise self.retry(exc=exc)


@shared_task(name="writing.tasks.enqueue_writing_piece_synopsis_task")
def enqueue_writing_piece_synopsis_task(piece_id: str):
    """
    Create an ActionRun and enqueue switchboard.summarize_async for a published WritingPiece.
    Fires after SynopsisGenerationService runs (rule-based pass). The Switchboard result
    writes back to WritingSynopsis.teaser / description via the on_action_run_saved signal.
    """
    from django.conf import settings
    from writing.models import WritingPiece
    from writing.synopsis_service import _extract_plain_text
    from initiatives.models import ActionRun, ActionRunStatus, ActionRunExecutionMode, ActionRunInitiatorType
    from switchboard.dispatch import enqueue_switchboard_task

    _DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001"
    _DEFAULT_TENANT_NAMESPACE = "platform:crossroads"

    try:
        piece = WritingPiece.objects.get(id=piece_id)
    except WritingPiece.DoesNotExist:
        logger.warning("[synopsis_ai] WritingPiece %s not found — skipping", piece_id)
        return

    text = _extract_plain_text(piece.body_json or {}, char_limit=600)
    if not text or len(text.split()) < 30:
        logger.info("[synopsis_ai] Piece %s too short for AI synopsis — skipping", piece_id)
        return

    tenant_id = str(getattr(settings, "SWITCHBOARD_DEFAULT_TENANT_ID", _DEFAULT_TENANT_ID))
    tenant_namespace = str(getattr(settings, "SWITCHBOARD_DEFAULT_TENANT_NAMESPACE", _DEFAULT_TENANT_NAMESPACE))

    summarize_payload = {
        "text": text,
        "words": 120,
        "style": "neutral",
    }

    action_run = ActionRun.objects.create(
        tool_name="writing.summarize",
        status=ActionRunStatus.PENDING,
        execution_mode=ActionRunExecutionMode.LOCAL,
        tenant_id=tenant_id,
        tenant_namespace=tenant_namespace,
        initiator_type=ActionRunInitiatorType.SYSTEM,
        initiator_id=str(piece_id),
        request_payload={"piece_id": str(piece_id), "content_type": "writing.piece"},
    )

    if not enqueue_switchboard_task(
        "switchboard.summarize_async",
        kwargs={
            "action_run_id": str(action_run.id),
            "tenant_id": tenant_id,
            "tenant_namespace": tenant_namespace,
            "principal_user_id": None,
            "principal_service_token_id": None,
            "request_payload": summarize_payload,
            "summarize_payload": summarize_payload,
        },
        action_run=action_run,
    ):
        logger.warning("[synopsis_ai] Switchboard unavailable — action_run=%s for piece=%s marked failed", action_run.id, piece_id)
        return

    logger.info("[synopsis_ai] Enqueued summarize action_run=%s for piece=%s", action_run.id, piece_id)


_LINKEDIN_RUNTIME_MESSAGES = {
    "runtime_missing": "Connect your Claude account in Settings → AI accounts to write LinkedIn copy.",
    "runtime_not_ready": "Your Claude account needs you to sign in again (Settings → AI accounts).",
    "mode_not_allowed": "Your Claude account isn't set up for LinkedIn copy.",
}


class _RuntimeStop(RuntimeError):
    """The person's Claude account stopped the work; `code` tells the page which way to send them."""

    def __init__(self, code: str):
        super().__init__(_LINKEDIN_RUNTIME_MESSAGES[code])
        self.code = code


def _action_run_initiator(action_run):
    """The person who started the ActionRun, or None. Never a Group or the server."""
    from django.contrib.auth import get_user_model
    from django.core.exceptions import ValidationError

    try:
        return get_user_model().objects.filter(pk=action_run.initiator_id).first()
    except (ValidationError, ValueError, TypeError):
        return None


@shared_task(
    bind=True,
    name="writing.tasks.generate_linkedin_copy_with_claude_code",
    soft_time_limit=360,
    time_limit=390,
)
def generate_linkedin_copy_with_claude_code(
    self,
    *,
    action_run_id: str,
    tenant_id: str,
    tenant_namespace: str,
    principal_user_id: str | None,
    principal_service_token_id: str | None,
    request_payload: dict,
    synopsis_payload: dict,
):
    """
    Complete a governed LinkedIn ActionRun on the initiator's own Claude account (ST-3).

    Never a Group's runtime and never the server's login: without the person's ready
    runtime the ActionRun fails with a plain reason. Switchboard sends this to the
    "catalyst" queue; it moves itself to the runtime worker, the only one that may
    run the CLI as a pool user.
    """
    from tenant_runtime.runtime_queue import forward_to_runtime

    if forward_to_runtime(self, kwargs={
        "action_run_id": action_run_id,
        "tenant_id": tenant_id,
        "tenant_namespace": tenant_namespace,
        "principal_user_id": principal_user_id,
        "principal_service_token_id": principal_service_token_id,
        "request_payload": request_payload,
        "synopsis_payload": synopsis_payload,
    }):
        return {"status": "forwarded", "action_run_id": action_run_id}

    from initiatives.models import ActionRun, ActionRunStatus
    from tenant_runtime.resolve import RuntimeUnavailable, person_runtime
    from writing.linkedin_copy_service import generate_linkedin_copy

    try:
        action_run = ActionRun.objects.get(pk=action_run_id)
    except ActionRun.DoesNotExist:
        logger.error("[linkedin-copy] ActionRun %s not found", action_run_id)
        return {"status": "missing", "action_run_id": action_run_id}

    if action_run.status in {ActionRunStatus.SUCCEEDED, ActionRunStatus.FAILED}:
        logger.info(
            "[linkedin-copy] ActionRun %s already terminal (%s); skipping",
            action_run_id,
            action_run.status,
        )
        return {"status": "skipped", "action_run_id": action_run_id}

    try:
        if action_run.tool_name != "writing.synopsis_linkedin":
            raise ValueError("ActionRun tool does not match LinkedIn generation.")
        if str(action_run.tenant_id) != str(tenant_id):
            raise ValueError("ActionRun tenant does not match dispatched tenant.")
        if not action_run.cloud_approved:
            raise ValueError("LinkedIn cloud generation was not approved.")
        if principal_user_id and action_run.initiator_id != str(principal_user_id):
            raise ValueError("ActionRun initiator does not match dispatched principal.")

        initiator = _action_run_initiator(action_run)
        if initiator is None:
            raise _RuntimeStop("runtime_missing")
        try:
            runtime = person_runtime(initiator, "writing.synopsis_linkedin")
        except RuntimeUnavailable as exc:
            raise _RuntimeStop(exc.code) from exc
        run_as_user = runtime.linux_user
        home_dir = runtime.home_dir

        try:
            result = generate_linkedin_copy(
                action_run_id=action_run_id,
                title=str(synopsis_payload.get("title") or ""),
                excerpt=str(synopsis_payload.get("excerpt") or ""),
                body_preview=str(synopsis_payload.get("body_preview") or ""),
                run_as_user=run_as_user,
                home_dir=home_dir,
            )
        except Exception as exc:
            # A sign-in that expired since the last check fails here as an empty or odd
            # reply. Ask the CLI (no model call); if signed out, Settings says so at once.
            from tenant_runtime.tasks import verify_claude_runtime

            if verify_claude_runtime(runtime) == "needs_sign_in":
                raise _RuntimeStop("runtime_not_ready") from exc
            raise
        result.update(
            {
                "status": "ok",
                "tool": "switchboard.synopsis_linkedin",
                "tenant_id": str(tenant_id),
                "tenant_namespace": tenant_namespace,
                "principal_user_id": principal_user_id,
                "request_payload": request_payload,
            }
        )

        action_run.status = ActionRunStatus.SUCCEEDED
        action_run.result_payload = result
        action_run.error_payload = None
        action_run.completed_at = timezone.now()
        action_run.save(
            update_fields=[
                "status",
                "result_payload",
                "error_payload",
                "completed_at",
                "updated_at",
            ]
        )
        logger.info("[linkedin-copy] ActionRun %s completed through Claude Code", action_run_id)
        return {"status": "ok", "action_run_id": action_run_id}
    except Exception as exc:
        logger.exception("[linkedin-copy] ActionRun %s failed", action_run_id)
        action_run.status = ActionRunStatus.FAILED
        action_run.result_payload = None
        action_run.error_payload = {
            "error": exc.__class__.__name__,
            "message": str(exc),
            "backend": "anthropic-claude-code",
        }
        if isinstance(exc, _RuntimeStop):
            action_run.error_payload["code"] = exc.code
        action_run.completed_at = timezone.now()
        action_run.save(
            update_fields=[
                "status",
                "result_payload",
                "error_payload",
                "completed_at",
                "updated_at",
            ]
        )
        raise
