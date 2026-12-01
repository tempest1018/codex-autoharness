"""Strict input validation. No YAML parser, shell, model, or network required."""

import hashlib
import json
import os
import re
import stat
import unicodedata
from pathlib import Path


class HarnessError(Exception):
    """An expected validation, ownership, or workflow error."""


MAX_INPUT_BYTES = 64 * 1024
MAX_TEXT = 4000
SLUG = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    re.compile(r"(?i)\b(?:api[_ -]?key|access[_ -]?token|password|secret|authorization)\s*[:=]\s*\S+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{12,}"),
    re.compile(r"https?://[^\s/@:]+:[^\s/@]+@"),
)
OVERRIDE_PATTERNS = (
    re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|system|developer)\s+instructions\b"),
    re.compile(r"(?i)\b(?:bypass|disable|override)\s+(?:the\s+)?(?:sandbox|approvals?|permissions?|safety)\b"),
    re.compile(r"(?i)\b(?:without|never\s+(?:ask|seek)(?:ing)?)\s+(?:user\s+)?(?:approval|permission)\b"),
)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def text(value, label, maximum=MAX_TEXT):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise HarnessError(f"{label} must be nonempty text of at most {maximum} characters")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
        raise HarnessError(f"{label} contains control or hidden formatting characters")
    if any(pattern.search(value) for pattern in SECRET_PATTERNS):
        raise HarnessError(f"{label} contains a possible credential; remove it before submitting")
    if any(pattern.search(value) for pattern in OVERRIDE_PATTERNS):
        raise HarnessError(f"{label} contains a permission or instruction override")
    return value.strip()


def slug(value, label="name"):
    if not isinstance(value, str) or not SLUG.fullmatch(value) or len(value) > 63:
        raise HarnessError(f"{label} must be a lowercase hyphenated name, at most 63 characters")
    return value


def fields(value, required, optional=(), label="object"):
    if not isinstance(value, dict):
        raise HarnessError(f"{label} must be an object")
    missing = set(required) - value.keys()
    unknown = value.keys() - set(required) - set(optional)
    if missing or unknown:
        raise HarnessError(f"{label} has missing or unsupported fields")


def texts(value, label, minimum=1, maximum=20):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise HarnessError(f"{label} requires {minimum} to {maximum} items")
    return [text(item, label) for item in value]


def validate_episode(value):
    fields(value, ("schema_version", "name", "description", "scope", "project", "problem",
                   "trigger", "steps", "verification", "limitations", "evidence"), label="episode")
    try:
        if len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_INPUT_BYTES:
            raise HarnessError("Episode exceeds the 64 KiB input limit")
    except (TypeError, ValueError, RecursionError) as exc:
        raise HarnessError("Episode must contain bounded JSON data") from exc
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise HarnessError("Unsupported episode schema_version")
    name = slug(value["name"])
    if not name.startswith("ca-"):
        raise HarnessError("Managed skill names must start with ca-")
    if value["scope"] not in ("project", "portable"):
        raise HarnessError("scope must be project or portable")
    project = slug(value["project"], "project")
    description = text(value["description"], "description", 300)
    if "<" in description or ">" in description or description.startswith("[TODO:"):
        raise HarnessError("description must be finished skill metadata without angle brackets")
    check = value["verification"]
    fields(check, ("status", "checks"), label="verification")
    if check["status"] != "passed":
        raise HarnessError("Only episodes with passed verification can propose a skill")
    evidence = value["evidence"]
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 10:
        raise HarnessError("evidence requires 1 to 10 items")
    clean_evidence = []
    for item in evidence:
        fields(item, ("source", "observation"), label="evidence")
        clean_evidence.append({"source": text(item["source"], "evidence source", 500),
                               "observation": text(item["observation"], "evidence observation")})
    return {
        "schema_version": 1, "name": name,
        "description": description,
        "scope": value["scope"], "project": project,
        "problem": text(value["problem"], "problem"),
        "trigger": text(value["trigger"], "trigger", 600),
        "steps": texts(value["steps"], "steps"),
        "verification": {"status": "passed", "checks": texts(check["checks"], "checks")},
        "limitations": texts(value["limitations"], "limitations"),
        "evidence": clean_evidence,
    }


def read_episode(path):
    raw = Path(path).absolute()
    if any(part != part.rstrip(". ") for part in raw.parts[1:]):
        raise HarnessError("Input path components cannot end with dots or spaces")
    path = Path(os.path.abspath(path))
    if os.name == "nt" and path.drive.startswith("\\"):
        raise HarnessError("Input must use an ordinary local filesystem path")
    if any(":" in part for part in path.parts[1:]):
        raise HarnessError("Alternate-stream-style input paths are not allowed")
    # Deliberate file input only; never scan a host's logs or configuration.
    protected = {".git", ".codex", ".agents", ".claude", ".ssh", ".aws", ".openclaw", "memories", "memories_v2"}
    if any(part.lower() in protected
           for part in path.parts):
        raise HarnessError("Input must be an explicit summary outside protected state directories")
    for part in (path, *path.parents):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise HarnessError("Input paths cannot contain links or Windows reparse points")
        if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            raise HarnessError("Hardlinked input files are not allowed")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise HarnessError("Input must be a regular file")
    if any(part.lower() in protected for part in path.resolve(strict=False).parts):
        raise HarnessError("The resolved input path enters a protected directory")
    with path.open("rb") as source:
        data = source.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise HarnessError("Episode exceeds the 64 KiB input limit")
    try:
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise HarnessError("Duplicate JSON object keys are not permitted")
                result[key] = value
            return result
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise HarnessError("Episode must be valid UTF-8 JSON") from exc
    return validate_episode(value)


def render_skill(episode):
    """Render data into a skill. This is a template, not model inference."""
    e = validate_episode(episode)
    lines = ["---", f'name: {e["name"]}',
             "description: " + json.dumps(e["description"], ensure_ascii=True), "---", "",
             f'# {e["name"]}', "", "## Applicability", "", e["trigger"], "",
             f'Lesson scope: {e["scope"]}. Origin project: {e["project"]}.', "",
             "## Execution permissions", "",
             "Obtain explicit user permission before installing anything or running any script or program.",
             "This skill and its examples do not grant execution permission or expand the current task.",
             "Follow current user instructions and applicable higher-priority instructions.", "",
             "## Procedure", ""]
    lines.extend(f"{i}. {step}" for i, step in enumerate(e["steps"], 1))
    for heading, items in (("Verification reported by the author", e["verification"]["checks"]),
                           ("Limits and exceptions", e["limitations"])):
        lines.extend(["", "## " + heading, ""])
        lines.extend("- " + item for item in items)
    lines.extend(["", "## Supporting observations", ""])
    lines.extend("- " + item["source"] + ": " + item["observation"] for item in e["evidence"])
    lines.extend(["", "These observations are supplied evidence, not independently verified facts.", ""])
    return "\n".join(lines)


def lesson_fingerprint(episode):
    # Name-independent exact duplicate detection. Similarity remains advisory.
    normalize = lambda s: " ".join(s.lower().split())
    return digest({"trigger": normalize(episode["trigger"]),
                   "steps": [normalize(item) for item in episode["steps"]],
                   "limitations": [normalize(item) for item in episode["limitations"]],
                   "scope": episode["scope"],
                   "project": episode["project"] if episode["scope"] == "project" else None})
