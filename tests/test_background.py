"""Synthetic consent, notification, revocation, filesystem and scope regressions."""

from contextlib import contextmanager, redirect_stderr
import ctypes
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

from codex_autoharness import background as bg
from codex_autoharness import user_presence as presence
from codex_autoharness.__main__ import parser
from codex_autoharness.store import Store
from codex_autoharness.validation import HarnessError

ROOT = Path(__file__).resolve().parents[1]


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="background-synthetic-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Store.initialize(self.root / "lab")
        self.inbox = self.root / "inbox"
        self.inbox.mkdir(mode=0o700)
        self.episode = json.loads((ROOT / "examples" / "synthetic-episode.json").read_text(encoding="utf-8"))
        self.scope = bg.Scope(str(self.store.root), str(self.inbox), self.episode["project"]).checked()
        self.session = bg.Session(self.scope, 123)
        self.addCleanup(self.session.stop)

    def write(self, episode=None, name="episode.json"):
        path = self.inbox / name
        path.write_text(json.dumps(episode or self.episode), encoding="utf-8")
        return path

    def arm(self):
        # Internal simulation only; production has no mock/enable/approval switch.
        self.session._active = True
        self.session._heartbeat = time.monotonic()
        self.session._deadline = time.monotonic() + 30

    def test_construction_and_restart_are_off_without_writes(self):
        self.write()
        self.assertFalse(self.session.status()["active"])
        with self.assertRaises(HarnessError):
            self.session._collect_one()
        self.assertEqual(self.store.pending(), [])
        self.assertFalse(bg.Session(self.scope, 123).status()["active"])

    def test_no_cli_enable_or_persisted_approval_option(self):
        for flag in ("--enable", "--approved", "--resume", "--headless"):
            with self.subTest(flag=flag), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parser().parse_args(["background-control", "--inbox", "fixture", "--project", "fixture", flag])

    def test_boolean_string_and_forged_grants_are_refused(self):
        for value in (True, "approved", None, object()):
            with self.subTest(value=type(value).__name__), self.assertRaises(HarnessError):
                self.session.start(value)
        with self.assertRaises(HarnessError):
            presence._UserGrant(object(), self.scope.fingerprint())

    def test_grant_is_one_use_and_bound_to_exact_scope(self):
        grant = presence._UserGrant(presence._ISSUER, self.scope.fingerprint())
        with self.assertRaises(HarnessError):
            grant.consume("different-scope")
        with self.assertRaises(HarnessError):
            grant.consume(self.scope.fingerprint())
        grant = presence._UserGrant(presence._ISSUER, self.scope.fingerprint())
        grant.consume(self.scope.fingerprint())
        with self.assertRaises(HarnessError):
            grant.consume(self.scope.fingerprint())

    def test_expired_grant_is_refused(self):
        grant = presence._UserGrant(presence._ISSUER, self.scope.fingerprint())
        grant._until = time.monotonic() - 1
        with self.assertRaises(HarnessError):
            self.session.start(grant)

    def test_hidden_window_prevents_start_and_consumes_grant(self):
        grant = presence._UserGrant(presence._ISSUER, self.scope.fingerprint())
        with patch.object(bg, "window_visible", return_value=False), self.assertRaises(HarnessError):
            self.session.start(grant)
        self.assertFalse(self.session.status()["active"])
        with self.assertRaises(HarnessError):
            grant.consume(self.scope.fingerprint())

    def test_valid_verification_starts_one_worker_and_cannot_restart(self):
        grant = presence._UserGrant(presence._ISSUER, self.scope.fingerprint())
        entered = threading.Event()
        def idle():
            entered.set()
            self.session._stop.wait(3)
        with patch.object(bg, "window_visible", return_value=True), patch.object(self.session, "_work", idle):
            self.session.start(grant)
            self.assertTrue(entered.wait(1))
            self.assertTrue(self.session.status()["active"])
            self.session.stop()
            self.session._thread.join(2)
            with self.assertRaises(HarnessError):
                self.session.start(presence._UserGrant(presence._ISSUER, self.scope.fingerprint()))

    def test_success_creates_pending_only_and_preserves_source(self):
        source = self.write()
        before = source.read_bytes()
        self.arm()
        with patch.object(bg, "window_visible", return_value=True):
            self.session._collect_one()
            self.session._collect_one()
        self.assertEqual(len(self.store.pending()), 1)
        self.assertEqual(self.store.list_skills(), [])
        self.assertEqual(self.store.recall(self.scope.project), [])
        self.assertFalse((self.store.root / "artifacts").exists())
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(self.session.attempts, 1)
        self.assertTrue(self.store.audit()["ok"])

    def test_cross_project_and_portable_inputs_are_not_retained(self):
        for index, (scope, project) in enumerate((("project", "other-project"), ("portable", self.scope.project))):
            self.write({**self.episode, "scope": scope, "project": project}, f"episode-{index}.json")
        self.arm()
        with patch.object(bg, "window_visible", return_value=True):
            self.session._collect_one()
            self.session._collect_one()
        self.assertEqual(self.store.pending(), [])

    def test_revocation_before_commit_rolls_back_proposal_and_audit(self):
        self.write()
        self.arm()
        original_audit = self.store.audit()
        original_guard = self.session._commit_guard
        @contextmanager
        def revoke():
            self.session.stop()
            with original_guard():
                yield
        with patch.object(bg, "window_visible", return_value=True), patch.object(self.session, "_commit_guard", revoke):
            with self.assertRaises(HarnessError):
                self.session._collect_one()
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(self.store.audit(), original_audit)

    def test_notification_loss_before_commit_rolls_back(self):
        self.write()
        self.arm()
        original_guard = self.session._commit_guard
        @contextmanager
        def hide():
            with patch.object(bg, "window_visible", return_value=False), original_guard():
                yield
        with patch.object(bg, "window_visible", return_value=True), patch.object(self.session, "_commit_guard", hide):
            self.session._collect_one()
        self.assertEqual(self.store.pending(), [])

    def test_revocation_during_file_lock_acquisition_prevents_content_read(self):
        self.write()
        self.arm()
        @contextmanager
        def delayed_pin(*args, **kwargs):
            self.session.stop()
            yield
        with patch.object(bg, "window_visible", return_value=True), patch.object(bg, "pin_path", delayed_pin):
            with patch.object(bg, "read_episode") as read, self.assertRaises(HarnessError):
                self.session._collect_one()
            read.assert_not_called()
        self.assertEqual(self.store.pending(), [])

    def test_timeout_stale_heartbeat_and_stop_prevent_reads(self):
        self.write()
        for condition in ("expired", "stale", "stopped", "hidden"):
            self.session = bg.Session(self.scope, 123)
            self.arm()
            if condition == "expired":
                self.session._deadline = 0
            if condition == "stale":
                self.session._heartbeat = 0
            if condition == "stopped":
                self.session.stop()
            with patch.object(bg, "window_visible", return_value=condition != "hidden"), self.assertRaises(HarnessError):
                self.session._collect_one()
        self.assertEqual(self.store.pending(), [])

    def test_budget_exhaustion_stops_even_for_invalid_inputs(self):
        self.session = bg.Session(bg.Scope(str(self.store.root), str(self.inbox), self.scope.project, budget=1), 123)
        self.write({"untrusted": "invalid"})
        self.arm()
        with patch.object(bg, "window_visible", return_value=True), self.assertRaises(HarnessError):
            self.session._collect_one()
        self.assertEqual(self.session.attempts, 1)
        self.assertEqual(self.store.pending(), [])

    def test_limits_and_nested_directories_are_refused(self):
        for minutes, budget in ((0, 1), (61, 1), (1, 0), (1, 101), (True, 1), (1, True)):
            with self.subTest(minutes=minutes, budget=budget), self.assertRaises(HarnessError):
                bg.Scope(str(self.store.root), str(self.inbox), self.scope.project, minutes, budget).checked()
        for inbox in (self.store.root, self.root, self.store.root / "nested"):
            inbox.mkdir(exist_ok=True)
            with self.assertRaises(HarnessError):
                bg.Scope(str(self.store.root), str(inbox), self.scope.project).checked()

    def test_store_identity_is_bound_to_user_approved_scope(self):
        self.write()
        marker = self.store.root / ".codex-autoharness-lab.json"
        record = json.loads(marker.read_text(encoding="utf-8"))
        record["owner"] = "a" * 32
        marker.write_text(json.dumps(record), encoding="utf-8")
        self.arm()
        with patch.object(bg, "window_visible", return_value=True):
            self.session._collect_one()
        self.assertEqual(self.store.pending(), [])

    def test_oversized_and_duplicate_key_files_cannot_create_proposals(self):
        (self.inbox / "large.json").write_bytes(b"x" * (65536 + 1))
        (self.inbox / "duplicate.json").write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
        self.arm()
        with patch.object(bg, "window_visible", return_value=True):
            self.session._collect_one()
            self.session._collect_one()
        self.assertEqual(self.store.pending(), [])

    def test_subdirectories_are_never_scanned(self):
        child = self.inbox / "nested"
        child.mkdir()
        (child / "episode.json").write_text(json.dumps(self.episode), encoding="utf-8")
        self.arm()
        with patch.object(bg, "window_visible", return_value=True):
            self.session._collect_one()
        self.assertEqual(self.session.attempts, 0)

    def test_display_control_in_scope_path_is_refused(self):
        for name in ("inbox\u202e", "inbox\u2028", "inbox\n"):
            with self.assertRaises(HarnessError):
                bg.Scope(str(self.store.root), str(self.root / name), self.scope.project).checked()

    def test_large_idle_inbox_is_bounded(self):
        for index in range(1001):
            (self.inbox / f"file-{index}.txt").touch()
        self.arm()
        with patch.object(bg, "window_visible", return_value=True), self.assertRaises(HarnessError):
            self.session._collect_one()
        self.assertEqual(self.session.attempts, 0)

    def test_worker_stops_after_notification_failure(self):
        self.arm()
        with patch.object(bg, "window_visible", return_value=False):
            self.session._work()
        self.assertFalse(self.session.status()["active"])
        self.assertTrue(self.session._stop.is_set())

    def test_inbox_cannot_automatically_update_an_active_lesson(self):
        proposal = self.store.propose(self.episode)["proposal"]
        review = self.store.review(proposal)
        self.store.approve(proposal, review["review_token"], "synthetic-reviewer")
        altered = {**self.episode, "steps": [*self.episode["steps"], "Synthetic changed advice."]}
        self.write(altered)
        self.arm()
        with patch.object(bg, "window_visible", return_value=True):
            self.session._collect_one()
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(len(self.store.history(self.episode["name"])), 1)

    def fake_control(self):
        from codex_autoharness.background_ui import Control
        control = Control.__new__(Control)
        control.root = Mock()
        control.scope = self.scope
        control.hwnd = 123
        control.closing = False
        control.session = None
        control.verification = None
        control.banner = Mock()
        control.enable = Mock()
        control.agreement = Mock()
        control.agreement.get.return_value = False
        control.phrase = Mock()
        control.phrase.get.return_value = ""
        return control

    def test_gui_agreement_alone_cannot_start_collection(self):
        from codex_autoharness import background_ui as ui
        control = self.fake_control()
        with patch.object(ui, "UserVerification") as verify:
            control.request()
            verify.assert_not_called()
            control.agreement.get.return_value = True
            control.request()
            verify.assert_not_called()
        self.assertIsNone(control.session)

    def test_gui_typed_confirmation_still_needs_native_user_verification(self):
        from codex_autoharness import background_ui as ui
        control = self.fake_control()
        control.agreement.get.return_value = True
        control.phrase.get.return_value = "ENABLE BACKGROUND LEARNING"
        with patch.object(ui, "UserVerification") as verify:
            control.request()
            verify.assert_called_once()
        self.assertIsNotNone(control.verification)
        self.assertFalse(control.session.status()["active"])
        self.assertIsNone(control.session._thread)

    def test_gui_active_notice_precedes_worker_start(self):
        from codex_autoharness import background_ui as ui
        control = self.fake_control()
        control.session = Mock()
        control.session._lock = threading.RLock()
        control.session._active = False
        control.session.status.return_value = {"active": False, "running": False}
        control.verification = Mock()
        control.verification.poll.return_value = presence._UserGrant(presence._ISSUER, self.scope.fingerprint())
        events = []
        control.banner.configure.side_effect = lambda **kwargs: events.append(kwargs.get("text", ""))
        control.root.update_idletasks.side_effect = lambda: events.append("notice-rendered")
        control.session.start.side_effect = lambda grant: events.append("worker-started")
        with patch.object(ui, "window_visible", return_value=True):
            control.tick()
        self.assertTrue(events[0].startswith("ACTIVE"))
        self.assertLess(events.index("notice-rendered"), events.index("worker-started"))

    def test_gui_cancel_and_window_failure_refuse_start(self):
        from codex_autoharness import background_ui as ui
        for result, visible in ((False, True), (True, False)):
            control = self.fake_control()
            control.session = Mock()
            control.session.status.return_value = {"active": False, "running": False}
            control.session._active = False
            control.session._lock = threading.RLock()
            control.verification = Mock()
            control.verification.poll.return_value = result
            with patch.object(ui, "window_visible", return_value=visible):
                control.tick()
            control.session.start.assert_not_called()
            control.session.stop.assert_called()

    def test_gui_close_keeps_stopping_notice_until_worker_exits(self):
        control = self.fake_control()
        control.session = Mock()
        control.session._lock = threading.RLock()
        control.session._active = False
        control.session.status.return_value = {"active": False, "running": True}
        control.close()
        control.tick()
        control.root.destroy.assert_not_called()
        control.session.status.return_value = {"active": False, "running": False}
        control.tick()
        control.root.destroy.assert_called_once()

    if os.name == "nt":
        def test_real_control_opens_off_and_hidden_window_is_refused(self):
            import tkinter as tk
            from codex_autoharness.background_ui import Control
            root = tk.Tk()
            self.addCleanup(root.destroy)
            with patch("codex_autoharness.background_ui.UserVerification") as verify:
                control = Control(root, self.scope)
                root.geometry("760x480+20+40")
                root.update()
                self.assertIsNone(control.session)
                self.assertFalse(control.agreement.get())
                self.assertIn("OFF", control.banner.cget("text"))
                verify.assert_not_called()
                self.assertTrue(presence.window_visible(control.hwnd))
                root.withdraw()
                root.update()
                self.assertFalse(presence.window_visible(control.hwnd))

        def test_real_directory_pin_blocks_rename(self):
            with bg.pin_path(self.inbox):
                with self.assertRaises(OSError):
                    self.inbox.rename(self.root / "moved")
            self.inbox.rename(self.root / "moved")

        def test_real_input_pin_blocks_writes_and_replacement(self):
            source = self.write()
            with bg.pin_path(source, directory=False):
                with self.assertRaises(OSError):
                    source.write_text("modified", encoding="utf-8")
                with self.assertRaises(OSError):
                    source.unlink()
                self.assertEqual(json.loads(source.read_text(encoding="utf-8")), self.episode)

        def test_real_symlink_and_junction_inputs_are_refused(self):
            import _winapi
            source = self.root / "outside.json"
            source.write_text(json.dumps(self.episode), encoding="utf-8")
            (self.inbox / "linked.json").symlink_to(source)
            junction = self.inbox / "directory.json"
            _winapi.CreateJunction(str(self.root / "lab"), str(junction))
            self.addCleanup(os.rmdir, junction)
            self.arm()
            with patch.object(bg, "window_visible", return_value=True):
                self.session._collect_one()
                self.session._collect_one()
            self.assertEqual(self.store.pending(), [])
            self.assertEqual(self.session.attempts, 2)

        def test_real_hardlinked_input_is_refused(self):
            source = self.write()
            os.link(source, self.root / "hardlink.json")
            self.arm()
            with patch.object(bg, "window_visible", return_value=True):
                self.session._collect_one()
            self.assertEqual(self.store.pending(), [])


