# Publishing source safely

The intended destination is https://github.com/tempest1018/codex-autoharness.
Every upload requires direct approval of the exact outgoing commit(s). Previous
upload approval does not cover a later push. Do not force-push or modify remote
history without separate permission.

Program execution also requires explicit permission. Obtain permission for local
Git preparation and checks before running them. Preparing a local commit does not
authorize uploading it.

## Release inputs

The allowlist is maintained in `tools/check_publish.py`. It includes only reviewed
source, tests, generic documentation, and the synthetic episode. Stage explicit
paths from this list rather than the workspace or parent directory. Check the
repository root before staging. An intentionally added source file requires an
allowlist update and review.

Never include live episodes, conversation exports, user memories, real learned
skills, runtime stores, evidence from actual work, generated previews, test-output
directories, environment files, browser profiles, credentials, private keys, local
configuration, or machine inventory. Keep fixture data explicitly synthetic.

`.gitignore` is defense in depth. It does not remove already tracked files, inspect
commit history, or prove that allowed source files are free of sensitive data.

## Before requesting upload approval

1. Inspect the remote without changing its content. Preserve any existing work;
   reconcile an existing initial README or license without overwriting it blindly.
2. Review the allowlisted working files and staged diff. Run the publish checker
   against the index. It checks staged blob content, not merely working copies.
   Run the full synthetic suite with `python -I -B tools/run_tests.py --suite all`.
   Require a successful report with zero skipped tests before an upload to main.
   Native Windows link tests may require a separately approved elevated test
   process; do not replace real filesystem tests with mocks to satisfy this gate.
   Keep local test reports out of the outgoing tree.
3. Use the public GitHub account name and GitHub no-reply email for author and
   committer metadata. Do not change global Git identity. Disable unreviewed Git
   hooks and signing for this preparation so unrelated programs cannot run.
4. Review the exact outgoing commit trees and metadata, including any earlier
   commits that a first push would upload. Run the publish checker for each new
   commit. An index-only scan cannot establish that history is clean.
5. Report the destination, branch, commit hashes, included files, excluded runtime
   content, tests, and scan results. Ask for explicit approval for that upload.
6. After approval, verify the outgoing commit is unchanged, push only the approved
   ref, and verify the remote hash. Stop on unexpected history or content changes.

## Checker commands

These examples require execution permission. The checker calls local Git for
object reads; it does not install software, invoke hooks, or perform network calls.

```powershell
python tools/check_publish.py --index
python tools/check_publish.py --revision FULL_COMMIT_HASH
```

The checker rejects files outside the allowlist, links/submodules, conflict stages,
unexpected binary or oversized content, common credential formats, profile paths,
private-network addresses, and non-public email addresses. It reports filenames
and categories rather than matched secret values. A narrowly identified synthetic
credential string in the negative tests is permitted; real credential patterns
remain blocked there.

Automated detection is heuristic. Review diffs and commit metadata as well; neither
ignore rules nor a passing scanner is a guarantee that no personal data exists.
The checker is not an upload command or a server-enforced gate.
