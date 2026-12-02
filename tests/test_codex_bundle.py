"""Run a copied controller as a standalone process with synthetic state only."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("bundle_builder", ROOT / "tools" / "build_codex_skill.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


class CodexBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="codex-bundle-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.candidate = self.root / "folder with spaces" / "codex-autoharness"
        self.build = builder.build(self.candidate)
        self.launcher = self.candidate / "scripts" / "harness.py"
        self.store = self.root / "private lab"

    def run_cli(self, *args, with_store=True):
        arguments = ["--store", str(self.store)] if with_store else []
        process = subprocess.run([sys.executable, "-I", "-B", str(self.launcher), *arguments, *args],
                                 cwd=self.root, capture_output=True, text=True, timeout=20)
        try:
            data = json.loads(process.stdout)
        except ValueError as exc:
            self.fail(f"Standalone command did not return JSON; exit status {process.returncode}")
        return process.returncode, data

    def test_builder_does_not_install_or_overwrite(self):
        self.assertFalse(self.build["installed"])
        self.assertFalse(self.build["uploaded"])
        self.assertEqual(self.build["files"], 12)
        with self.assertRaises(builder.HarnessError):
            builder.build(self.candidate)
        with self.assertRaises(builder.HarnessError):
            builder.build(self.root / ".agents" / "skills" / "codex-autoharness")

    def test_bundle_is_reproducible_and_contains_only_runtime_inputs(self):
        second = builder.build(self.root / "second candidate")
        self.assertEqual(self.build["bundle_id"], second["bundle_id"])
        inventory = {path.relative_to(self.candidate).as_posix()
                     for path in self.candidate.rglob("*") if path.is_file()}
        self.assertNotIn("harness.sqlite3", inventory)
        self.assertNotIn("examples/synthetic-episode.json", inventory)
        self.assertFalse(any("__pycache__" in name for name in inventory))

    def test_explicit_store_is_required_and_no_implicit_lab_is_created(self):
        code, data = self.run_cli("init", with_store=False)
        self.assertEqual(code, 2)
        self.assertFalse(data["ok"])
        self.assertFalse((self.root / ".harness-lab").exists())
        self.assertFalse(self.store.exists())

    def test_standalone_review_and_approval_work_across_processes(self):
        self.assertEqual(self.run_cli("init")[0], 0)
        source = self.root / "approved synthetic summary.json"
        episode = json.loads((ROOT / "examples" / "synthetic-episode.json").read_text(encoding="utf-8"))
        source.write_text(json.dumps(episode), encoding="utf-8")
        code, proposed = self.run_cli("propose", str(source))
        self.assertEqual(code, 0)
        proposal = proposed["result"]["proposal"]
        self.assertEqual(self.run_cli("recall", "--project", "synthetic-build")[1]["result"], [])
        review = self.run_cli("review", proposal)[1]["result"]
        self.assertEqual(self.run_cli("approve", proposal, "--review-token", "bad", "--reviewed-by", "fixture")[0], 2)
        code, active = self.run_cli("approve", proposal, "--review-token", review["review_token"], "--reviewed-by", "fixture")
        self.assertEqual(code, 0)
        self.assertFalse(active["result"]["installed"])
        self.assertEqual(self.run_cli("recall", "--project", "another-project")[1]["result"], [])
        self.assertEqual(len(self.run_cli("recall", "--project", "synthetic-build")[1]["result"]), 1)
        self.assertTrue(self.run_cli("audit")[1]["result"]["ok"])

    def test_competing_process_approvals_cannot_overwrite_each_other(self):
        self.assertEqual(self.run_cli("init")[0], 0)
        proposals = []
        for index in range(2):
            episode = json.loads((ROOT / "examples" / "synthetic-episode.json").read_text(encoding="utf-8"))
            episode["steps"].append(f"Synthetic competing proposal {index}.")
            source = self.root / f"episode-{index}.json"
            source.write_text(json.dumps(episode), encoding="utf-8")
            proposal = self.run_cli("propose", str(source))[1]["result"]["proposal"]
            review = self.run_cli("review", proposal)[1]["result"]
            proposals.append((proposal, review["review_token"]))
        processes = [subprocess.Popen(
            [sys.executable, "-I", "-B", str(self.launcher), "--store", str(self.store), "approve", proposal,
             "--review-token", token, "--reviewed-by", "synthetic-reviewer"],
            cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for proposal, token in proposals]
        responses = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=20)
            responses.append((process.returncode, json.loads(stdout)))
        self.assertCountEqual([code for code, _ in responses], [0, 2])
        self.assertEqual(len(self.run_cli("history", "ca-check-arm64-wheels")[1]["result"]), 1)
        self.assertTrue(self.run_cli("audit")[1]["result"]["ok"])

    def test_changed_runtime_is_rejected_before_store_creation(self):
        runtime = self.candidate / "scripts" / "codex_autoharness" / "store.py"
        with runtime.open("a", encoding="utf-8") as target:
            target.write("\n# synthetic drift\n")
        self.assertEqual(self.run_cli("init")[0], 2)
        self.assertFalse(self.store.exists())

    def test_unexpected_import_module_is_rejected_without_execution(self):
        sentinel = self.root / "unexpected-module-ran"
        rogue = self.candidate / "scripts" / "sqlite3.py"
        rogue.write_text(f"from pathlib import Path\nPath({str(sentinel)!r}).touch()\n", encoding="utf-8")
        self.assertEqual(self.run_cli("init")[0], 2)
        self.assertFalse(sentinel.exists())
        self.assertFalse(self.store.exists())

    def test_manifest_path_escape_is_rejected_without_reading_it(self):
        manifest_path = self.candidate / "bundle-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"]["../outside.py"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(self.run_cli("init")[0], 2)
        self.assertFalse(self.store.exists())

    def test_hardlinked_bundle_entry_is_rejected(self):
        source = self.candidate / "SKILL.md"
        os.link(source, self.root / "other-skill-name")
        self.assertEqual(self.run_cli("init")[0], 2)
        self.assertFalse(self.store.exists())

    if os.name == "nt":
        def test_junction_in_bundle_is_rejected_before_traversal(self):
            import _winapi
            outside = self.root / "outside"
            outside.mkdir()
            (outside / "unrelated.txt").write_text("synthetic unrelated file", encoding="utf-8")
            references = self.candidate / "references"
            (references / "workflow.md").unlink()
            references.rmdir()
            _winapi.CreateJunction(str(outside), str(references))
            self.addCleanup(os.rmdir, references)
            self.assertEqual(self.run_cli("init")[0], 2)
            self.assertFalse(self.store.exists())
            self.assertEqual((outside / "unrelated.txt").read_text(), "synthetic unrelated file")


if __name__ == "__main__":
    unittest.main()
