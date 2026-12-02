# Manual controller workflow

The installed skill contains `scripts/harness.py` and its own Python runtime
modules. Invoke it with maintained, security-patched Python (3.13+ on Windows,
3.11+ elsewhere), using `-I -B` so it does not load modules from
the current project or user site-packages. No package installation is required.

Resolve `SKILL_FOLDER` from this skill's actual location; do not guess a profile
path. `PRIVATE_STORE` is an exact user-approved private path outside `.codex`,
`.agents`, `.claude`, and memory directories. It is not the skill installation
directory. In PowerShell quote both paths and use `&` for an executable path.

Every command below needs execution permission. Initialization and changes also
need approval for their destination or exact content. The launcher requires an
explicit `--store` and verifies the bundle manifest before loading its runtime.

```text
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE init
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE propose APPROVED_SUMMARY.json
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE review PROPOSAL_ID
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE approve PROPOSAL_ID --review-token EXACT_TOKEN --reviewed-by APPROVED_LABEL
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE recall --project PROJECT_ID --query QUERY
```

For an update, keep the managed name and pass `--update` to `propose`. Review the
returned skill, episode, base revision, overlap suggestions, and diff. Stop on a
stale review or integrity error. Do not repair a changed bundle or missing database
automatically; explain the error and propose restoration from approved content.

Episode JSON schema (all fields required):

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer `1` |
| `name` | Lowercase hyphenated managed name beginning `ca-` |
| `description` | Specific discovery description, at most 300 characters |
| `scope` | `project`, or explicitly approved `portable` |
| `project` | Stable lowercase hyphenated project identifier |
| `problem` | What failed or needed a repeatable method |
| `trigger` | Conditions under which this procedure applies |
| `steps` | Nonempty array of single-line procedural strings |
| `verification` | Object with `status: passed` and a nonempty `checks` array |
| `limitations` | Nonempty array of exceptions and practical limits |
| `evidence` | Nonempty array of objects with `source` and `observation` strings |

Input must be UTF-8 JSON under 64 KiB. Do not include secrets or raw transcripts.
Source values are labels, not files to open. Evidence is author-reported and must
be evaluated before promotion. Heuristic input checks cannot certify privacy.

Additional operations, after suitable approval:

```text
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE history MANAGED_NAME
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE review-archive MANAGED_NAME
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE archive MANAGED_NAME --review-token EXACT_TOKEN --reviewed-by APPROVED_LABEL
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE review-rollback MANAGED_NAME --revision REVISION_ID
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE rollback MANAGED_NAME --revision REVISION_ID --review-token EXACT_TOKEN --reviewed-by APPROVED_LABEL
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE record-use MANAGED_NAME --revision REVISION_ID --project PROJECT_ID --result unknown --note APPROVED_OBSERVATION
python -I -B SKILL_FOLDER/scripts/harness.py --store PRIVATE_STORE audit
```

The bundle manifest detects content drift; it is not a digital signature or a
sandbox. Installing the controller does not automatically load or execute learned
skills. A meaningful live-session trial requires separate authorization for its
summary, store writes, and commands.

## Optional background controls (source release 0.3.0)

`background-control --inbox APPROVED_INBOX --project PROJECT_ID --minutes 15 --budget 20`
opens OFF controls for the explicit `--store`. It requires Windows 11, Tkinter,
a normal user desktop and Windows Hello. Only the human user may enable a session
through that window and OS verification. Agents must never operate the activation
UI or verifier on the user's behalf. Every session needs fresh approval and a
visible ACTIVE notice; no ON state persists. STOP or loss of notification ends it.

This only creates pending proposals from structured JSON summaries for the selected
project. It does not read conversations, infer lessons, train a model, activate
lessons, install software, or authorize execution. Individual proposals still need
the normal user review. Read the repository's README and background feature guide
before proposing use; real Windows Hello success requires human acceptance testing.