class UserPresenceTests(unittest.TestCase):
    def test_native_async_status_and_result_mapping(self):
        for status, result, expected in ((0, 0, None), (1, 0, True), (1, 1, False),
                                         (1, 2, False), (1, 3, False), (1, 4, False),
                                         (1, 5, False), (1, 6, False), (2, 0, False), (3, 0, False)):
            request = presence._NativeRequest.__new__(presence._NativeRequest)
            request._info = ctypes.c_void_p(1)
            request._operation = ctypes.c_void_p(2)
            def method(pointer, index, *args):
                def invoke(this, output):
                    ctypes.cast(output, ctypes.POINTER(ctypes.c_int32))[0] = status if index == 7 else result
                    return 0
                return invoke
            with self.subTest(status=status, result=result), patch.object(presence, "_method", method):
                self.assertIs(request.poll(), expected)

    def test_native_results_only_verified_can_issue_grant(self):
        for value in (True, False, None):
            with self.subTest(value=value), patch.object(presence, "_NativeRequest") as native:
                native.return_value.poll.return_value = value
                request = presence.UserVerification(123, "fixture-scope", "Synthetic request")
                result = request.poll()
                if value is True:
                    self.assertIs(type(result), presence._UserGrant)
                    result.consume("fixture-scope")
                else:
                    self.assertIs(result, value)
                request.close()
                self.assertFalse(request.poll())

    def test_native_errors_and_timeout_fail_closed(self):
        with patch.object(presence, "_NativeRequest") as native:
            native.return_value.poll.side_effect = OSError("synthetic")
            self.assertFalse(presence.UserVerification(123, "scope", "Request").poll())
            native.return_value.poll.side_effect = None
            request = presence.UserVerification(123, "scope", "Request")
            request._started = time.monotonic() - 100
            self.assertFalse(request.poll())

    def test_request_cancellation_cannot_issue_late_grant(self):
        with patch.object(presence, "_NativeRequest") as native:
            native.return_value.poll.return_value = True
            request = presence.UserVerification(123, "scope", "Request")
            request.close()
            self.assertFalse(request.poll())
            native.return_value.poll.assert_not_called()

    def test_invalid_window_never_passes_native_visibility(self):
        for hwnd in (0, -1, True, "123", None):
            self.assertFalse(presence.window_visible(hwnd))

    def test_guid_abi_layout_is_sixteen_bytes(self):
        self.assertEqual(ctypes.sizeof(presence.GUID), 16)
        import uuid
        self.assertEqual(bytes(presence.GUID.parse(presence.INTEROP_IID)), uuid.UUID(presence.INTEROP_IID).bytes_le)

    def test_hresult_failure_is_never_approval(self):
        with self.assertRaises(HarnessError):
            presence._checked(-1)


if __name__ == "__main__":
    unittest.main()
