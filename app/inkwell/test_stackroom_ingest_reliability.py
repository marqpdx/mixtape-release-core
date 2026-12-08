# Stackroom ingest reports success only when the pipeline has earned it
# (zz/_handoffs/handoff-2026-12-07-blue-stackroom-ingest-reliability.md, items 1 to 4).
from unittest import mock
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase

from inkwell import stackroom_integration_service as svc
from inkwell.models import StackroomSyncState
from stackroom_client import StackroomClientError

User = get_user_model()
LIB = uuid4()


class _FakeAdapter:
    adapter_name = "fake"
    artifact_type = None

    def should_reingest(self, sync_state, obj, *, force=False):
        return force or sync_state.status != "synced" or sync_state.last_synced_hash != "h1"

    def build_text(self, obj): return "some words"
    def get_library_id(self, obj): return LIB
    def get_source_path(self, obj): return "p"
    def get_filename(self, obj): return "f.txt"
    def current_hash(self, obj): return "h1"


class _Base(TestCase):
    def setUp(self):
        self.obj = User.objects.create_user(username="ingester", password="x")
        patcher = mock.patch.object(svc, "get_adapter", return_value=_FakeAdapter())
        patcher.start()
        self.addCleanup(patcher.stop)
        confirm = mock.patch("inkwell.tasks.stackroom_integration.confirm_ingest_task.apply_async")
        self.confirm_enqueued = confirm.start()
        self.addCleanup(confirm.stop)

    def _ingest(self, result):
        with mock.patch.object(svc, "ingest_text", return_value=result):
            return svc.ingest_object(self.obj, reason="test")


class AcceptedIsNotSyncedTests(_Base):
    def test_accepted_ingest_stays_pending_and_schedules_a_check(self):
        run_id, sf = str(uuid4()), str(uuid4())
        state = self._ingest({"hash_sha256": "h1", "run_id": run_id, "source_file_id": sf, "status": "pending"})
        state.refresh_from_db()
        self.assertEqual(state.status, "pending")
        self.assertEqual(state.last_synced_hash, "")
        self.assertEqual(state.metadata["run_id"], run_id)
        self.assertEqual(str(state.stackroom_source_file_id), sf)
        kwargs = self.confirm_enqueued.call_args.kwargs["kwargs"]
        self.assertEqual((kwargs["sync_state_id"], kwargs["run_id"]), (str(state.pk), run_id))

    def test_already_current_is_synced_at_once(self):
        state = self._ingest({"hash_sha256": "h1", "already_current": True})
        self.assertEqual(state.status, "synced")
        self.assertEqual(state.last_synced_hash, "h1")
        self.confirm_enqueued.assert_not_called()

    def test_run_success_settles_to_synced(self):
        run_id = str(uuid4())
        state = self._ingest({"hash_sha256": "h1", "run_id": run_id})
        with mock.patch.object(svc, "get_ingest_run", return_value={"status": "success"}):
            self.assertEqual(svc.confirm_ingest(state.pk, run_id), "synced")
        state.refresh_from_db()
        self.assertEqual((state.status, state.last_synced_hash), ("synced", "h1"))
        self.assertNotIn("pending_hash", state.metadata)

    def test_run_failure_settles_to_failed_with_the_reason(self):
        run_id = str(uuid4())
        state = self._ingest({"hash_sha256": "h1", "run_id": run_id})
        run = {"status": "failed", "errors": [{"code": "PIPELINE_ERROR", "detail": "embed down"}]}
        with mock.patch.object(svc, "get_ingest_run", return_value=run):
            self.assertEqual(svc.confirm_ingest(state.pk, run_id), "failed")
        state.refresh_from_db()
        self.assertEqual(state.status, "failed")
        self.assertIn("PIPELINE_ERROR: embed down", state.last_error)
        self.assertEqual(state.last_synced_hash, "")

    def test_running_run_keeps_waiting(self):
        run_id = str(uuid4())
        state = self._ingest({"hash_sha256": "h1", "run_id": run_id})
        with mock.patch.object(svc, "get_ingest_run", return_value={"status": "running"}):
            self.assertEqual(svc.confirm_ingest(state.pk, run_id), "waiting")
        state.refresh_from_db()
        self.assertEqual(state.status, "pending")

    def test_stackroom_unreachable_keeps_waiting_and_unknown_run_fails(self):
        run_id = str(uuid4())
        state = self._ingest({"hash_sha256": "h1", "run_id": run_id})
        with mock.patch.object(svc, "get_ingest_run", side_effect=StackroomClientError("down", status_code=502)):
            self.assertEqual(svc.confirm_ingest(state.pk, run_id), "waiting")
        with mock.patch.object(svc, "get_ingest_run", side_effect=StackroomClientError("gone", status_code=404)):
            self.assertEqual(svc.confirm_ingest(state.pk, run_id), "failed")

    def test_a_check_for_a_superseded_run_changes_nothing(self):
        old_run, new_run = str(uuid4()), str(uuid4())
        state = self._ingest({"hash_sha256": "h1", "run_id": old_run})
        state = self._ingest({"hash_sha256": "h1", "run_id": new_run})
        with mock.patch.object(svc, "get_ingest_run", return_value={"status": "success"}) as get_run:
            self.assertEqual(svc.confirm_ingest(state.pk, old_run), "stale")
        get_run.assert_not_called()
        state.refresh_from_db()
        self.assertEqual(state.status, "pending")

    def test_task_requeues_while_waiting_and_stops_at_the_cap(self):
        from inkwell.tasks import stackroom_integration as tasks
        with mock.patch.object(svc, "confirm_ingest", return_value="waiting"), \
             mock.patch.object(tasks.confirm_ingest_task, "apply_async") as again:
            tasks.confirm_ingest_task(sync_state_id="s", run_id="r", attempt=0)
            self.assertEqual(again.call_args.kwargs["kwargs"]["attempt"], 1)
            again.reset_mock()
            tasks.confirm_ingest_task(sync_state_id="s", run_id="r", attempt=svc.CONFIRM_MAX_CHECKS - 1)
            again.assert_not_called()
