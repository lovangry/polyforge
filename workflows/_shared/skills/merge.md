---
name: merge
description: Merge the published PRs at the verified heads with one pre-written script and register the landing record it writes for the work item's wrap (pf step hub wrap-attrs integration); a PR that moved, the default branch gained commits after verification when the verified result records a base, closed or was refused is this gate's FAIL back to sync — unless the work item's project opted into the optimistic landing (the workspace yaml's merge.<project>.optimistic) and the published change's files intersect none of the default branch's new commits, when the script squashes straight onto the moved baseline and then runs the light verification at the merge commit inside the merge lock, a red one reverting the baseline to the landing's predecessor and leaving a fix ticket for the step to file. A repo published with no forge (empty pr_url) is a local merge — its branch must stand at the verified head and the script merges it into the capsule baseline and records the merge commit and worktree synchronization.
commands: [merge.py]
---
# merge

One pre-written script reads what publish opened (`artifacts/publish.json`) and the
verified heads — the result file of the lane's verifying gate: develop's `verification`
(`artifacts/verify/result.json`), micro's `evidence` (`artifacts/run/result.json`) —
judges every PR before anything merges and squashes each open one with
`gh pr merge --squash --match-head-commit <verified head>` — one commit on the default
branch per PR, its message the PR title; a PR already merged is taken
only by the landing rules (its branch side the verified head, a merge commit on the
default branch containing it, or a squash landing exactly the verified head's tree). A repo
the capsule pins to a branch (capsule.json's `repo_branches`, polyforge#45) — the
`name=url#branch` registration — is no exception: a pinned repo's landing target is its
pin, never the server-advertised default (its PR opens against the pin and the squash
lands on it; a no-forge repo's local merge merges into it); an unpinned repo lands on the
default branch, exactly as before. The default branch moving after verification is, below, a FAIL — with one exception. **The
optimistic landing** (polyforge#50): when the work item's project opted into it (the
workspace yaml's `merge.<project>.optimistic`, off by default) and, per repo, the published
change's files intersect none of the default branch's new commits (`git diff --name-only`
from the base verification recorded, the script's own judgment — an intersecting repo FAILs
exactly as before), the script squashes the PR straight onto the moved baseline and
records `mode: optimistic`, and then — before it answers — it runs
the light verification at the merge commit itself, inside the merge lock:
a detached worktree of the task repo
at the merge commit, the scope engine's light plan (`--light --base` the landing's
predecessor), every check's log under `artifacts/merge/logs/<repo>/`. A green one records
`post_merge: passed`. A red one reverts the baseline to the landing's predecessor —
exactly as if the optimistic landing never happened — and writes the fix ticket
`artifacts/merge/fix-ticket.md` (the work item it reverts, the failing checks with their log tails, the reverted merge
commit, what the baseline was restored to and how to reproduce); the landing record names
it `post_merge: reverted`, the gate stays green. A revert that lost its race (the baseline
moved again) leaves the baseline standing and records `revert-failed`. A crash between the
landing and its verification is held by the pending entry the landing wrote
(`artifacts/merge/post-merge.json`): the re-run resumes it, and a baseline that moved again
meanwhile ends it `superseded` — nothing reverts. You never revert the baseline, and you
never write the fix ticket yourself. On a pass it also writes the landing record the work item
is wrapped with. You never merge by hand, and you never write the landing record yourself.

| Lane | The line, run exactly as written (no argument added or removed, no Bash timeout) |
|---|---|
| develop | `"$PF_PYTHON" "$PF_SHARED_DIR/scripts/merge.py" --publish artifacts/publish.json --verified artifacts/verify/result.json --landing-out artifacts/merge/landing.json --json --out artifacts/merge/result.json` |
| micro | `"$PF_PYTHON" "$PF_SHARED_DIR/scripts/merge.py" --publish artifacts/publish.json --verified artifacts/run/result.json --landing-out artifacts/merge/landing.json --json --out artifacts/merge/result.json` |

## 开工前读什么、核对什么 — before you start: what you read and check

1. **publish's hand-off against the verified heads.** Read publish's latest section and
   `artifacts/publish.json`. For every entry of `repos[]` that is not a skip (`skipped_reason`
   set and `no_forge` not true): its
   `head` equals that repo's entry in the `heads` of the verified result file (waived or
   not, those are the heads the verifying gate ran over). A mismatch is this gate's FAIL:
   hand off `fail`, the body naming "publish hand-off mismatch: <repo>: published <sha> but
   verified <sha>" (the lane goes back to `sync`).
2. **The verified result file is the gate's line's.** Its `argv` is exactly the arguments
   of the line the verifying gate's skill writes out (develop's `verify`, micro's
   `evidence`: the words after the script's or command's own name, in order). A result
   written by any other line proves nothing: hand off `fail`, the body naming "verified
   result mismatch: argv <the result's argv>, the gate's line <its arguments>".
3. **A later round.** When a 回退 sent the lane back through `sync` after an earlier `merge`
   section, read that section: what the forge refused then.

## Procedure

**A repo with no forge** — its `publish.json` entry carries `no_forge: true` and an empty
`pr_url` (a local or intranet origin, or no `gh`) — is judged with git alone:
origin's `<branch>` must stand at the verified head, its entry must carry a `title` (the
squash commit's message), and the capsule's `origin/HEAD`
baseline must still match verification. A local non-bare origin is merged in its
worktree, or in a temporary detached worktree if another branch is checked out:
`git merge --squash` at the verified head, committed once with the title.
Dirty changes are preserved, retrying through stash push/pop if necessary. A stash
pop conflict retains the stash, records `stash_conflict: true`, removes conflict
markers, and still passes. Landing records `how: squash`, `merge_commit`, and
`worktree_synced`. Bare or remote origins use push. An empty published branch with
a skipped reason records `how: nothing` and an empty merge commit without a fetch.
Your hand-off names the baseline and commit, states that no remote service was
pushed for local worktree landing, and names any retained stash object ID. A branch that
moved, or a default branch that gained commits, is the same FAIL as a PR that moved.

1. **Reuse or run.** An `artifacts/merge/result.json` whose `round` equals `$PF_ROUND` and
   whose `verdict` is `pass`, with `artifacts/merge/landing.json` beside it, is this round's:
   go to 3. Otherwise 2 (a run that refused merges nothing; a re-run takes what landed by
   the landing rules).
2. **Run your lane's line** (the table above).
3. **Route on the exit code.**
   - **0** — every published PR is landed, and the script wrote the landing record
     (`artifacts/merge/landing.json`: `{state: landed, repos: [{repo, pr, head, how,
     light_verified_head, merge_commit, mode?, post_merge?, accepted?}], merge_commits}` —
     `mode: optimistic` the optimistic landings, `post_merge` their light verification's
     outcome at the merge commit). Register it for the
     wrap, exactly this line: `pf step hub wrap-attrs integration @artifacts/merge/landing.json`
     — the work item is wrapped with it as its `integration` attr, awaiting the integration
     lane's full gate; without it the work item never reaches that lane, so the step
     declares `wrap_attrs: [integration]` and `pf step handoff --status done` is refused
     until the line was accepted. A red post-merge light verification is no FAIL — the
     command already reverted the baseline (or left it standing, `revert-failed`) and wrote
     the fix ticket: for each such repo, file it, exactly this line (the daemon holds the
     write until this round hands off `done`):
     `pf step hub file --key <this work item's id>/fix/post-merge/<repo> --lane develop --goal "re-land <ticket> (repos/<repo>): its optimistic landing was reverted by the post-merge light verification" --content @artifacts/merge/fix-ticket.md --priority high --label integration-fix`
     — `<ticket>` is the `Ticket:` line of that fix ticket (`<project>#<number>`), and it
     must be in the goal: the revert is recorded per repo, one fix ticket covers exactly
     one work item, and a bare "re-land <repo>'s optimistic landing" leaves the other work
     items reverted by the same run unaccounted for — the re-land then reads as complete
     while it covered only one of them. The re-land ticket's plan names `<ticket>` and
     answers for it alone: "re-landed (its new merge commit)" or "superseded by <later
     work item> (the commit carrying the same change)"; a fix ticket that covers several
     reverted work items is not filed, one is filed per repo. The fix ticket re-lands the
     change on a fresh round (sync merges the default branch, which the revert restored,
     verification verifies it fully, publish re-opens the PR).
     Then, as the lane's
     last step, write the wrap summary (the step header's Memory section), then hand off
     `done`.
   - **1** — a PR moved (its head is not the verified one), the default branch gained commits after verification when the verified result includes `details.repos[].base` (develop verification; micro evidence has no base and does not run this check) — unless the optimistic landing took it (the exit is 0 then, never 1) — closed, retargeted, merged
     elsewhere off the verified head, or the forge refused the merge: hand off `fail` (the
     lane goes back to `sync`, which merges the default branch again). The check compares
     the current `origin/<default>` with the verifying result's recorded base.
   - **2** — not judged (a file unreadable, a head missing, gh or git unreachable, the
     deadline — a post-merge light verification the deadline interrupted among them: its
     pending entry stays and the re-run resumes it). Wait one minute and run 2 again, at most twice more; still 2: hand off
     `blocked`, the result's `summary` in the body and what the forge or the machine needs
     as `--reason`.

## 交接要写什么 — what your hand-off carries

- **Status.** `done` on exit 0 after the `wrap-attrs` line was accepted (a no-forge repo is
  covered: its branch stands at the verified head and the merge is the owner's); `fail` on a
  hand-off or verified result mismatch or exit 1; `blocked` on exit 2 after the retries.
- **回应上一轮** (a later round): what the forge refused in the earlier round, and whether
  it lands now.
- **结论**: each repo's PR and merge commit, or why the merge was refused; for a no-forge repo
  the baseline and merge commit, whether the owner worktree was synchronized, and
  any retained stash object ID; distinguish local advancement from remote push; each
  optimistic landing's `post_merge` outcome (passed, reverted, revert-failed or
  superseded) and the fix ticket's key when one was filed.
- **发现的问题和风险**: on a fail, the result's `summary` and each refused repo's `why` —
  what `sync` must merge again.
- **关键决定和理由**: any merge made elsewhere that the landing rule took (`accepted: true`):
  nobody verified that merge itself.
- **Evidence**: `artifacts/merge/result.json`, and on a pass `artifacts/merge/landing.json`.

## Never

Run `gh pr merge`, `gh api`, `git merge`, `git push` or any history change yourself — the
optimistic landing's revert included: the command reverts; write
or edit `artifacts/merge/result.json`, `artifacts/merge/landing.json`,
`artifacts/merge/post-merge.json` or `artifacts/merge/fix-ticket.md`; register any
`wrap-attrs` but the line above; file the fix ticket with any line but the one above;
run any merge line but your lane's; resolve a conflict
with the default branch here (that is
`sync`'s); update the PR branch; pass a Bash timeout; run a command in the background and
poll it, or give it a timeout or deadline of your own; end a turn that needs the owner
without `pf step ask`.
