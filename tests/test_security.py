"""Synthetic adversarial regressions from the numbered security reviews."""

from contextlib import redirect_stdout
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from codex_autoharness.store import Store, safe_path
from codex_autoharness.validation import HarnessError, read_episode


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("security_test_runner", ROOT / "tools" / "run_tests.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="codex-security-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store.initialize(self.root / "lab")
        self.episode = json.loads((ROOT / "examples" / "synthetic-episode.json").read_text(encoding="utf-8"))

    def activate(self, episode=None, update=False):
        proposal = self.store.propose(episode or self.episode, update)["proposal"]
        review = self.store.review(proposal)
        return self.store.approve(proposal, review["review_token"], "synthetic-reviewer")

    def test_old_archive_token_does_not_revive_after_restore(self):
        active = self.activate()
        name = active["name"]
        archive = self.store.review_change(name, "archive")
        self.store.change(name, "archive", archive["review_token"], "synthetic-reviewer")
        restore = self.store.review_change(name, "rollback", active["revision"])
        self.store.change(name, "rollback", restore["review_token"], "synthetic-reviewer", active["revision"])
        with self.assertRaises(HarnessError):
            self.store.change(name, "archive", archive["review_token"], "synthetic-reviewer")
        self.assertEqual(len(self.store.recall("synthetic-build")), 1)

    def test_pending_update_does_not_revive_after_revision_round_trip(self):
        first = self.activate()
        pending_episode = copy.deepcopy(self.episode)
        pending_episode["steps"].append("Synthetic pending change.")
        proposal = self.store.propose(pending_episode, update=True)["proposal"]
        review = self.store.review(proposal)
        other = copy.deepcopy(self.episode)
        other["steps"].append("Synthetic independently approved change.")
        self.activate(other, update=True)
        rollback = self.store.review_change(first["name"], "rollback", first["revision"])
        self.store.change(first["name"], "rollback", rollback["review_token"], "synthetic-reviewer", first["revision"])
        self.assertTrue(self.store.review(proposal)["stale"])
        with self.assertRaises(HarnessError):
            self.store.approve(proposal, review["review_token"], "synthetic-reviewer")

    def test_trailing_dot_or_space_cannot_alias_a_protected_directory(self):
        for name in (".codex.", ".codex ", ".agents.", "ordinary."):
            with self.subTest(name=name), self.assertRaises(HarnessError):
                safe_path(self.root / name / "lab")

    def test_input_directory_alias_is_rejected_before_open(self):
        with self.assertRaises(HarnessError):
            read_episode(self.root / ".codex." / "summary.json")

    def test_special_input_file_is_rejected_before_open(self):
        source = self.root / "special-input"
        original = Path.lstat
        def fake_lstat(path, *args, **kwargs):
            if path == source:
                return SimpleNamespace(st_mode=stat.S_IFIFO, st_file_attributes=0, st_nlink=1)
            return original(path, *args, **kwargs)
        with patch.object(Path, "lstat", fake_lstat), patch.object(Path, "open", side_effect=AssertionError("Special file was opened")):
            with self.assertRaises(HarnessError):
                read_episode(source)

    def test_direct_api_cannot_bypass_the_episode_size_budget(self):
        episode = copy.deepcopy(self.episode)
        episode["steps"] = ["x" * 4000 for _ in range(20)]
        with self.assertRaises(HarnessError):
            self.store.propose(episode)
        self.assertEqual(self.store.pending(), [])

    def exercise_runner(self, root):
        suite = unittest.TestSuite([unittest.FunctionTestCase(lambda: None)])
        with patch.object(runner, "ROOT", root), patch.object(runner.unittest.TestLoader, "discover", return_value=suite), patch.object(runner.sys, "version_info", (3, 14, 10)):
            with redirect_stdout(io.StringIO()):
                return runner.main(["--suite", "all"])

    def test_test_runner_does_not_follow_a_hardlinked_log(self):
        output = self.root / ".test-output" / ("windows-link-validation" if os.name == "nt" else "link-validation")
        output.mkdir(parents=True)
        victim = self.root / "unrelated.txt"
        victim.write_bytes(b"synthetic unrelated content")
        os.link(victim, output / "unittest.txt")
        with self.assertRaises(RuntimeError):
            self.exercise_runner(self.root)
        self.assertEqual(victim.read_bytes(), b"synthetic unrelated content")

    def test_read_only_store_connection_cannot_write(self):
        import sqlite3
        with self.store.connection() as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM events")
        self.assertTrue(self.store.audit()["ok"])

    def test_unsupported_runtime_is_rejected_before_store_creation(self):
        from codex_autoharness.__main__ import main
        target = self.root / "never-created"
        output = io.StringIO()
        with patch("sys.version_info", (3, 10, 11)), redirect_stdout(output):
            self.assertEqual(main(["--store", str(target), "init"]), 2)
        self.assertFalse(target.exists())
        self.assertFalse(json.loads(output.getvalue())["ok"])

    def test_test_runner_does_not_follow_a_hardlinked_report(self):
        output = self.root / ".test-output" / ("windows-link-validation" if os.name == "nt" else "link-validation")
        output.mkdir(parents=True)
        victim = self.root / "unrelated.txt"
        victim.write_bytes(b"synthetic unrelated content")
        os.link(victim, output / "result.json")
        with self.assertRaises(RuntimeError):
            self.exercise_runner(self.root)
        self.assertEqual(victim.read_bytes(), b"synthetic unrelated content")

    def test_existing_empty_directory_is_not_adopted_with_unknown_permissions(self):
        existing = self.root / "existing-empty"
        existing.mkdir()
        with self.assertRaises(HarnessError):
            Store.initialize(existing)
        self.assertEqual(list(existing.iterdir()), [])

    def test_private_store_requests_owner_only_creation(self):
        target = self.root / "private-new"
        original_mkdir = Path.mkdir
        modes = []
        def tracked_mkdir(path, mode=0o777, parents=False, exist_ok=False):
            if path == target:
                modes.append(mode)
            return original_mkdir(path, mode=mode, parents=parents, exist_ok=exist_ok)
        with patch.object(Path, "mkdir", tracked_mkdir):
            Store.initialize(target)
        self.assertEqual(modes, [0o700])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)


if __name__ == "__main__":
    unittest.main()
