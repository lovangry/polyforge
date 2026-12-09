---
name: build
description: Build the change test first and record each unit's red-then-green run in artifacts/build/units.json - the run review replays red at the test commit and verification runs green again - asking the owner only in the four cases, right after the plan.
commands: [fast_checks.py]
---
# build

No daemon records your runs: the record is `artifacts/build/units.json`, and the steps after
you check it — `review` replays each unit's run on the tree of its test commit
(`facts.py build --replay`: it must be red there) and `verification` runs it again on the
final tree (`verify.py --unit-runs`: it must be green). Your job: read the ticket and what
came back to you, ask only when a case below holds, build each unit red then green, and
record exactly what ran.

## 开工前读什么、核对什么 — before you start: what you read and check

1. **The ticket's acceptance.** Read the opening of `artifacts/handoff.md` and
   `runtime-state/work-item.json`. Its acceptance section (`## Acceptance` or `## 验收`) is
   the judged list. No such section, or an incomplete one (a criterion nothing could
   check, a bug ticket with no criterion on the reported failure, an integration fix
   ticket naming no red check) is case (d) below.
2. **A round a rewind opened.** When `artifacts/handoff.md` carries an earlier `build`
   section, this is a later round: read the 回退 section that sent the lane back here and
   the section of the step that FAILed — its 结论 and 发现的问题和风险, and its evidence
   files (`artifacts/review.md`; `artifacts/verify/result.json` and
   `artifacts/verify/report.md`; publish's quoted owner words) — and every owner message
   quoted in those headers. Keep the plan, `units.json` and the plan's `## Coverage`
   cumulative; every point raised gets an answer in your 回应上一轮.
3. **Your own earlier work.** `artifacts/plan.md`, `artifacts/build/units.json`,
   `artifacts/build/change-analysis.json` and
   `artifacts/self-review.md` as your earlier round left them; `artifacts/grill-qa.md` when
   it is there.

## Procedure

1. **A round a FAIL opened changes the tree — or units.json — or says why not.** Commit
   what the FAIL demands before you hand off; when it names a defect of a unit's record (a
   `<repo>:unit-run:<id>` check that missed its marker or ran the wrong argv or cwd),
   rewriting that unit in `artifacts/build/units.json` is the change. When you find nothing
   to change — a red you cannot reproduce, a finding you believe wrong — you may hand off
   on the same tree only with, per point, the evidence for that reading in 回应上一轮:
   `review` reads the commits the daemon stamps on your section and judges the reason. When
   the point is the owner's to settle, `pf step ask` instead.
2. **Ask only in these cases** — run `pf step ask -` with the Simplified Chinese
   question body via stdin with real newlines, then end your turn; the answer is your next turn. Write all owner-facing explanatory prose in Simplified Chinese. Never at the end of your work; without one of these you do
   not ask:
   (a) the code reveals something the ticket did not decide — a dead end, a ticket that
   contradicts the code or itself (a defect you cannot reproduce: the evidence tried and
   the options — a clue, a separate diagnosis, or cancel);
   (b) the plan diverges from the ticket — what diverges and why;
   (c) the ticket says `confirm_plan: true` — right after `artifacts/plan.md` is written and
   before the first test, with the acceptance list and the units;
   (d) no acceptance section, or an incomplete one — once, right after the plan, the list
   you propose in the question.
   Each question names its case and your recommended answer. The owner replies in free
   text ("按你的建议来", "ok but drop AC3", a list): that reply is the decision, whatever its
   words. Act on it and fold what it changes into the plan's `## Acceptance` /
   `## Non-goals`. A plan the owner replied to is the judged list — never judge against a
   list only you wrote. A reply that calls the work off: hand off `cancel` citing it.
