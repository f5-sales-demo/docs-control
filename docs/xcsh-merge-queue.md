# xcsh merge queue pilot

The queue applies to `f5-sales-demo/xcsh` on `main`. It merges one PR at a time
using squash, runs one candidate build at a time, and gives the required checks
30 minutes to finish. GitHub revalidates each candidate against the current
base. The single-PR squash preserves the version bump commit subject used by
the tag workflow.

## Add a pull request

Use an Ubuntu checkout that has `scripts/merge-preflight.ts`. Wait for the required
PR checks and use the reviewed SHA as `head`. The lookup below is for a PR whose
latest head you have verified.

```sh
repo=f5-sales-demo/xcsh
pr=123
head=$(gh pr view --repo "$repo" "$pr" --json headRefOid --jq .headRefOid)
base=$(gh api "repos/$repo/branches/main" --jq .commit.sha)
git fetch --no-tags origin refs/heads/main "refs/pull/$pr/head"
bun scripts/merge-preflight.ts --head "$head" --base "$base"
bash scripts/submit-merge-preflight.sh "$pr" "$base" "$head"
```

Run preflight for every xcsh-authored PR. Source and test changes can both
invalidate the checked-in audit. If it fails, incorporate the reported base in
the PR branch and regenerate the audit with
`bun packages/coding-agent/scripts/audit-tui-source-boundaries.ts`. Commit the
evidence, wait for checks on the new head, and validate the new pair. The
submission script re-reads the live base and head before
`gh pr merge --match-head-commit`. Repeat validation if either SHA changes.
Resolve genuine conflicts on the feature branch.

The general **Auto-Merge** workflow is currently disabled. Use the Ubuntu
procedure to submit reviewed PRs. The API-spec and Console catalog producers
submit generated PRs through preflight. When the general workflow is enabled,
it applies the same check to trusted same-repository PRs and accepts a dispatch
on main with the PR number.

GitHub locks a queued PR head. To change it, dequeue it, push the update, wait
for checks, and validate the new pair.

If GitHub still blocks the push after the PR has left the queue, close the PR,
push the update, and reopen the same PR before enqueueing its new head.

The required checks on the synthetic SHA are `Check linked issues`,
`lint / Lint Code Base`, and `lint / Shell Unit Tests`. Check their runs when a
PR leaves the queue. Full CI and Container runs are advisory for the pilot.
Full CI runs on the PR revision and includes all-target/all-feature Clippy in
the native Rust job. The synthetic queue revision runs the required lint and
shell checks, including the source-matched Linux startup replay.

The release producer waits up to 30 minutes for required PR checks and an
empty queue. It verifies the authenticated bump's sole parent against live
main and submits the exact head. The synthetic check also verifies the parent
and tree. If main moves, use the release preparation and reconciliation for
current main to regenerate the bump.

## Triage a failure

Record the run URL and ID, attempt, event, exact head SHA, job, and failed step.
For a merge group, include the PR number and the synthetic head and base SHAs.
Query the exact attempt before reading the failed step.

```sh
gh api "repos/$repo/actions/runs/$run/attempts/$attempt"   --jq '{event,head_sha,run_attempt,conclusion,html_url}'
gh run view "$run" --repo "$repo" --attempt "$attempt" --json jobs
gh run view "$run" --repo "$repo" --attempt "$attempt" --log-failed
```

Repair deterministic failures at their inputs and validate the new SHA.
Rerun an unchanged SHA only when the failed step identifies a transient
failure, such as an HTTP 502 from the release asset service. For missing
GitHub or npm publications on an existing tag, use exact-tag release
reconciliation and record the original release SHA and any separate verifier
SHA. For a missing tag, use **Tag on version bump** with the verified bump
commit SHA.

## Activate and verify

1. Rehearse on an exact disposable branch in xcsh before activating the rule on
   `main`. Record the PRs, base and head SHAs, and Actions runs in the pilot
   issue. Verify that the managed caller and pinned reusable workflow are live
   on `main`.
2. Apply the `xcsh` settings in
   [repo-settings.json](../.github/config/repo-settings.json). Scope the rule
   to `refs/heads/main`, require a pull request, use the three required check
   names from GitHub Actions, and leave the bypass list empty.
3. Verify the active rule through `GET /repos/f5-sales-demo/xcsh/rules/branches/main`.
   Set classic required status checks to `strict: false`, preserving their
   contexts and app bindings. The settings reconciler makes this transition
   only while the configured exact-branch rule and its checks are active.
4. For the first ten eligible merges, record the PR head and merge SHA, any
   branch update, queue entry time and merge time, canceled jobs, and required
   check failures. Use the PR timeline and workflow runs for the synthetic SHA.
   Track manual runs separately from push and PR runs.

## Roll back

If a required check fails to report or release validation fails, dequeue all
pending PRs. Restore `strict: true` in classic protection and disable the
queue rule. Verify the strict setting and effective branch rules after both
operations. Keep the recorded run links and remove the disposable rehearsal
rule and branches.

The [xcsh pilot issue](https://github.com/f5-sales-demo/xcsh/issues/5846)
records rehearsal and rollout evidence.
