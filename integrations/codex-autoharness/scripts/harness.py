"""Verify a self-contained controller bundle before loading its local runtime."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys


FILES = frozenset({
    "SKILL.md", "agents/openai.yaml", "references/workflow.md", "scripts/harness.py",
    "scripts/codex_autoharness/__init__.py", "scripts/codex_autoharness/__main__.py",
    "scripts/codex_autoharness/store.py", "scripts/codex_autoharness/validation.py",
    "scripts/codex_autoharness/background.py", "scripts/codex_autoharness/background_ui.py",
    "scripts/codex_autoharness/user_presence.py",
})


def verify_bundle(root):
    root = Path(os.path.abspath(root))
    for path in (root, *root.parents):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("Bundle paths must not contain links or reparse points")
    actual = set()
    allowed_directories = {"agents", "references", "scripts", "scripts/codex_autoharness"}

    def inspect(directory):
        # Inspect each directory before descending; never traverse a junction.
        with os.scandir(directory) as entries:
            for entry in entries:
                path = Path(entry.path)
                relative = path.relative_to(root).as_posix()
                # Windows scandir metadata may omit the actual hardlink count.
                info = path.lstat()
                if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                        or (stat.S_ISREG(info.st_mode) and info.st_nlink > 1)):
                    raise ValueError("Bundle entries must not be linked")
                if stat.S_ISDIR(info.st_mode):
                    if relative not in allowed_directories:
                        raise ValueError("Unknown bundle directory")
                    inspect(path)
                elif stat.S_ISREG(info.st_mode) and relative in FILES | {"bundle-manifest.json"}:
                    actual.add(relative)
                else:
                    raise ValueError("Unknown bundle entry")

    inspect(root)
    if actual != FILES | {"bundle-manifest.json"}:
        raise ValueError("Bundle file inventory differs from the approved format")
    manifest_path = root / "bundle-manifest.json"
    if manifest_path.stat().st_size > 16 * 1024:
        raise ValueError("Bundle manifest is oversized")
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate bundle manifest key")
            result[key] = value
        return result
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    if (not isinstance(manifest, dict) or type(manifest.get("format")) is not int or manifest["format"] != 1
            or manifest.get("skill") != "codex-autoharness" or not isinstance(manifest.get("files"), dict)
            or set(manifest["files"]) != FILES):
        raise ValueError("Unsupported bundle manifest")
    for relative, expected in manifest["files"].items():
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("Invalid bundle digest")
        path = root / relative
        if path.stat().st_size > 256 * 1024:
            raise ValueError("Bundle file is oversized")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Bundle file content has changed")
    identity = hashlib.sha256(json.dumps(manifest["files"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if identity != manifest["bundle_id"]:
        raise ValueError("Bundle identity does not match its inventory")
    return identity


def main():
    minimum = (3, 13) if os.name == "nt" else (3, 11)
    if sys.version_info < minimum:
        print(json.dumps({"ok": False, "error": "Use maintained Python 3.13+ on Windows or 3.11+ on other platforms"}))
        return 2
    root = Path(os.path.abspath(__file__)).parents[1]
    try:
        verify_bundle(root)
        args = sys.argv[1:]
        if not any(arg in ("-h", "--help", "--version") for arg in args):
            if not any(arg == "--store" or arg.startswith("--store=") for arg in args):
                raise ValueError("An explicit approved private --store is required")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print(json.dumps({"ok": False, "error": "Bundle validation failed or explicit --store is missing"}))
        return 2
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / "scripts"))
    from codex_autoharness.__main__ import main as harness_main
    return harness_main(args)


if __name__ == "__main__":
    sys.exit(main())