3. **Each unit red, then green, then recorded.** For an unchanged baseline, `units.json` may be `[]` only when sibling `change-analysis.json` declares `baseline_complete` with non-empty `justification` (at most 500 characters) and non-empty per-AC `criteria` whose `ac` is an integer and whose `impl` and `tests` paths exist. This is mutually exclusive with non-empty units or `pre_existing_red` and never replaces an unimplemented acceptance criterion. Commit the unit's test files alone
   (`test_commit`) and run its targeted command on that clean commit yourself: it fails on
   an assertion. The targeted command runs only that unit's test, filtered by the test
   runner's own name filter (`go test -run`, `pytest -k`, or the suite's own scenario
   whitelist); a suite that offers no filter is named in the hand-off, and the whole suite
   runs once, in the scoped command, and nowhere else. Implement until it is green, then
   commit the implementation (`impl_commit`): the tree is the one the green run saw (a bare
   commit changes no tree), so the command is not run again on it. Never amend (`git
   commit --amend`) or otherwise rewrite a commit you have made — no rebase, no reset past
   it: the daemon backs every commit up to aihub and cannot back up a rewritten history
   over it; a fix is a new commit. A commit's message follows the work item's own goal
   (`workflows/_shared/scripts/pfstep/commitmsg.py` reads it: a goal that carries a
   Chinese character makes the message Chinese, a goal written in English keeps it
   English), never the repository's history: a repository whose commits are all English
   is no reason to write this one in English. The goal in Chinese makes the test and
   impl commit bodies Chinese, keeping the conventional prefix kept verbatim —
   the type-enum word, `test:`, `feat:` — and
   the header length per the repository's own commitlint; an English goal keeps English.
   The repository's commit-msg hook —
   wired into the clone — is the judge of the header: a refused message is fixed in
   the message, never routed around.
   A hook that cannot run — no `node_modules`, no `pnpm` on PATH — fails the commit
   loudly: that is a `blocked` hand-off naming it, never a bypass. The red run just made is the build's own red evidence —
   beside it no manual worktree replay is made (the facts engine's replay is the record),
   and a command's result already in hand on one tree (the same tree hash) is not re-run: a
   differently spelled command proves nothing new on it. A flaky failure re-runs only the
   suite that failed, once. A long command writes its output to a log file and records its
   exit code (`> log 2>&1; echo exit=$?`), and the log is searched after the run; a long
   command is never piped straight into grep, head or tail — the pipe eats the failure
   detail and the exit code. Then add the unit to `artifacts/build/units.json` — a JSON
   array, one object per unit in commit order, cumulative across rounds:

   ```json
   [{"id": "u1", "test_commit": "<full sha>", "impl_commit": "<full sha>",
     "run": {"repo": "<name under repos/>", "cwd": "<directory inside the repo, or .>",
             "argv": ["go", "test", "./internal/x/", "-run", "^TestAnswer$", "-count=1"]},
     "marker": "^--- PASS: TestAnswer "}]
   ```

   `run` is exactly what ran red and green — the repo, the directory you ran it from and
   the argv word by word (a pipeline or `&&` chain is `["bash", "-c", "<line>"]`). `marker`
   is required: a Python regular expression (`re.ASCII`, searched in each output line) one
   output line matches only when that test passed — never a line
   the red run also prints, never one a filter that matched no test prints (`ok  ` alone is
   not a marker: `go test -run NoSuchTest` prints it), never one the empty string matches
   (`.*`, `^`, `a*`: verification fails such a unit without running it).
   A unit whose reproduction test already exists and is red before the change — an
   integration fix ticket: the test came with the batch, only the fix is this change —
   is not rewritten: it declares `"pre_existing_red": true` and reports no
   `test_commit`; its `impl_commit`, `run` and `marker` are the ordinary ones. Run its
   targeted command yourself at the head: green — its red evidence is the facts engine's
   replay on the tree of the change's base, and no manual worktree replay is made. The
   facts engine replays its run on the tree of that base and takes its
   red evidence from there; a run that is green there means the test was not already
   red — fix the record or the fix.
   A unit is not recorded until the written check has passed it: right after adding it to
   `artifacts/build/units.json`, run
   `"$PF_PYTHON" "$PF_SHARED_DIR/scripts/fast_checks.py" --check-units artifacts/build/units.json --unit <id> --json --out artifacts/build/units-check.json`
   — it re-runs the unit's recorded run as written and checks its marker against that run's
   output by `verify.py`'s own rules (`pfstep/unitruns`: the one implementation, never a second
   copy). A red names the unit, its marker and the closest output line: fix the record (the
   marker, or the recorded run) and re-check; at the close (3c) run the same command over the
   whole file with no `--unit`. Once `artifacts/build/change-analysis.json` is written, run that
   whole-file command again without `--unit`: it also judges every listed supplement whose exact
   argv one of those unit runs already executed — the supplement's marker must show in that run's
   own output, and one that does not is red here with the closest output line, instead of in
   verification, whose FAIL would rewind the lane and pay this build and the whole verification
   again. A supplement no unit run covered is left to verification.
4. **Coverage stays in the plan.** `artifacts/plan.md`'s `## Coverage` is the table review
   and publish read — one row per criterion of the judged list, every id once:
   `| AC | kind | ref |`, kind `test` (ref `<repo>/<test file>: <test name>`), `existing`
   (the test already pinning it) or `doc` (the file and the validator that shows it).
   Keep it current with every round.

## 交接要写什么 — what your hand-off carries

- **Status.** `done` only on a green build: every unit red then green, the fast checks
  green, the self-review written. A real blocker — the machine, not a choice — is
  `blocked` with `--reason`. A choice that is the owner's is a `pf step ask`, not a
  hand-off. `cancel` only on the owner's word (`--per-owner`).
- **回应上一轮** (a later round): each point of the FAIL or the owner's words, numbered as
  there — the commit or the units.json entry that answers it, or the evidence for leaving
  it as it was.
- **做了什么**: the plan's units, each with its `test_commit`, `impl_commit` and who built
  it (`main` or `subagent`, and why a big plan's unit is `main`); the fast checks run.
- **关键决定和理由**: every decision you asked the owner for — the message's `at`, the
  owner's words verbatim and how you read them (`review` checks your reading against the
  words the daemon quotes in your header); every change to a unit's test after its
  `test_commit`, with the finding that required it (`r<n>#<k>`); the memories you used.
- **验证**: each unit's red and green run (exit codes), the fast checks, `artifacts/self-review.md`.
- **给下游与未决**: an `owner-review:` line when one is declared; what `review` should look
  at first.
- **Evidence**: `artifacts/plan.md`, `artifacts/build/units.json`,
  `artifacts/build/change-analysis.json`, `artifacts/build/units-check.json`,
  `artifacts/build/fast-checks/<repo>.json`,
  `artifacts/self-review.md` (and `artifacts/grill-qa.md` when there is one).

## Never

Report a run you did not make, or a unit whose `run` is not the command that ran red and
green; edit a unit's test after its `test_commit` to make it pass (when a finding shows the
test itself is wrong, change it in a commit whose message cites the finding, `r<n>#<k>`, and
say so in your hand-off); end a turn before the hand-off — the closing summary of a reply is
not a `pf step handoff`, and a turn that stops on it is a failed dispatch (the daemon restarts
the step and the whole round is paid again); end a turn that needs the owner without
`pf step ask`; hand off a round a FAIL opened on an unchanged tree with an unchanged
units.json and no reason per point; run a unit's command in the background and poll it —
each run is a foreground call that ends with its exit code; a commit through `--no-verify`
or a `core.hooksPath` of your own — the repository's commit-msg hook is the judge of the
message's header, a refusal is fixed in the message.
