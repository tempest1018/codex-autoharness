"""Inspect explicit staged/committed Git blobs. Never upload or print matches."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = frozenset({
    ".gitattributes", ".gitignore", "PUBLISHING.md", "README.md", "pyproject.toml",
    "codex_autoharness/__init__.py", "codex_autoharness/__main__.py",
    "codex_autoharness/store.py", "codex_autoharness/validation.py",
    "codex_autoharness/background.py", "codex_autoharness/background_ui.py",
    "codex_autoharness/user_presence.py", "tests/test_background.py",
    "docs/BACKGROUND_LEARNING.md",
    "examples/synthetic-episode.json", "tests/test_harness.py", "tests/test_publish.py",
    "tools/check_publish.py", "tools/run_tests.py",
    "tests/test_readiness.py", "tests/test_codex_bundle.py", "tools/build_codex_skill.py",
    "tests/test_security.py", "SECURITY_REVIEW.md",
    "tools/run_security_batch.py", "tests/test_security_batch.py",
    "integrations/codex-autoharness/SKILL.md",
    "integrations/codex-autoharness/agents/openai.yaml",
    "integrations/codex-autoharness/references/workflow.md",
    "integrations/codex-autoharness/scripts/harness.py",
})
PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "credential token": re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})\b"),
    "credential assignment": re.compile(r"(?i)\b(?:api[_ -]?key|access[_ -]?token|password|secret|authorization)\s*[:=]\s*['\"]?([^\s'\",;]+)"),
    "bearer token": re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{12,}"),
    "credential URL": re.compile(r"https?://[^\s/@:]+:[^\s/@]+@"),
    "Windows profile path": re.compile(r"(?i)\b[A-Z]:[\\/]+Users[\\/]+[A-Z0-9_. -]+"),
    "Linux profile path": re.compile(r"/(?:home|Users)/[A-Za-z0-9_.-]+/"),
    "private network address": re.compile(r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"),
    "email address": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
}


def scan_content(path, content):
    if len(content) > 256 * 1024:
        return ["oversized source blob"]
    try:
        decoded = content.decode("utf-8")
    except UnicodeError:
        return ["non-UTF-8 blob"]
    if "\x00" in decoded:
        return ["binary content"]
    findings = set()
    for category, pattern in PATTERNS.items():
        for match in pattern.finditer(decoded):
            if category == "email address" and match.group().lower().endswith("@users.noreply.github.com"):
                continue
            if (path == "tests/test_harness.py" and
                    ((category == "credential assignment" and match.group(1) == "synthetic-sensitive-value") or
                     (category == "private key" and match.group() == "-----BEGIN " + "PRIVATE KEY-----"))):
                continue
            findings.add(category)
    return sorted(findings)


def git(*args):
    # Read object data, with no shell, filters, fsmonitor helper, hooks or network.
    result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(ROOT), *args],
                            capture_output=True, check=False)
    if result.returncode:
        raise ValueError("A local Git object read failed; verify repository state")
    return result.stdout


def check(index=False, revision=None):
    repository = Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve()
    if repository != ROOT:
        raise ValueError("The Git repository root must be this codex-autoharness folder")
    if index:
        entries = git("ls-files", "--stage", "-z").split(b"\x00")
    else:
        if not revision or not re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", revision):
            raise ValueError("revision must be a full commit hash")
        entries = git("ls-tree", "-r", "-z", revision).split(b"\x00")
    findings, inspected = [], []
    for entry in entries:
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        path = raw_path.decode("utf-8", errors="strict")
        mode, middle, last = metadata.decode("ascii").split()
        blob = middle if index else last
        categories = []
        if path not in ALLOWLIST:
            # Avoid echoing an unexpected filename that might itself identify a person.
            findings.append({"file": "<unapproved path>", "categories": ["file outside source allowlist"]})
            continue
        if mode != "100644":
            categories.append("unexpected file mode, link, executable or submodule")
        if index and last != "0":
            categories.append("unmerged index entry")
        if not categories:
            categories.extend(scan_content(path, git("cat-file", "blob", blob)))
        inspected.append(path)
        if categories:
            findings.append({"file": path, "categories": categories})
    if not inspected:
        findings.append({"file": "<source>", "categories": ["no approved source files found"]})
    return {"ok": not findings, "mode": "index" if index else "commit",
            "revision": revision, "files": sorted(inspected), "findings": findings,
            "limits": "Heuristic blob scan only; review all outgoing history and commit metadata separately.",
            "uploaded": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--index", action="store_true")
    mode.add_argument("--revision")
    args = parser.parse_args()
    try:
        report = check(args.index, args.revision)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "uploaded": False}))
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
