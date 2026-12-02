"""Finite elevated regression batch. No fixes, installation, or network actions."""

from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from codex_autoharness.store import safe_path
from tools.check_publish import ALLOWLIST
from tools.run_tests import atomic_output, guard_output, is_windows_admin


def review_numbers(start, count):
    if not 1 <= start <= 7 or not 1 <= count <= 3 or start + count - 1 >= 8:
        raise ValueError("Stop and report before security review run 8")
    return list(range(start, start + count))


def snapshot():
    content = {}
    for relative in sorted(ALLOWLIST):
        if relative == "SECURITY_REVIEW.md":
            continue  # Results are appended after verification; not an executable input.
        path = safe_path(ROOT / relative)
        if not path.is_file() or path.stat().st_size > 256 * 1024:
            raise ValueError("Invalid reviewed source input")
        content[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-run", type=int, required=True)
    parser.add_argument("--count", type=int, default=3)
    args = parser.parse_args(argv)
    numbers = review_numbers(args.start_run, args.count)
    if os.name != "nt" or sys.version_info < (3, 13) or not is_windows_admin():
        parser.error("This batch requires the approved elevated maintained Windows interpreter")
    output = ROOT / ".test-output" / "security-audit" / "background-v030"
    guard_output(output)
    output.mkdir(parents=True, exist_ok=True)
    for number in numbers:
        if (output / f"run-{number:02d}.json").exists():
            raise ValueError("Refusing to overwrite an existing numbered verification")
    frozen = snapshot()
    results = []
    for number in numbers:
        if snapshot() != frozen:
            raise ValueError("Reviewed source changed; stop and reset the clean streak")
        started = datetime.now(timezone.utc)
        process = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "tools" / "run_tests.py"),
             "--suite", "all", "--require-admin"], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        report_path = ROOT / ".test-output" / "windows-link-validation" / "result.json"
        guard_output(report_path)
        if not report_path.is_file() or report_path.stat().st_size > 16384:
            raise ValueError("Full-suite report is missing or oversized")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        valid = (process.returncode == 0 and report.get("success") is True
                 and report.get("tests_run", 0) >= 121 and report.get("failures") == 0
                 and report.get("errors") == 0 and report.get("skipped") == 0
                 and report.get("windows_admin") is True
                 and report.get("suite") == "all" and report.get("synthetic_only") is True
                 and datetime.fromisoformat(report["completed_at_utc"]) >= started
                 and snapshot() == frozen)
        entry = {"security_review_run": number, "source_snapshot": frozen,
                 "verification_ok": valid, "test_report": report,
                 "note": "Regression verification; source-review findings are recorded separately.",
                 "uploaded": False, "installed_updated": False}
        with atomic_output(output / f"run-{number:02d}.json") as stream:
            json.dump(entry, stream, indent=2)
        log_path = ROOT / ".test-output" / "windows-link-validation" / "unittest.txt"
        guard_output(log_path)
        if log_path.is_file() and log_path.stat().st_size <= 256 * 1024:
            with atomic_output(output / f"run-{number:02d}-tests.txt") as stream:
                stream.write(log_path.read_text(encoding="utf-8"))
        results.append({"run": number, "ok": valid, "tests": report.get("tests_run"),
                        "failures": report.get("failures"), "errors": report.get("errors"),
                        "skipped": report.get("skipped")})
        if not valid:
            break
    summary = {"verification_runs": results, "source_snapshot": frozen,
               "all_passed": len(results) == len(numbers) and all(row["ok"] for row in results),
               "uploaded": False, "installed_updated": False}
    with atomic_output(output / "summary.json") as stream:
        json.dump(summary, stream, indent=2)
    print(json.dumps(summary, indent=2))
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
