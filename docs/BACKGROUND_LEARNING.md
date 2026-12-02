# User-controlled background proposal collection (0.3.0)

This is an optional, local Windows desktop feature. The term "learning" means
retaining structured development lessons for later review. There is no model
training or automatic extraction from conversations.

## Mandatory user controls

1. Opening the control window leaves collection **OFF**. Installation, chat
   permission, command-line arguments, and prior sessions never turn it on.
2. The human user reviews the exact local store, inbox, project, time limit and
   file-attempt budget. They check the agreement, type `ENABLE BACKGROUND LEARNING`,
   and press the user approval button themselves.
3. A fresh Windows Hello verification request must return `Verified`. Cancellation,
   errors, unavailable hardware/configuration and timeouts leave collection OFF.
   The application never receives or stores the PIN or biometric data.
4. A one-use, short-lived in-process grant binds that verification to the displayed
   scope and private-store identity. No approval file or ON preference is saved.
5. An always-on-top ACTIVE notice is rendered before the worker starts. It shows
   the countdown and counts. The window must remain on one monitor, visible and
   unminimized on the unlocked default desktop. There is no tray-only mode.
6. STOP, close, expiry, exhausted budget, lost window visibility, missing GUI
   heartbeat, and safety-check failures stop collection. Every later session needs
   new user approval and fresh OS verification. Restart is always OFF.

Agents must not click, type, authenticate, forge a grant, or modify checks to enable
this feature for the user. They may open the OFF controls only under explicit
permission to execute the program. Generated lessons cannot grant that permission.

The Windows desktop interop API requires Windows 11 build 22000+. The supported
launcher also requires a non-elevated user process and Tkinter. The manual CLI
continues to work separately on its documented Python versions. There is no
background fallback for Linux, macOS, ARM64 Spark deployment, a locked/noninteractive
desktop, missing Tkinter, or an unavailable Windows Hello verifier.

## What the worker does

The store and inbox must already exist in separate, non-nested private local
directories outside protected agent/configuration locations. Background mode
uses printable scope paths of at most 240 characters to keep approval text clear;
control characters, bidi formatting and line separators are refused. It
never initializes a store. Consent includes the store's owner identifier; replacing
that identity prevents retention under the old consent.

While approved, one worker checks the selected inbox approximately twice per
second. Only top-level `.json` entries are considered. It does not descend into
subdirectories or open evidence-source labels. Each filename gets at most one
attempt per session; write a complete file before enabling, or atomically rename
a completed file into the inbox. Correcting an attempted filename requires fresh
approval or a new filename within the remaining approved budget.

Each episode must pass the normal strict schema, 64 KiB limit, duplicate-key,
secret-pattern and instruction checks. Only `scope: project` and the exact approved
project are accepted. Windows handles hold the selected directory ancestry against
rename/deletion, and the episode against writing/replacement while it is read.
Reparse points, symbolic links, hardlinks and nonregular inputs are refused.
Each scan is bounded at 1000 entries and the session has at most 100 file attempts.

Valid episodes become **pending proposals only** in the selected library. Existing
active skills are never updated by the worker. Original input files are never
moved or deleted. Invalid inputs are not copied into error logs; the window reports
counts without displaying source contents. Pending payloads and the normal local
audit events remain in the selected store, so that store must remain private.

Human review is still necessary: valid JSON and heuristic checks cannot establish
that a lesson is true, safe, useful or free of every sensitive detail. The existing
per-lesson exact-content review/approval workflow remains mandatory before
activation. Manual CLI approval receipts are not OS-authenticated identities.

## Revocation and notifications

The GUI checks about every 250 ms; the worker checks between operations and before
reading and committing. A heartbeat older than 1.5 seconds refuses further work.
There is no detached service or scheduled task. A process crash terminates its
worker, and a later launch has no consent to resume.

The final SQLite commit runs under a consent/notification guard. Revocation before
that check rolls back both the proposal and its audit event. A commit already
inside that short guarded section may finish as STOP is pressed. The window shows
STOPPING until the worker exits; it confirms OFF only after it has stopped.
Files already read while approved cannot be "unread". A completed pending proposal
is retained for later manual review/rejection. There is no promise of instantaneous
OS scheduling or instantaneous rollback of an already completed transaction.

The application requires its ACTIVE notice; an unavailable notification means no
continued collection. It cannot prove that a human saw or understood a visible
notice, nor control overlays or a compromised desktop. This is not a substitute
for an OS security boundary.

## Security scope and test limits

The supported application has no programmatic enable command, persisted consent,
auto-resume, hook, network transmission, LLM call, or execution of episode advice.
It cannot auto-approve lessons, install skills, modify Codex settings, or deploy to
other machines. Normal CLI commands remain explicit manual operations.

These controls assume an unmodified application, trusted local account/OS, private
directories and an uncompromised Windows verifier. Python internals, source files,
local hashes and SQLite records are not tamper-proof against their owner, malware,
an administrator, or an agent supplied with authentication credentials. Internal
test mocks are not a supported production activation mechanism. There is no claim
of absolute human-only enforcement against arbitrary code execution as the same
account. Do not delegate the user's authentication or activation UI to an agent.

Synthetic tests cover consent refusal, one-use scope binding, timeout/cancel,
notification loss, revocation rollback, bounds, paths, real Windows links and
locks, pending-only retention, and the existing manual build's regressions.
The native Windows activation factory is probed without asking for authentication.
Actual successful Windows Hello PIN/biometric interaction is **not exercised by
automated tests**; positive authentication results are mocked internally. A human
desktop acceptance trial is still needed to establish that interaction on a
particular machine. No live learning session is enabled during release tests.

The three-clean-pass rule and its numbered findings are recorded in
[SECURITY_REVIEW.md](../SECURITY_REVIEW.md). These are assistant source reviews and
synthetic regressions, not an independent penetration test or security guarantee.

## API references

- [Microsoft desktop user-verification interop](https://learn.microsoft.com/en-us/windows/win32/api/userconsentverifierinterop/nf-userconsentverifierinterop-iuserconsentverifierinterop-requestverificationforwindowasync)
- [Microsoft UserConsentVerifier interface](https://learn.microsoft.com/en-us/windows/win32/api/userconsentverifierinterop/nn-userconsentverifierinterop-iuserconsentverifierinterop)
- [Microsoft generated enum definitions](https://github.com/microsoft/windows-rs/blob/master/crates/libs/windows/src/Windows/Security/Credentials/UI/mod.rs)
