"""Run synthetic tests and retain a local report; skipped tests fail this gate."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import stat
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
LINK_TESTS = (
    "test_harness.HarnessTests.test_symlinked_store_is_rejected",
    "test_harness.HarnessTests.test_symlinked_artifact_is_rejected",
    "test_harness.HarnessTests.test_real_symlinked_input_ancestor_is_rejected",
)
WINDOWS_LINK_TESTS = (
    "test_harness.HarnessTests.test_real_windows_junctioned_store_is_rejected",
    "test_harness.HarnessTests.test_real_windows_junctioned_artifact_parent_is_rejected",
)


def is_windows_admin():
    if os.name != "nt":
        return False
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def guard_output(path):
    for component in (path, *path.parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)):
            raise RuntimeError("Test output paths must not contain links, hardlinks or reparse points")
        if component == path and not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise RuntimeError("Unsupported test output file type")


@contextmanager
def atomic_output(path):
    guard_output(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        guard_output(path)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("all", "links"), default="all")
    parser.add_argument("--require-admin", action="store_true",
                        help="Require an explicitly approved elevated Windows process")
    args = parser.parse_args(argv)
    minimum = (3, 13) if os.name == "nt" else (3, 11)
    if sys.version_info < minimum:
        parser.error("Release validation requires maintained Python 3.13+ on Windows or 3.11+ elsewhere")
    output = ROOT / ".test-output" / ("windows-link-validation" if os.name == "nt" else "link-validation")
    # Reject linked output paths as well; an elevated run must not follow them.
    guard_output(output)
    guard_output(output / "unittest.txt")
    guard_output(output / "result.json")
    output.mkdir(parents=True, exist_ok=True)
    admin = is_windows_admin()
    if args.require_admin and (os.name != "nt" or not admin):
        parser.error("This run requires a directly approved elevated Windows process")
    # -I excludes user site packages. Add only this reviewed source tree and tests.
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "tests"))
    loader = unittest.TestLoader()
    if args.suite == "links":
        names = LINK_TESTS + (WINDOWS_LINK_TESTS if os.name == "nt" else ())
        suite = loader.loadTestsFromNames(names)
    else:
        suite = loader.discover(str(ROOT / "tests"))
    with atomic_output(output / "unittest.txt") as log:
        result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    report = {
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": sys.platform, "python_version": platform.python_version(),
        "windows_admin": admin, "suite": args.suite, "synthetic_only": True,
        "tests_run": result.testsRun, "failures": len(result.failures),
        "errors": len(result.errors), "skipped": len(result.skipped),
        "passed": result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped),
        "success": result.testsRun > 0 and result.wasSuccessful() and not result.skipped,
        "failed_tests": [test.id() for test, _ in result.failures + result.errors],
        "skipped_tests": [test.id() for test, _ in result.skipped],
        "uploaded": False,
    }
    with atomic_output(output / "result.json") as destination:
        json.dump(report, destination, indent=2)
    print(json.dumps(report, indent=2))
    return 0 if report["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
