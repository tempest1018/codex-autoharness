"""Run directly with python -m codex_autoharness; installation is unnecessary."""

import argparse
import json
import os
import sqlite3
import sys

from . import __version__
from .store import Store
from .validation import HarnessError, read_episode


def parser():
    root = argparse.ArgumentParser(description="Review-gated Codex learning lab. No hooks, models, or installation.")
    root.add_argument("--version", action="version", version=__version__)
    root.add_argument("--store", default=".harness-lab", help="Dedicated isolated store (default: .harness-lab)")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Initialize a new or empty lab directory")
    propose = commands.add_parser("propose", help="Render a supplied episode into a pending skill")
    propose.add_argument("episode")
    propose.add_argument("--update", action="store_true", help="Explicitly revise an existing managed skill")
    commands.add_parser("pending", help="List pending proposals")
    review = commands.add_parser("review", help="Show the exact content, evidence, diff, and review token")
    review.add_argument("proposal")
    approve = commands.add_parser("approve", help="Activate reviewed content inside this lab only")
    approve.add_argument("proposal")
    approve.add_argument("--review-token", required=True)
    approve.add_argument("--reviewed-by", required=True)
    reject = commands.add_parser("reject", help="Reject a pending proposal")
    reject.add_argument("proposal")
    reject.add_argument("--reason", required=True)
    commands.add_parser("list", help="List the managed library, including archived skills")
    history = commands.add_parser("history", help="List retained revisions")
    history.add_argument("name")
    recall = commands.add_parser("recall", help="List applicable active skills without invoking them")
    recall.add_argument("--project", required=True)
    recall.add_argument("--query", default="")
    recall.add_argument("--limit", type=int, default=5)
    for operation in ("archive", "rollback"):
        for preview in (True, False):
            name = "review-" + operation if preview else operation
            command = commands.add_parser(name, help=f"{'Preview' if preview else 'Apply reviewed'} {operation} in this lab")
            command.add_argument("name")
            if operation == "rollback":
                command.add_argument("--revision", type=int, required=True)
            if not preview:
                command.add_argument("--review-token", required=True)
                command.add_argument("--reviewed-by", required=True)
    outcome = commands.add_parser("record-use", help="Record an author-reported outcome for an exact revision")
    outcome.add_argument("name")
    outcome.add_argument("--revision", type=int, required=True)
    outcome.add_argument("--project", required=True)
    outcome.add_argument("--result", choices=("success", "failure", "unknown"), required=True)
    outcome.add_argument("--note", required=True)
    commands.add_parser("metrics", help="Report outcomes by revision; no inferred quality score")
    commands.add_parser("audit", help="Check audit hashes, revision content, and artifact consistency")
    background = commands.add_parser("background-control", help="Open OFF user controls; never enable from the command line")
    background.add_argument("--inbox", required=True)
    background.add_argument("--project", required=True)
    background.add_argument("--minutes", type=int, default=15)
    background.add_argument("--budget", type=int, default=20)
    return root


def dispatch(args):
    if args.command == "background-control":
        from .background import Scope
        from .background_ui import launch
        return launch(Scope(args.store, args.inbox, args.project, args.minutes, args.budget))
    if args.command == "init":
        store = Store.initialize(args.store)
        return {"store": str(store.root), "initialized": True, "installed": False}
    store = Store(args.store)
    if args.command == "propose":
        return store.propose(read_episode(args.episode), update=args.update)
    if args.command == "pending":
        return store.pending()
    if args.command == "review":
        return store.review(args.proposal)
    if args.command == "approve":
        return store.approve(args.proposal, args.review_token, args.reviewed_by)
    if args.command == "reject":
        return store.reject(args.proposal, args.reason)
    if args.command == "list":
        return store.list_skills()
    if args.command == "history":
        return store.history(args.name)
    if args.command == "recall":
        return store.recall(args.project, args.query, args.limit)
    if args.command in {"review-archive", "review-rollback", "archive", "rollback"}:
        operation = args.command.removeprefix("review-")
        target = getattr(args, "revision", None)
        if args.command.startswith("review-"):
            return store.review_change(args.name, operation, target)
        return store.change(args.name, operation, args.review_token, args.reviewed_by, target)
    if args.command == "record-use":
        return store.record_use(args.name, args.project, args.result, args.note, args.revision)
    if args.command == "metrics":
        return store.metrics()
    if args.command == "audit":
        return store.audit()
    raise HarnessError("Unsupported command")


def main(argv=None):
    minimum = (3, 13) if os.name == "nt" else (3, 11)
    if sys.version_info < minimum:
        print(json.dumps({"ok": False, "error": "Use maintained Python 3.13+ on Windows or 3.11+ on other platforms"}))
        return 2
    args = parser().parse_args(argv)
    try:
        result = dispatch(args)
    except HarnessError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        # Do not echo source data, credentials, SQL, or exception payloads.
        print(json.dumps({"ok": False, "error": f"Operation failed ({type(exc).__name__}); check store integrity and file access"}))
        return 2
    print(json.dumps({"ok": True, "result": result}, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
