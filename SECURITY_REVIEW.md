# Numbered security review

Review date: 2026-12-01. These are source reviews with synthetic adversarial tests,
not an independent penetration test or a guarantee that every flaw is absent.

One run covers review of the CLI, store, input validation, controller bundle,
build/test/publishing tools, and verification. A fix resets the clean-run streak.
Run numbers never reset. The process must stop and report before starting run 8.
Three consecutive clean runs after the latest fix are required before publication
or updating the installed controller.

## Run 1: findings and corrections

- **Review replay:** old archive tokens and pending updates could become usable
  after a skill returned to an earlier state. Reviews now bind to the latest
  activation/archive/rollback event as well as content and revision.
- **Elevated report output:** the test runner guarded parent directories but
  could truncate a hardlinked or symlinked report file. All output components and
  filenames are checked, and output uses exclusive temporary files and atomic
  replacement. Zero-test validation cannot report success.
- **Path aliases:** trailing dots/spaces and canonical Windows aliases could
  evade lexical protected-directory checks. Noncanonical components, network or
  device path forms, and resolved protected locations are rejected.
- **Special files and budgets:** episode input could open a non-regular file,
  and direct API calls could exceed the CLI's input budget. Regular-file and
  equivalent size checks now apply. Marker, artifact, and bundle inputs are bounded.
- **Runtime support:** the old Python 3.10 baseline is end-of-life. The CLI,
  controller, and release runner now require a maintained runtime (Python 3.13+
  on Windows, 3.11+ elsewhere).
  Validation uses an already-installed maintained interpreter, with no PATH changes.
- **Malformed manifests:** controller manifests reject duplicate keys, malformed
  shapes/digests, and excessive nesting with a generic failure before runtime loading.

Legacy pending proposals must be recreated and reviewed. Historical records and
the store schema are preserved; no automatic destructive migration is performed.

## Run record

| Run | Review result | Clean streak | Full-suite verification |
| --- | --- | --- | --- |
| 1 | Findings fixed; 75 non-elevated tests passed | 0 | Fixes reverified in the final full-suite batch |
| 2 | Private-directory creation hardened; targeted tests passed | 0 | Fixes reverified in the final full-suite batch |
| 3 | No additional findings: permission/filesystem review and full cross-check | 1 | 82 passed; zero failures, errors, or skips |
| 4 | No additional findings: transition/parsing/storage review and full cross-check | 2 | 82 passed; zero failures, errors, or skips |
| 5 | No additional findings: packaging/privacy/runtime review and full cross-check | 3 | 82 passed; zero failures, errors, or skips |

Run 2 identified that default directory permissions could expose a new library
under a shared parent. Initialization now requires a new path and requests mode
`0o700`. Windows requires Python 3.13+ so that this mode applies a private DACL.
Existing stores are not silently relocated or repermissioned. The final full-suite
batch rechecks the fixes from both finding runs before promotion.

The three full-suite invocations ran in one approved, finite elevated Windows
batch using Python 3.15.2. They verified the same executable/source snapshot:
`8ecb3b9a28b56d15eabc096de8eac6a55e00c65c5a65cc8e24c63b97a4f0f690`.
This results document is excluded from that snapshot because it is completed
after verification. Test logs and private machine paths are not published.
The reviews were performed by the same coding assistant using different review
focuses; they were not independent external audits. No run 8 was started.

## Threat model and remaining limits

The store and controller run as the current account. They are not an OS sandbox.
Use trusted, private local directories and do not allow another process to replace
path components during an operation. Link checks do not promise immunity to every
adversarial filesystem race. The test suite uses synthetic fixtures only.

The bundle inventory and local audit chain detect drift and some accidental
changes. They are not signatures, authenticated reviewer identities, or external
audit anchors. Someone who controls those files can rewrite them. A review token
is a content/state receipt, not proof of human consent. The agent must obtain the
user's explicit approval and execution permission.

Secret and instruction-override detection is heuristic. Human review is required
before retaining a real lesson. Model compliance has not been established by the
deterministic tests. No automatic chat collection, network capture, background
reflection, or autonomous installation is enabled.

Use the latest security-patched release of a maintained Python branch. See the
[Python support status](https://devguide.python.org/versions/) and
[official Windows releases](https://www.python.org/downloads/windows/).
