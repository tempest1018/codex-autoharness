# Codex AutoHarness prototype

A review-gated learning lab for reusable Codex skills. It accepts a structured
summary, renders a proposed skill, shows its evidence and diff, and activates only
the reviewed content in a dedicated **lab store**. It never installs that skill
into Codex. This is an independent prototype inspired by AutoHarness's separation
of proposal and promotion; no upstream code has been copied.

**Status: 0.3.0 source release.** Includes an optional Windows 11 desktop control
for automatic background **pending-proposal collection**, disabled by default.
Only the user can enable a session through its scope confirmation and Windows
Hello prompt. A persistent ACTIVE window is mandatory. No installed copy is
automatically updated. This feature is experimental: real successful Hello
authentication requires an interactive user acceptance trial and has not been
claimed by the automated tests. See [the full feature guide](docs/BACKGROUND_LEARNING.md).

Windows execution is covered by local tests; Linux and
ARM64 compatibility is a design target, not a deployment or test claim.

## What learning means in this version

An agent or human writes an episode JSON containing the lesson, applicability,
procedure, verification, limits, and supporting observations. The program validates
that input and deterministically renders a skill. It does **not** invent lessons,
call an AI model, train weights, inspect conversations, or verify the supplied
observations. Reflection quality depends on the supplied summary and human review.

The core uses a currently maintained Python release (3.13+ on Windows, 3.11+ elsewhere) at its latest security
patch level and its standard library. Python 3.10 is unsupported and the CLI
refuses it. No Python package installation is
needed. No network requests, subprocess launches, hook registration, Codex config
changes, live memory access, or remote-host connections are implemented.

## Optional user-controlled background learning

The strict rules are: **OFF by default; only the user may turn it on; approval
is required for every session; the user must be notified whenever it is active.**
The control window starts OFF. To enable, the user must review the displayed
store, inbox, project, duration and budget, check the agreement, type the displayed
confirmation phrase, and personally complete Windows Hello verification. Agents
must never perform those activation steps, enter a PIN, or bypass the checks.
There is no CLI enable switch, saved ON setting, startup task, or headless mode.

| It can | It cannot |
| --- | --- |
| Collect top-level JSON episode summaries from one selected inbox while approved | Read Codex chats, raw logs, memories, credentials, or arbitrary projects |
| Validate and render matching project episodes into pending proposals | Infer lessons from conversations, call models, or train weights |
| Show a persistent ACTIVE window, countdown and attempt/proposal counts | Run silently, resume after restart, or enable itself |
| Stop on revocation, expiry, budget, hidden/minimized/off-screen window, lock, or notification failure | Activate lessons, update existing skills, install software, or run episode instructions |
| Retain proposals locally for later individual review | Upload collected data or deploy to Spark agents |

Windows 11 build 22000+, a maintained Python 3.13+ with Tkinter, a configured
Windows Hello verifier, and a normal user desktop are required. Unavailable
verification or notifications refuse activation. Other platforms retain the
manual CLI only. Sessions default to 15 minutes / 20 file attempts and are capped
at 60 minutes / 100 attempts. Restart always returns to OFF.

After explicit permission to execute, this opens OFF controls for an existing
private store and a separate existing inbox; it does **not** enable collection:

```powershell
python -m codex_autoharness --store PRIVATE_STORE background-control --inbox APPROVED_INBOX --project PROJECT_ID --minutes 15 --budget 20
```

The typed phrase alone is insufficient: only a fresh successful OS verification
can start the supported activation path. These are controls for the unmodified
application under a trusted OS/account, not an isolation boundary against malware,
an administrator, source modifications, a compromised verifier, or an agent given
the user's authentication credentials. No software can guarantee that a human
actually noticed a displayed notification. The [feature guide](docs/BACKGROUND_LEARNING.md)
explains revocation timing, data handling, and verification limits.

## Permission boundary

Every invocation is a program execution. Obtain the user's explicit permission
before running any command below, even if a generated skill suggests it.
Authorization must cover the operation and its data sources.

