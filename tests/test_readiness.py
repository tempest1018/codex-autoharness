"""Regression checks for store isolation before a local Codex integration."""

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

from codex_autoharness.store import MARKER, Store, safe_path
from codex_autoharness.validation import HarnessError, read_episode


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "synthetic-episode.json"


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="codex-readiness-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store.initialize(self.root / "lab")
        self.episode = read_episode(EXAMPLE)

    def activate(self, episode=None, update=False):
        proposal = self.store.propose(episode or self.episode, update)["proposal"]
        token = self.store.review(proposal)["review_token"]
        return self.store.approve(proposal, token, "synthetic-reviewer")

    def test_missing_database_is_not_silently_recreated(self):
        self.store.db_path.unlink()
        with self.assertRaises(HarnessError):
            self.store.list_skills()
        self.assertFalse(self.store.db_path.exists())

    def test_empty_audit_log_is_not_accepted_as_healthy(self):
        with self.store.connection(write=True) as db:
            db.execute("DELETE FROM events")
        with self.assertRaises(HarnessError):
            self.store.audit()

    def test_boolean_marker_version_is_rejected(self):
        marker = self.store.root / MARKER
        value = json.loads(marker.read_text(encoding="utf-8"))
        value["version"] = True
        marker.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(HarnessError):
            Store(self.store.root)

    def test_non_ascii_review_token_fails_cleanly(self):
        proposal = self.store.propose(self.episode)["proposal"]
        with self.assertRaises(HarnessError):
            self.store.approve(proposal, "\u00e9" * 64, "synthetic-reviewer")
        self.assertEqual(self.store.list_skills(), [])

    def test_hardlinked_database_cannot_modify_its_other_name(self):
        alias = self.root / "outside-database"
        os.link(self.store.db_path, alias)
        before = alias.read_bytes()
        with self.assertRaises(HarnessError):
            self.store.propose(self.episode)
        self.assertEqual(alias.read_bytes(), before)

    def test_hardlinked_artifact_is_not_recalled(self):
        active = self.activate()
        artifact = Path(active["artifact"])
        alias = self.root / "outside-skill.md"
        os.link(artifact, alias)
        before = alias.read_bytes()
        with self.assertRaises(HarnessError):
            self.store.recall("synthetic-build")
        self.assertEqual(alias.read_bytes(), before)

    def test_hardlinked_episode_is_not_read(self):
        source = self.root / "source.json"
        source.write_text(json.dumps(self.episode), encoding="utf-8")
        alias = self.root / "alias.json"
        os.link(source, alias)
        with self.assertRaises(HarnessError):
            read_episode(alias)

    def test_alternate_stream_style_store_path_is_rejected(self):
        with self.assertRaises(HarnessError):
            safe_path(self.root / "lab:stream")

    def test_read_methods_leave_database_unchanged(self):
        active = self.activate()
        before = self.store.db_path.read_bytes()
        self.store.list_skills()
        self.store.pending()
        self.store.recall("synthetic-build", "wheel")
        self.store.metrics()
        self.store.history(active["name"])
        self.store.audit()
        self.assertEqual(self.store.db_path.read_bytes(), before)

    def test_multiple_revisions_archive_restore_and_outcomes_remain_consistent(self):
        first = self.activate()
        name = first["name"]
        for index in range(15):
            episode = copy.deepcopy(self.episode)
            episode["limitations"].append(f"Synthetic revision-specific exception {index}.")
            active = self.activate(episode, update=True)
            self.store.record_use(name, "synthetic-build", "unknown", "Synthetic lifecycle exercise", active["revision"])
            archive = self.store.review_change(name, "archive")
            self.store.change(name, "archive", archive["review_token"], "synthetic-reviewer")
            self.assertEqual(self.store.recall("synthetic-build"), [])
            restore = self.store.review_change(name, "rollback", active["revision"])
            self.store.change(name, "rollback", restore["review_token"], "synthetic-reviewer", active["revision"])
            self.assertEqual(self.store.recall("synthetic-build")[0]["revision"], active["revision"])
        self.assertEqual(len(self.store.history(name)), 16)
        self.assertEqual(sum(row["reports"] for row in self.store.metrics()), 15)
        self.assertTrue(self.store.audit()["ok"])


if __name__ == "__main__":
    unittest.main()
