"""Synthetic publishing checks; no Git commands, network, or uploads."""

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "tools" / "check_publish.py"
SPEC = importlib.util.spec_from_file_location("publish_check", SOURCE)
publish = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publish)


class PublishingTests(unittest.TestCase):
    def test_generic_source_is_accepted(self):
        self.assertEqual(publish.scan_content("README.md", b"Generic source documentation"), [])

    def test_credentials_are_detected_without_echoing_values(self):
        fake = "sk-" + "x" * 32
        findings = publish.scan_content("README.md", fake.encode())
        self.assertIn("credential token", findings)
        self.assertNotIn(fake, str(findings))

    def test_private_paths_addresses_and_emails_are_detected(self):
        windows_path = "C:" + "\\Users\\" + "Example\\project"
        linux_path = "/home/" + "example/project"
        address = "192." + "168.2.3"
        email = "person" + "@example.test"
        for value, category in ((windows_path, "Windows profile path"),
                                (linux_path, "Linux profile path"),
                                (address, "private network address"), (email, "email address")):
            with self.subTest(category=category):
                self.assertIn(category, publish.scan_content("README.md", value.encode()))

    def test_only_exact_negative_test_placeholder_is_exempt(self):
        fixture = "api_key=" + "synthetic-sensitive-value"
        self.assertEqual(publish.scan_content("tests/test_harness.py", fixture.encode()), [])
        self.assertIn("credential assignment", publish.scan_content("README.md", fixture.encode()))
        other = "api_key=" + "another-value"
        self.assertIn("credential assignment", publish.scan_content("tests/test_harness.py", other.encode()))

    def test_binary_and_large_blobs_are_rejected(self):
        self.assertEqual(publish.scan_content("README.md", b"a\x00b"), ["binary content"])
        self.assertEqual(publish.scan_content("README.md", b"x" * (256 * 1024 + 1)), ["oversized source blob"])

    def test_index_uses_staged_object_content(self):
        blob = b"a" * 40
        responses = [str(publish.ROOT).encode(), b"100644 " + blob + b" 0\tREADME.md\x00", b"Approved generic documentation"]
        with patch.object(publish, "git", side_effect=responses) as git:
            result = publish.check(index=True)
        self.assertTrue(result["ok"])
        self.assertEqual(git.call_args_list[-1].args, ("cat-file", "blob", blob.decode()))
        self.assertFalse(result["uploaded"])

    def test_unapproved_paths_are_rejected_without_reading_or_echoing_them(self):
        responses = [str(publish.ROOT).encode(), b"100644 " + b"a" * 40 + b" 0\tprivate-personal-file.txt\x00"]
        with patch.object(publish, "git", side_effect=responses) as git:
            result = publish.check(index=True)
        self.assertFalse(result["ok"])
        self.assertNotIn("private-personal-file", str(result))
        self.assertEqual(git.call_count, 2)

    def test_symlink_is_not_read_as_a_source_blob(self):
        responses = [str(publish.ROOT).encode(), b"120000 " + b"a" * 40 + b" 0\tREADME.md\x00"]
        with patch.object(publish, "git", side_effect=responses) as git:
            result = publish.check(index=True)
        self.assertFalse(result["ok"])
        self.assertEqual(git.call_count, 2)

    def test_parent_repository_is_rejected(self):
        with patch.object(publish, "git", return_value=str(publish.ROOT.parent).encode()):
            with self.assertRaises(ValueError):
                publish.check(index=True)

    def test_commit_check_requires_full_hash_and_reads_commit_tree(self):
        with patch.object(publish, "git", return_value=str(publish.ROOT).encode()):
            with self.assertRaises(ValueError):
                publish.check(revision="HEAD")
        revision = "b" * 40
        responses = [str(publish.ROOT).encode(), b"100644 blob " + b"a" * 40 + b"\tREADME.md\x00", b"Generic documentation"]
        with patch.object(publish, "git", side_effect=responses) as git:
            report = publish.check(revision=revision)
        self.assertTrue(report["ok"])
        self.assertEqual(git.call_args_list[1].args, ("ls-tree", "-r", "-z", revision))


if __name__ == "__main__":
    unittest.main()