`approve` records an explicit receipt for an exact proposal hash. It does not
authenticate a human: any caller who can execute it and supply a token can submit
that receipt. The agent remains responsible for obtaining direct user approval.
Archive and rollback have separate content-bound review tokens. These receipts
are not permission to install, execute generated instructions, or access live data.
Review tokens also bind to the latest skill transition, so a return to an older
revision does not revive a prior approval. Pending proposals from older builds
must be recreated and reviewed; retained historical records remain readable.

## Run from source

Work from this `codex-autoharness` folder. These commands illustrate the workflow;
they are not an instruction to execute it without permission.

```powershell
python -m codex_autoharness --store .harness-lab init
python -m codex_autoharness --store .harness-lab propose examples/synthetic-episode.json
python -m codex_autoharness --store .harness-lab review PROPOSAL_ID
```

Read the full `skill`, `episode`, `similar`, `diff`, and `review_notes` fields.
Check that the trigger is specific, the procedure is supported, exceptions are
preserved, and no private data or untrusted instructions have slipped through.
Only after direct approval of that content:

```powershell
python -m codex_autoharness --store .harness-lab approve PROPOSAL_ID --review-token TOKEN_FROM_REVIEW --reviewed-by USER_LABEL
python -m codex_autoharness --store .harness-lab recall --project synthetic-build --query "ARM64 wheel"
python -m codex_autoharness --store .harness-lab list
python -m codex_autoharness --store .harness-lab audit
```

Active skills live in immutable content-addressed artifact directories inside the
lab. The SQLite registry selects the active revision. `recall` prints paths and
descriptions; it neither invokes skills nor injects context into Codex. Do not use
the lab itself as an agent skills discovery directory.

## Input format

See [the synthetic episode](examples/synthetic-episode.json) for the complete
schema. Every field is required, unknown fields and duplicate JSON keys are
rejected, and input is limited to 64 KiB. Skill names must start with `ca-`.

- `scope: project` limits recall to the named `project` identifier.
- `scope: portable` permits recall in other projects. This is a deliberate
  reviewable scope choice, not automatic promotion from a single success.
- `verification.status` must be `passed`, with checks and evidence attached. This
  is an author claim, not a test the tool has independently run.
- Supply only an approved summary. Evidence source strings are labels: the tool
  never fetches their paths or URLs.

Credential-like content, hidden formatting characters, and some permission
override phrases are rejected before persistence. Errors do not echo that input.
These checks are heuristic: they cannot certify secrecy or prevent all prompt
injection. Review the input yourself before submitting it. No generated executable
support files are accepted by this schema.

## Updates, rollback, and retirement

`propose episode.json --update` explicitly targets the managed skill named in the
episode. Review includes the previous revision and diff. If another approval,
archive, or rollback changes the base, a stale proposal cannot be activated.
Exact duplicate active lessons are blocked; trigger-string similarity only
suggests potential overlap. It does not detect semantic contradiction. Merges
must be expressed as reviewed updates followed by separately reviewed archives.

```powershell
python -m codex_autoharness history ca-check-arm64-wheels
python -m codex_autoharness review-rollback ca-check-arm64-wheels --revision 1
python -m codex_autoharness rollback ca-check-arm64-wheels --revision 1 --review-token TOKEN --reviewed-by USER_LABEL
python -m codex_autoharness review-archive ca-check-arm64-wheels
python -m codex_autoharness archive ca-check-arm64-wheels --review-token TOKEN --reviewed-by USER_LABEL
```

Archived skills are excluded from recall. Their revisions and evidence remain;
a reviewed rollback also restores an archived skill. There is no automatic pruning
or deletion. Unmanaged skills are not imported or modified.

## Report outcomes

```powershell
python -m codex_autoharness record-use ca-check-arm64-wheels --revision 1 --project synthetic-build --result success --note "Synthetic fixture outcome"
python -m codex_autoharness metrics
```

Outcomes attach to an exact revision and are author-reported success, failure, or
unknown. No quality or improvement score is inferred. `recall` does not increment
use counters: listing a skill is not evidence that it was followed.

## Storage and recovery

