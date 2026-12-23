# xcsh merge queue pilot

The queue applies to `f5-sales-demo/xcsh` on `main`. It merges one PR at a time
using squash, runs one candidate build at a time, and gives the required checks
30 minutes to finish. GitHub revalidates each candidate against the current
base. The single-PR squash preserves the version bump commit subject used by
the tag workflow.

## Add a pull request

After the required PR checks pass, enqueue the reviewed head.

```sh
repo=f5-sales-demo/xcsh
pr=123
head=$(gh pr view --repo "$repo" "$pr" --json headRefOid --jq .headRefOid)
gh pr merge --repo "$repo" "$pr" --match-head-commit "$head"
```

Use the head SHA you reviewed if you already have it. GitHub will refuse the
request if the head changed. Managed PRs can use native auto-merge to enter the
queue once their PR checks pass. GitHub locks the PR head while it is queued.
To change it, remove the PR from the queue, push the update, wait for checks,
and enqueue the new head. Resolve genuine conflicts on the feature branch.
Clean branches can enter the queue without merging `main` into them.

If GitHub still blocks the push after the PR has left the queue, close the PR,
push the update, and reopen the same PR before enqueueing its new head.

The required checks on the synthetic SHA are `Check linked issues`,
`lint / Lint Code Base`, and `lint / Shell Unit Tests`. Check their runs when a
PR leaves the queue. Full CI and Container runs are advisory for the pilot.
Full CI runs on the PR revision and includes all-target/all-feature Clippy in
the native Rust job. The synthetic queue revision runs the required lint and
shell checks, including the source-matched Linux startup replay.
Generated release bumps must come from the exact queue base. Regenerate a
stale bump from current `main`.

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
