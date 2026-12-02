"""An explicitly initialized lab store; never installs skills into Codex."""

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from difflib import SequenceMatcher, unified_diff
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile
import uuid

from .validation import (HarnessError, canonical, digest, lesson_fingerprint,
                         render_skill, slug, text, validate_episode)


MARKER = ".codex-autoharness-lab.json"
PROTECTED = {".git", ".codex", ".agents", ".claude", ".ssh", ".aws", ".openclaw", "memories", "memories_v2"}


def safe_path(path):
    raw = Path(path).absolute()
    if any(part != part.rstrip(". ") for part in raw.parts[1:]):
        raise HarnessError("Path components cannot end with dots or spaces")
    path = Path(os.path.abspath(path))
    if os.name == "nt" and path.drive.startswith("\\"):
        raise HarnessError("Stores must use ordinary local filesystem paths")
    if any(":" in part for part in path.parts[1:]):
        raise HarnessError("Alternate-stream-style paths are not allowed")
    if any(part.lower() in PROTECTED for part in path.parts):
        raise HarnessError("The prototype cannot use a live agent, credential, or memory directory")
    if path == Path(path.anchor) or path == Path.home():
        raise HarnessError("A dedicated lab subdirectory is required")
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise HarnessError("Symbolic links and Windows reparse points are not allowed in store paths")
        if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            raise HarnessError("Hardlinked files are not allowed in store paths")
    resolved = path.resolve(strict=False)
    if any(part.lower() in PROTECTED for part in resolved.parts):
        raise HarnessError("The resolved path enters a protected agent or repository directory")
    return path


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    @classmethod
    def initialize(cls, root):
        root = safe_path(root)
        if os.name == "nt" and sys.version_info < (3, 13):
            raise HarnessError("Windows private-store creation requires Python 3.13+")
        if root.exists():
            raise HarnessError("Initialize requires a new dedicated private directory")
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
        marker = {"format": "codex-autoharness-lab", "version": 1, "owner": uuid.uuid4().hex}
        with (root / MARKER).open("x", encoding="utf-8") as output:
            output.write(canonical(marker))
        store = cls(root)
        with store.connection(write=True, _create=True) as db:
            db.executescript("""
                CREATE TABLE proposals (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL, token TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected'))
                );
                CREATE TABLE skills (
                    name TEXT PRIMARY KEY, current_revision INTEGER,
                    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
                    FOREIGN KEY(current_revision) REFERENCES revisions(id)
                );
                CREATE TABLE revisions (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, episode TEXT NOT NULL,
                    body TEXT NOT NULL, body_hash TEXT NOT NULL, created TEXT NOT NULL,
                    FOREIGN KEY(name) REFERENCES skills(name)
                );
                CREATE TABLE outcomes (
                    id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, project TEXT NOT NULL,
                    result TEXT NOT NULL CHECK(result IN ('success','failure','unknown')),
                    note TEXT NOT NULL, created TEXT NOT NULL,
                    FOREIGN KEY(revision) REFERENCES revisions(id)
                );
                CREATE TABLE events (
                    seq INTEGER PRIMARY KEY, record TEXT NOT NULL, previous TEXT NOT NULL,
                    hash TEXT NOT NULL
                );
            """)
            store.event(db, "initialized", {"owner": marker["owner"]})
        return store

    def __init__(self, root):
        self.root = safe_path(root)
        path = safe_path(self.root / MARKER)
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise HarnessError("Store ownership marker must be a regular file")
            if path.stat().st_size > 1024:
                raise HarnessError("Invalid store ownership marker")
            marker = json.loads(path.read_text(encoding="utf-8"))
            if (marker["format"] != "codex-autoharness-lab" or type(marker["version"]) is not int
                    or marker["version"] != 1
                    or not re.fullmatch(r"[0-9a-f]{32}", marker["owner"])):
                raise ValueError("Invalid marker")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise HarnessError("Not an initialized lab store; use init on a dedicated directory") from exc
        self.owner = marker["owner"]
        self.db_path = safe_path(self.root / "harness.sqlite3")

    @contextmanager
    def connection(self, write=False, _create=False, commit_guard=None):
        safe_path(self.db_path)
        for suffix in ("-journal", "-wal", "-shm"):
            safe_path(str(self.db_path) + suffix)
        if not _create and not self.db_path.is_file():
            raise HarnessError("Store database is missing; restore the store instead of recreating it")
        if _create and self.db_path.exists():
            raise HarnessError("Refusing to initialize over an existing database")
        mode = "rwc" if _create else ("rw" if write else "ro")
        db = sqlite3.connect(self.db_path.as_uri() + "?mode=" + mode, timeout=10, uri=True)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                with commit_guard() if commit_guard else nullcontext():
                    db.commit()
            elif db.in_transaction:
                db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def event(self, db, action, details):
        last = db.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        previous = last["hash"] if last else "0" * 64
        record = {"action": action, "details": details, "at": now(), "owner": self.owner}
        hashed = digest({"previous": previous, "record": record})
        db.execute("INSERT INTO events(record,previous,hash) VALUES(?,?,?)",
                   (canonical(record), previous, hashed))

    def mutation_stamp(self, db, name):
        """Bind reviews to the last transition, including a return to old content."""
        for row in db.execute("SELECT record,hash FROM events ORDER BY seq DESC"):
            record = json.loads(row["record"])
            if not isinstance(record, dict):
                raise HarnessError("Invalid audit record")
            if record.get("action") in {"activated", "archive", "rollback"}:
                if record.get("details", {}).get("name") == name:
                    return row["hash"]
        return None

    def artifact_path(self, name, body_hash):
        slug(name)
        if not re.fullmatch(r"[0-9a-f]{64}", body_hash):
            raise HarnessError("Invalid artifact hash")
        return safe_path(self.root / "artifacts" / name / body_hash / "SKILL.md")

    def write_artifact(self, name, body, body_hash):
        path = self.artifact_path(name, body_hash)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.stat().st_size > 128 * 1024:
                raise HarnessError("Existing artifact exceeds the content limit")
            if path.read_text(encoding="utf-8") != body:
                raise HarnessError("An existing artifact has changed; refusing to overwrite it")
            return
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                             dir=path.parent, delete=False) as output:
                temp_name = output.name
                output.write(body)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temp_name, path)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)

    def revision(self, db, revision_id, expected_name=None):
        row = db.execute("SELECT * FROM revisions WHERE id=?", (revision_id,)).fetchone()
        if not row or (expected_name and row["name"] != expected_name):
            raise HarnessError("Revision is not owned by this managed skill")
        if digest(row["body"]) != row["body_hash"]:
            raise HarnessError("Revision content integrity check failed")
        episode = validate_episode(json.loads(row["episode"]))
        if row["name"] != episode["name"] or render_skill(episode) != row["body"]:
            raise HarnessError("Revision evidence does not match its skill")
        path = self.artifact_path(row["name"], row["body_hash"])
        if not path.is_file() or path.stat().st_size > 128 * 1024 or path.read_text(encoding="utf-8") != row["body"]:
            raise HarnessError("Revision artifact is missing or modified")
        return dict(row)

    def current(self, db, name, allow_archived=False):
        row = db.execute("SELECT * FROM skills WHERE name=?", (slug(name),)).fetchone()
        if not row or (row["archived"] and not allow_archived):
            raise HarnessError("No active managed skill with that name")
        return dict(row), self.revision(db, row["current_revision"], name)

    def similar(self, db, episode):
        results = []
        for skill in db.execute("SELECT * FROM skills WHERE archived=0").fetchall():
            revision = self.revision(db, skill["current_revision"], skill["name"])
            other = json.loads(revision["episode"])
            if other["scope"] == "project" and episode["scope"] == "project" and other["project"] != episode["project"]:
                continue
            ratio = SequenceMatcher(None, episode["trigger"].lower(), other["trigger"].lower()).ratio()
            exact = lesson_fingerprint(episode) == lesson_fingerprint(other)
            if exact or ratio >= 0.55 or skill["name"] == episode["name"]:
                results.append({"name": skill["name"], "revision": revision["id"],
                                "exact_duplicate": exact, "trigger_similarity": round(ratio, 3)})
        return sorted(results, key=lambda row: (-row["trigger_similarity"], row["name"]))

    def propose(self, episode, update=False, *, commit_guard=None):
        episode = validate_episode(episode)
        with self.connection(write=True, commit_guard=commit_guard) as db:
            existing = db.execute("SELECT * FROM skills WHERE name=?", (episode["name"],)).fetchone()
            if existing and not update:
                raise HarnessError("This name is already managed; explicitly propose an update")
            if update and (not existing or existing["archived"]):
                raise HarnessError("Updates require an active managed skill")
            if update:
                self.revision(db, existing["current_revision"], episode["name"])
            self.check_duplicates(db, episode)
            payload = {"owner": self.owner, "episode": episode, "body": render_skill(episode),
                       "base_revision": existing["current_revision"] if existing else None,
                       "base_mutation": self.mutation_stamp(db, episode["name"])}
            token = digest(payload)
            repeated = db.execute("SELECT id FROM proposals WHERE token=? AND status='pending'", (token,)).fetchone()
            if repeated:
                return {"proposal": repeated["id"], "status": "pending", "reused": True}
            proposal_id = uuid.uuid4().hex
            db.execute("INSERT INTO proposals VALUES(?,?,?,'pending')", (proposal_id, canonical(payload), token))
            self.event(db, "proposed", {"proposal": proposal_id, "name": episode["name"], "token": token})
            return {"proposal": proposal_id, "status": "pending", "reused": False}

    def check_duplicates(self, db, episode):
        for match in self.similar(db, episode):
            if not match["exact_duplicate"]:
                continue
            if match["name"] != episode["name"]:
                raise HarnessError("An equivalent active lesson already exists; no duplicate was created")
            previous = self.revision(db, match["revision"], match["name"])
            if canonical(episode) == previous["episode"]:
                raise HarnessError("The episode is unchanged; no new revision is needed")

    def proposal(self, db, proposal_id):
        row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            raise HarnessError("Unknown proposal")
        payload = json.loads(row["payload"])
        if (payload.get("owner") != self.owner or digest(payload) != row["token"]
                or render_skill(payload["episode"]) != payload["body"]):
            raise HarnessError("Proposal integrity check failed")
        return dict(row), payload

    def review(self, proposal_id):
        with self.connection() as db:
            proposal, payload = self.proposal(db, proposal_id)
            base = payload["base_revision"]
            old = self.revision(db, base, payload["episode"]["name"])["body"] if base else ""
            current = db.execute("SELECT * FROM skills WHERE name=?", (payload["episode"]["name"],)).fetchone()
            stale = bool((current and (current["archived"] or current["current_revision"] != base))
                         or (not current and base is not None)
                         or "base_mutation" not in payload
                         or payload.get("base_mutation") != self.mutation_stamp(db, payload["episode"]["name"]))
            return {"proposal": proposal_id, "status": proposal["status"], "stale": stale,
                    "name": payload["episode"]["name"], "scope": payload["episode"]["scope"],
                    "origin_project": payload["episode"]["project"], "review_token": proposal["token"],
                    "base_revision": base, "skill": payload["body"], "episode": payload["episode"],
                    "similar": self.similar(db, payload["episode"]),
                    "diff": "".join(unified_diff(old.splitlines(True), payload["body"].splitlines(True),
                                                 fromfile="current/SKILL.md", tofile="proposed/SKILL.md")),
                    "review_notes": ["Evidence and verification are author-reported, not independently checked.",
                                     "Inspect procedural advice for errors, unsafe instructions, and project-specific assumptions.",
                                     "Secret and override detection is heuristic and cannot replace review.",
                                     "Activation affects this isolated lab only; nothing is installed into Codex."]}

    @staticmethod
    def verify_token(actual, supplied):
        if (not isinstance(supplied, str) or not re.fullmatch(r"[0-9a-f]{64}", supplied)
                or not hmac.compare_digest(actual, supplied)):
            raise HarnessError("Review token does not match the exact proposed operation")

    def approve(self, proposal_id, review_token, reviewed_by):
        reviewer = text(reviewed_by, "reviewed_by", 100)
        with self.connection(write=True) as db:
            proposal, payload = self.proposal(db, proposal_id)
            if proposal["status"] != "pending":
                raise HarnessError("Only pending proposals can be activated")
            if "base_mutation" not in payload:
                raise HarnessError("Legacy proposal must be recreated and reviewed before activation")
            self.verify_token(proposal["token"], review_token)
            e = payload["episode"]
            if payload["base_mutation"] != self.mutation_stamp(db, e["name"]):
                raise HarnessError("Stale review: the skill transitioned since this proposal")
            existing = db.execute("SELECT * FROM skills WHERE name=?", (e["name"],)).fetchone()
            if existing:
                if existing["archived"] or existing["current_revision"] != payload["base_revision"]:
                    raise HarnessError("Stale review: the active skill changed; propose and review again")
                self.revision(db, existing["current_revision"], e["name"])
            elif payload["base_revision"] is not None:
                raise HarnessError("Stale review: the original skill is missing")
            self.check_duplicates(db, e)
            if not existing:
                db.execute("INSERT INTO skills(name) VALUES(?)", (e["name"],))
            body_hash = digest(payload["body"])
            cursor = db.execute("INSERT INTO revisions(name,episode,body,body_hash,created) VALUES(?,?,?,?,?)",
                                (e["name"], canonical(e), payload["body"], body_hash, now()))
            revision_id = cursor.lastrowid
            self.write_artifact(e["name"], payload["body"], body_hash)
            db.execute("UPDATE skills SET current_revision=? WHERE name=?", (revision_id, e["name"]))
            db.execute("UPDATE proposals SET status='approved' WHERE id=?", (proposal_id,))
            self.event(db, "activated", {"name": e["name"], "revision": revision_id,
                                        "proposal": proposal_id, "review_token": review_token,
                                        "reviewed_by": reviewer})
            return {"name": e["name"], "revision": revision_id, "installed": False,
                    "artifact": str(self.artifact_path(e["name"], body_hash))}

    def reject(self, proposal_id, reason):
        reason = text(reason, "rejection reason", 1000)
        with self.connection(write=True) as db:
            row, _ = self.proposal(db, proposal_id)
            if row["status"] != "pending":
                raise HarnessError("Only pending proposals can be rejected")
            db.execute("UPDATE proposals SET status='rejected' WHERE id=?", (proposal_id,))
            self.event(db, "rejected", {"proposal": proposal_id, "reason": reason})
        return {"proposal": proposal_id, "status": "rejected"}

    def change_preview(self, db, name, operation, target=None):
        skill, current = self.current(db, name, allow_archived=True)
        if operation == "archive" and skill["archived"]:
            raise HarnessError("Skill is already archived")
        target_row = self.revision(db, target, name) if operation == "rollback" else None
        payload = {"owner": self.owner, "operation": operation, "name": name,
                   "current_revision": current["id"], "archived": skill["archived"],
                   "mutation": self.mutation_stamp(db, name),
                   "target_revision": target, "target_hash": target_row["body_hash"] if target_row else None}
        return {**payload, "review_token": digest(payload),
                "diff": "".join(unified_diff(current["body"].splitlines(True),
                                             target_row["body"].splitlines(True) if target_row else [],
                                             fromfile="current/SKILL.md", tofile=operation + "/SKILL.md")),
                "target_skill": target_row["body"] if target_row else None}

    def review_change(self, name, operation, target=None):
        if operation not in {"archive", "rollback"}:
            raise HarnessError("Unsupported change operation")
        with self.connection() as db:
            return self.change_preview(db, name, operation, target)

    def change(self, name, operation, review_token, reviewed_by, target=None):
        if operation not in {"archive", "rollback"}:
            raise HarnessError("Unsupported change operation")
        reviewer = text(reviewed_by, "reviewed_by", 100)
        with self.connection(write=True) as db:
            preview = self.change_preview(db, name, operation, target)
            self.verify_token(preview["review_token"], review_token)
            if operation == "archive":
                db.execute("UPDATE skills SET archived=1 WHERE name=?", (name,))
            else:
                db.execute("UPDATE skills SET current_revision=?,archived=0 WHERE name=?", (target, name))
            self.event(db, operation, {"name": name, "target_revision": target,
                                      "review_token": review_token, "reviewed_by": reviewer})
        return {"name": name, "operation": operation, "target_revision": target, "installed": False}

    def list_skills(self):
        with self.connection() as db:
            result = []
            for skill in db.execute("SELECT * FROM skills ORDER BY name").fetchall():
                revision = self.revision(db, skill["current_revision"], skill["name"])
                episode = json.loads(revision["episode"])
                result.append({**dict(skill), "scope": episode["scope"], "project": episode["project"],
                               "description": episode["description"]})
            return result

    def pending(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT id,status FROM proposals WHERE status='pending' ORDER BY rowid")]

    def recall(self, project, query="", limit=5):
        slug(project, "project")
        if query:
            text(query, "query", 1000)
        if type(limit) is not int or not 1 <= limit <= 20:
            raise HarnessError("Recall limit must be between 1 and 20")
        words = set(re.findall(r"[a-z0-9]+", query.lower()))
        with self.connection() as db:
            result = []
            for skill in db.execute("SELECT * FROM skills WHERE archived=0").fetchall():
                revision = self.revision(db, skill["current_revision"], skill["name"])
                e = json.loads(revision["episode"])
                if e["scope"] == "project" and e["project"] != project:
                    continue
                terms = set(re.findall(r"[a-z0-9]+", (e["description"] + " " + e["trigger"]).lower()))
                overlap = len(words & terms)
                if words and not overlap:
                    continue
                result.append({"name": e["name"], "revision": revision["id"], "scope": e["scope"],
                               "description": e["description"], "matched_terms": overlap,
                               "artifact": str(self.artifact_path(e["name"], revision["body_hash"]))})
            return sorted(result, key=lambda row: (-row["matched_terms"], row["name"]))[:limit]

    def record_use(self, name, project, result, note, expected_revision):
        slug(project, "project")
        if result not in {"success", "failure", "unknown"}:
            raise HarnessError("Outcome must be success, failure, or unknown")
        note = text(note, "outcome note", 1000)
        with self.connection(write=True) as db:
            skill, revision = self.current(db, name)
            if revision["id"] != expected_revision:
                raise HarnessError("Skill changed since use; do not attribute an outcome to a different revision")
            e = json.loads(revision["episode"])
            if e["scope"] == "project" and e["project"] != project:
                raise HarnessError("Project-scoped skill does not apply to this project")
            db.execute("INSERT INTO outcomes(revision,project,result,note,created) VALUES(?,?,?,?,?)",
                       (revision["id"], project, result, note, now()))
            self.event(db, "outcome", {"name": name, "revision": revision["id"], "project": project,
                                      "result": result, "note": note})
        return {"name": name, "revision": revision["id"], "result": result}

    def history(self, name):
        with self.connection() as db:
            self.current(db, name, allow_archived=True)
            return [{"revision": row["id"], "created": row["created"], "body_hash": row["body_hash"]}
                    for row in db.execute("SELECT * FROM revisions WHERE name=? ORDER BY id", (name,))]

    def metrics(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("""
                SELECT r.name, r.id AS revision, o.result, COUNT(*) AS reports
                FROM outcomes o JOIN revisions r ON o.revision=r.id
                GROUP BY r.name,r.id,o.result ORDER BY r.name,r.id,o.result
            """)]

    def audit(self):
        with self.connection() as db:
            previous = "0" * 64
            count = 0
            for row in db.execute("SELECT * FROM events ORDER BY seq"):
                record = json.loads(row["record"])
                if (not isinstance(record, dict) or row["seq"] != count + 1
                        or row["previous"] != previous or record.get("owner") != self.owner
                        or digest({"previous": previous, "record": record}) != row["hash"]):
                    raise HarnessError("Audit chain integrity check failed")
                if count == 0 and (record.get("action") != "initialized"
                                   or record.get("details") != {"owner": self.owner}):
                    raise HarnessError("Audit initialization record is missing or invalid")
                previous = row["hash"]
                count += 1
            if count == 0:
                raise HarnessError("Audit initialization record is missing")
            for row in db.execute("SELECT id FROM proposals").fetchall():
                self.proposal(db, row["id"])
            for row in db.execute("SELECT id FROM revisions").fetchall():
                self.revision(db, row["id"])
            for row in db.execute("SELECT * FROM skills").fetchall():
                self.revision(db, row["current_revision"], row["name"])
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise HarnessError("Store relationship integrity check failed")
            return {"ok": True, "events": count, "head": previous,
                    "note": "Local consistency check; no external anchor or authenticated reviewer identity."}
