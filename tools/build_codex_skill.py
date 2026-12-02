"""Prepare a self-contained skill under a new staging path; never install it."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from codex_autoharness.store import safe_path
from codex_autoharness.validation import HarnessError


TEMPLATE = ROOT / "integrations" / "codex-autoharness"
SOURCES = {name: TEMPLATE / name for name in (
    "SKILL.md", "agents/openai.yaml", "references/workflow.md", "scripts/harness.py")}
SOURCES.update({"scripts/codex_autoharness/" + name: ROOT / "codex_autoharness" / name
                for name in ("__init__.py", "__main__.py", "store.py", "validation.py",
                             "background.py", "background_ui.py", "user_presence.py")})


def build(output):
    output = safe_path(output)
    if output.exists():
        raise HarnessError("Candidate output must not exist; existing content is never overwritten")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="codex-skill-stage-", dir=output.parent) as staging:
        stage = Path(staging) / "codex-autoharness"
        stage.mkdir()
        hashes = {}
        for relative, source in SOURCES.items():
            source = safe_path(source)
            if not source.is_file() or source.stat().st_size > 256 * 1024:
                raise HarnessError("A source file exceeds the bundle limit")
            content = source.read_bytes()
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            hashes[relative] = hashlib.sha256(content).hexdigest()
        bundle_id = hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        manifest = {"format": 1, "skill": "codex-autoharness", "files": hashes,
                    "bundle_id": bundle_id}
        (stage / "bundle-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        stage.rename(output)
    return {"candidate": str(output), "bundle_id": bundle_id, "files": len(hashes) + 1,
            "installed": False, "uploaded": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        result = build(args.output)
    except (HarnessError, OSError, ValueError):
        print(json.dumps({"ok": False, "error": "Candidate build refused; check staging path and source files"}))
        return 2
    print(json.dumps({"ok": True, "result": result}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