Initialization requires a new directory, creates it with owner-only access, and
creates an ownership marker. Existing empty directories are not adopted because
their permissions are unknown. Windows requires Python 3.13+ for private-directory
ACL creation. Existing stores must remain in trusted private directories.
Known agent/credential/memory directories, symlinks, hardlinked files, alternate
stream-style paths, and Windows reparse points are rejected for store paths.
Existing artifacts are never intentionally overwritten. An existing store's missing
database is not silently recreated. Ordinary reads open SQLite in read-only mode.
SQLite transactions serialize writers, keeping review status, registry updates,
and audit events consistent. Artifact files are written before the registry commit;
a crash may leave an unreferenced artifact, which cannot become active by itself.

`audit` checks the event hash chain, proposal hashes, revision content, artifacts,
and database references. This catches some accidental changes; it is not a
tamper-proof audit against someone who controls the files. Missing initialization
records and internal sequence gaps are rejected, but trailing event removal cannot
be conclusively detected without an external anchor. It has no external
anchor, signature, or OS sandbox. Use a local disk and a trusted account. Do not
run against hostile paths that another process can change during an operation.
Back up the whole closed store directory to retain history and receipts.
Store and input paths reject trailing dots/spaces, device or network path forms,
and canonical aliases that enter protected directories. Inputs must be regular
files; both file input and direct API proposals obey the same size budget.

## Validation

```powershell
python -m unittest discover -s tests -v
python -I -B tools/run_tests.py --suite links
```

Tests use temporary stores, synthetic evidence, and no model or network. They cover
approval binding, stale reviews, scope, outcomes, rollback/archive, ownership,
artifact changes, storage failure, duplicates, and command-line behavior.

The real-link tests require permission to create filesystem symlinks. A link-creation
error fails the test instead of skipping it. On Windows, a process without the
necessary symlink privilege must use a separately approved elevated test process.
The suite also exercises actual Windows directory junctions. The dedicated runner
stores its report under the ignored `.test-output/` directory and treats any skip
as a failed validation gate. It does not elevate itself or change Windows settings.
It checks report filenames as well as parent directories and publishes reports by
atomic replacement instead of opening existing output targets for truncation.

See [SECURITY_REVIEW.md](SECURITY_REVIEW.md) for the numbered review record and
the limits of the security checks.

## Prepare the manual Codex controller

After permission to execute the builder, create a self-contained review candidate:

```powershell
python tools/build_codex_skill.py --output .test-output/skill-candidate/codex-autoharness
```

The builder refuses an existing destination and does not install anything. It
copies only the controller instructions, UI metadata, launcher, and seven runtime
modules into a twelve-file bundle, including its SHA-256 inventory manifest. No
store, summary, transcript, examples, private paths, or local configuration are
included. Rebuilding the same sources produces the same bundle identity.

The installed controller would be invoked as `$codex-autoharness`. Its launcher
requires an explicit private `--store` and verifies the complete bundle before
loading the runtime. It uses only the bundled standard-library-based code. Tests
exercise a copied bundle from an unrelated directory, process-to-process proposal
and approval, competing approvals, and refusal of modified or injected code.

Copying a reviewed candidate into a Codex user-skill directory is a separate
installation action requiring direct approval. Initializing any persistent library
also requires approval for that exact location. The controller helps prepare and
recall lessons on demand; it does not install individual learned skills into
Codex discovery or grant permission to execute their procedures. The manifest
detects drift, not malicious replacement by someone who can rewrite the bundle.

## Later integration stages (not implemented or enabled)

1. Approved Codex lifecycle adapters with version-tested payload handling.
2. A separately approved model reflection process with usage limits and recursion
   protection. Hook availability alone is not proof that a desktop integration works.
3. Reviewed export/install packages and controlled distribution to remote hosts.

Codex transcript formats are not a stable hook interface, so a future adapter must
handle supported versions explicitly and stop safely on unknown inputs. Existing
Codex memories remain outside this prototype's ownership.

## Publishing

See [PUBLISHING.md](PUBLISHING.md) for the source allowlist, sensitive-data checks,
commit metadata review, and required approval before every upload.

References: [AutoHarness](https://github.com/tigerless-labs/autoharness),
[Codex hooks](https://learn.chatgpt.com/docs/hooks),
[Codex skills](https://learn.chatgpt.com/docs/build-skills),
[Codex memories](https://learn.chatgpt.com/docs/customization/memories).
