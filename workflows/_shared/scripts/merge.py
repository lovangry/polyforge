"""merge.py — the work item's published PRs squashed into the default branch
at the heads the lane verified (the successor of the Go step command
pf-merge: ``gh pr merge --squash --match-head-commit`` and the same
landing rules, written to a result file; no update of the PR branch — a
default branch that moved since verification is the sync step's again).

A repo the capsule pins to a branch (capsule.json's ``repo_branches``,
the ``name=url#branch`` registration, polyforge#45) lands on the PIN,
not the server-advertised default: its PR must target the pin and the
squash lands on it (a no-forge repo's local landing switches to it and
pushes it). An unpinned repo keeps the default-branch behavior above,
exactly.

A default branch that moved since verification still takes the landing
when the work item's optimistic switch allows it — the daemon's live
read of the workspace yaml's ``merge.<project>.optimistic``
(``PF_MERGE_OPTIMISTIC``: ``off | whitelist | on``, default ``off``)
judging the work item's slug against ``PF_MERGE_OPTIMISTIC_WHITELIST``'s
comma-separated slugs (the slug of
``runtime-state/work-item.json``): the move's files
(``verified_base..current_base``) and this ticket's verified diff
(``verified_base..head``) must touch no same file — file-level,
conservative: the same file changed in different regions still counts —
and the squash then lands directly on the moved baseline, its records
marked ``mode: optimistic``. A move that shares a file keeps the refusal
above, exactly (sync, verify and publish again); a landing that loses its
compare-and-swap — the baseline moved again under it — is rejudged once
against the newer baseline and lands there when the intersection is
still empty, else refuses. Off keeps today's behavior byte for byte.

Usage (from the capsule root, or with --capsule)::

    "$PF_PYTHON" "$PF_SHARED_DIR/scripts/merge.py" --publish <publish.json> --verified <result.json> \\
        [--landing-out PATH] [--capsule DIR] [--deadline D] [--json] [--out PATH]

``--publish`` is the publish step's artifact: ``{"repos": [{name, branch,
pr_url, title, head, skipped_reason}]}`` (a repo with a skipped_reason has nothing
to merge). ``title`` is the PR's title (``<slug>: <one line>``): the message
of the squash commit — a no-forge entry must carry it. An entry with
**``no_forge: true``** (or a branch with no pr_url) is
a repo published with no forge (a local or intranet origin, or no ``gh``): it is
landed as one squash commit — ``git merge --squash`` at the verified head,
committed once with the title — in the origin-side baseline worktree, and
recorded with ``how: squash`` and
its merge commit. A local origin is advanced without pushing to a remote service. ``--verified`` is the verifying gate's result file (schema
pf-step-result/1): its ``heads`` are the heads the merge matches, one per
published repo — a published repo it names no head for is exit 2. Every
repo is judged before anything merges, in name order: its PR read (``gh pr
view``); one MERGED already is taken as the landing by the landing rules
(its branch side is the verified head — ``how: merged`` — or, merged
outside the lane, its merge commit is on the default branch and contains
the verified head — ``how: merged_elsewhere`` — or, a squash, lands
exactly the verified head's tree), refused otherwise; one OPEN
must target the default branch, head the published branch and stand, on
origin, at the verified head, and — when the verified result records the
default branch's base (``details.repos[].base``, develop's verification) —
origin's default branch must still be at that base: one that gained commits
after verification is refused (sync, verify and publish again); any other
state is refused. A refusal merges
nothing (exit 1). Then each open PR is merged with ``gh pr merge --squash
--match-head-commit <verified head>`` — one commit on the default branch
per PR, its message the PR title; a refused merge is read back once —
merged after all (the landing rules again), its branch moved, or the
forge's own refusal (a conflict with the default branch: sync again) — and
stops the pass: the later PRs stay open (exit 1), the merged ones are
landed and a re-run takes them by the landing rules.

The result's details::

    { "publish": "<file>", "verified": "<file>",
      "repos": [{name, pr_url, branch, head, published, merge_commit, how, branch_side, by_this_run, why}],
      "merge_commits": {"<repo>": ["<sha>"]} }

``heads`` are each repo's HEAD in the capsule (unchanged by the merge).

``--landing-out`` (the merge skill registers it with ``pf step hub
wrap-attrs integration``) is written atomically on exit 0 — the landing
record: ``{state: landed, repos: [{repo, pr, head, how, light_verified_head,
merge_commit, mode, post_merge, accepted}], merge_commits}``, per landed repo its name, PR and
merge commit, the verified head as its light-verified head, and as its head
the verified head (``how: squash``) or, for a merge made elsewhere
(``merged_elsewhere``), the merge's branch side (else the verified head)
with ``accepted: true`` — ``mode: optimistic`` when this run landed on a
moved baseline, with ``post_merge`` the outcome of its light verification
at the merge commit (passed | reverted | revert-failed | superseded:
pfstep/postmerge reverts the baseline to the landing's predecessor and
opens ``artifacts/merge/fix-ticket.md`` when it is red, the gate stays
green). It carries no waiver. On any other exit a stale
landing file is removed.

Exit 0: every published PR and no-forge repo is landed with a merge commit. Exit 1: a
PR moved (its head is not the verified one), is closed or retargeted, was merged
elsewhere off the verified head, or the forge refused the merge. Exit 2: not judged — an
unreadable publish or verified file, a missing verified head, a no-forge
entry with no title, a task repo
missing, gh or git unreachable, the deadline, a post-merge verification the
deadline interrupted or could not run — or the invocation unusable.
"""

import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import argparse  # noqa: E402
import json  # noqa: E402
import traceback  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from typing import Any, Dict, List, Mapping, Optional  # noqa: E402

from pfstep import atomic, jsonout, postmerge, runner  # noqa: E402
from pfstep import repopin  # noqa: E402
from pfstep.engine import default_engine  # noqa: E402
from pfstep.invoke import Invocation, duration_flag, go_list  # noqa: E402
from pfstep.gitmerge import gostr  # noqa: E402
from pfstep.gitmerge.ctx import Ctx, GoError, background  # noqa: E402
from pfstep.gitmerge.git import Git  # noqa: E402
from pfstep.gitmerge.landing import take_as_landing  # noqa: E402

NAME = "merge.py"

HOW_MERGED = "merged"
HOW_SQUASH = "squash"
HOW_MERGED_ELSEWHERE = "merged_elsewhere"

# The optimistic landing's mark (the landing record's ``mode``) and its
# environment (the daemon's live read of the workspace yaml's
# merge.<project>.optimistic — polyforge#50): the mode (off | whitelist |
# on, default off) and the whitelist's comma-separated work item slugs,
# judged against the slug of runtime-state/work-item.json.
MODE_OPTIMISTIC = "optimistic"
ENV_OPTIMISTIC = "PF_MERGE_OPTIMISTIC"
ENV_OPTIMISTIC_WHITELIST = "PF_MERGE_OPTIMISTIC_WHITELIST"


@dataclass
class MergeRepo:
    """One repo of the merge, in the result's details."""

    name: str
    pr_url: str
    branch: str
    # head: the verified head the merge matches; published: the head publish pushed
    head: str
    published: str
    dir: str
    merge_commit: str = ""
    title: str = ""
    # how: squash for new landings; merged or merged_elsewhere for historical PRs
    how: str = ""
    # branch_side: the merge commit's second parent ("" = none); by_this_run:
    # this run asked the forge to merge it
    branch_side: str = ""
    by_this_run: bool = False
    worktree_synced: bool = False
    stash: str = ""
    stash_conflict: bool = False
    # no_forge: publish opened no PR for this repo (pr_url empty).
    no_forge: bool = False
    # pin: the capsule's branch pin for this repo ("" = unpinned): the
    # landing target when set — a pinned repo's squash lands on the
    # pin, not the server-advertised default (polyforge#45).
    pin: str = ""
    why: str = ""
    # The default branch commit recorded by verification (before the branch
    # was published).  ``base`` below is the branch name learned from the
    # forge; keep the two facts separate.
    verified_base: str = ""
    base: str = ""
    tip: str = ""
    # mode: MODE_OPTIMISTIC when this run landed on a moved baseline (the
    # optimistic landing); "" for an ordinary one — a record without the
    # mark is today's landing, exactly
    mode: str = ""
    # post_merge: the optimistic landing's post-merge light verification
    # outcome (pfstep/postmerge: passed | reverted | revert-failed |
    # superseded | interrupted); "" when there was nothing to verify
    post_merge: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"name": self.name, "pr_url": self.pr_url, "branch": self.branch, "head": self.head}
        for k in ("published", "merge_commit", "how", "branch_side", "stash"):
            if getattr(self, k):
                d[k] = getattr(self, k)
        if self.by_this_run:
            d["by_this_run"] = True
        if self.worktree_synced:
            d["worktree_synced"] = True
        if self.stash_conflict:
            d["stash_conflict"] = True
        if self.no_forge:
            d["no_pr"] = True
        if self.mode:
            d["mode"] = self.mode
        if self.post_merge:
            d["post_merge"] = self.post_merge
        if self.why:
            d["why"] = self.why
        return d


def default_branch_update_reason(verified_base: str, current_base: str, optimistic: bool = False) -> str:
    """Return the merge judgement of the verified default: "" when it
    stands where verification saw it; MODE_OPTIMISTIC when it moved and
    this work item lands optimistically (the intersection decides next);
    else the sync-back reason of the move. The sentinel never reaches a
    record: its callers either land (r.mode carries the mark) or fall
    back to the reason of the move."""
    if verified_base == current_base:
        return ""
    if optimistic:
        return MODE_OPTIMISTIC
    return ("the default branch moved since verification (verified %s, now %s); "
            "sync, verify and publish again" % (gostr.short(verified_base), gostr.short(current_base)))


def intersection_files(g: Git, dir: str, verified_base: str, current_base: str, head: str) -> List[str]:
    """The files both the moved baseline and this ticket's verified diff
    touch: ``git diff --name-only verified_base current_base`` (the move)
    against ``verified_base head`` (this ticket's published diff) —
    file-level and conservative: the same file changed in different
    regions still counts."""
    base_side = {line for line in g.git(dir, "diff", "--name-only", verified_base, current_base).splitlines() if line}
    if not base_side:
        return []
    head_side = {line for line in g.git(dir, "diff", "--name-only", verified_base, head).splitlines() if line}
    return sorted(base_side & head_side)


def optimistic_reason(g: Git, r: MergeRepo, current_base: str, allowed: bool) -> str:
    """The moved-baseline judgement of one repo — the merge's decision
    core (polyforge#50): "" when this run lands optimistically on the
    moved baseline (r.mode carries the mark), the sync-back reason when it
    cannot: the switch is off, or the move and this ticket's verified
    diff touch a same file — the reason then today's words exactly."""
    reason = default_branch_update_reason(r.verified_base, current_base, allowed)
    if reason != MODE_OPTIMISTIC:
        r.mode = ""
        return reason
    files = intersection_files(g, r.dir, r.verified_base, current_base, r.head)
    if files:
        r.mode = ""
        return default_branch_update_reason(r.verified_base, current_base)
    r.mode = MODE_OPTIMISTIC
    return ""


def optimistic_allowed(env: Mapping[str, str], slug: str) -> bool:
    """The work item's optimistic-landing switch, the daemon's live read
    of the workspace yaml's merge.<project>.optimistic: the
    PF_MERGE_OPTIMISTIC mode (off | whitelist | on, default off) judging
    the work item's slug against the PF_MERGE_OPTIMISTIC_WHITELIST's
    comma-separated slugs."""
    mode = gostr.trim_text(env.get(ENV_OPTIMISTIC, ""))
    if mode == "on":
        return True
    if mode == "whitelist":
        listed = [gostr.trim_text(s) for s in env.get(ENV_OPTIMISTIC_WHITELIST, "").split(",")]
        return slug != "" and slug in listed
    return False


def work_item_slug(capsule: str) -> str:
    """The work item's slug (runtime-state/work-item.json), "" when absent
    or unreadable: the whitelist's gray-release subject."""
    try:
        with open(os.path.join(capsule, "runtime-state", "work-item.json"), "rb") as f:
            doc = json.loads(f.read().decode("utf-8", "replace"))
    except (OSError, ValueError):
        return ""
    slug = doc.get("slug") if isinstance(doc, dict) else None
    return slug if isinstance(slug, str) else ""


class BaselineMoved(GoError):
    """The baseline moved under a landing attempt — its compare-and-swap
    lost; the optimistic landing rejudges against the newer baseline."""


class Details:
    def __init__(self, publish: str, verified: str) -> None:
        self.publish = publish
        self.verified = verified
        self.repos: List[MergeRepo] = []
        self.merge_commits: Dict[str, List[str]] = {}

    def to_dict(self) -> Dict[str, Any]:
        return {"publish": self.publish, "verified": self.verified, "repos": [r.to_dict() for r in self.repos],
                "merge_commits": {k: self.merge_commits[k] for k in sorted(self.merge_commits)}}


def read_json(path: str) -> Any:
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as err:
        raise GoError(gostr.os_error("open", path, err)) from None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError as err:
        raise GoError("%s is not the JSON expected: %s" % (path, err)) from None


def _field(v: Any, key: str, want: type, path: str) -> Any:
    x = v.get(key) if isinstance(v, dict) else None
    if x is not None and not isinstance(x, want):
        raise GoError("%s is not the JSON expected: %s is not a %s" % (path, key, want.__name__))
    return x


def landing_of(d: Details) -> Dict[str, Any]:
    """The landing record of a merge that landed every PR."""
    repos = []
    for r in d.repos:
        e: Dict[str, Any] = {"repo": r.name, "pr": r.pr_url, "head": r.head}
        if r.no_forge or r.how in ("nothing", HOW_MERGED, HOW_SQUASH):
            e["how"] = r.how
        if r.no_forge and r.by_this_run:
            e["by_this_run"] = True
        if r.no_forge and r.how in (HOW_MERGED, HOW_SQUASH):
            e["worktree_synced"] = r.worktree_synced
        if r.stash:
            e["stash"] = r.stash
        if r.stash_conflict:
            e["stash_conflict"] = True
        if r.how == HOW_MERGED_ELSEWHERE:
            e["head"] = gostr.or_text(r.branch_side, r.head)
        if r.head:
            e["light_verified_head"] = r.head
        if r.merge_commit or r.how == "nothing":
            e["merge_commit"] = r.merge_commit
        if r.mode:
            e["mode"] = r.mode
        if r.post_merge:
            e["post_merge"] = r.post_merge
        if r.how == HOW_MERGED_ELSEWHERE:
            e["accepted"] = True
        repos.append(e)
    out: Dict[str, Any] = {"state": "landed", "repos": repos}
    if d.merge_commits:
        out["merge_commits"] = {k: d.merge_commits[k] for k in sorted(d.merge_commits)}
    return out


def remove_stale(*paths: str) -> None:
    for p in paths:
        if p:
            try:
                os.remove(p)
            except OSError:
                pass


class Merge:
    def __init__(self, inv: Invocation, g: Git, ctx: Ctx, optimistic: bool = False,
                 capsule: str = "") -> None:
        self.inv = inv
        self.g = g
        self.ctx = ctx
        # the work item's optimistic-landing switch (PF_MERGE_OPTIMISTIC,
        # PF_MERGE_OPTIMISTIC_WHITELIST, run()'s read): False keeps today's
        # behavior exactly
        self.optimistic = optimistic
        # the capsule root the optimistic landing's pending post-merge
        # entry is recorded under ("" = none: run()'s tests)
        self.capsule = capsule

    def _mark_pending(self, r: MergeRepo, merge_commit: str, revert_kind: str, source: str) -> None:
        """The optimistic landing's pending post-merge entry, written the
        moment the squash is on the baseline — the crash window between
        the landing and its verification is held by the record. A record
        that cannot be written never faults the landing: said aloud, the
        post-merge verification is simply skipped."""
        if not (self.capsule and r.mode == MODE_OPTIMISTIC and r.by_this_run and r.how == HOW_SQUASH):
            return
        try:
            postmerge.mark_pending(self.capsule, r.name, merge_commit, r.base, r.head,
                                   revert_kind, source)
        except OSError as err:
            self.inv.say("repos/%s: the post-merge record could not be written (%s): the landing will not be"
                         " post-merge verified" % (r.name, err))

    def not_judged(self, why: str) -> int:
        """The run ends as not judged (exit 2), naming an interruption when
        the context ended."""
        e = self.ctx.err()
        if e is not None:
            why = "interrupted (%s): %s" % (e, why)
        self.inv.summary = "not judged: " + why
        return 2

    def take_landing(self, r: MergeRepo, merge: str, by_this_run: bool) -> None:
        """A PR found MERGED (merge its merge commit) recorded as the landing
        when the landing rules take it; else r.why."""
        g = self.g
        try:
            outside, refused = take_as_landing(g, r.dir, r.base, merge, [r.head, r.published], r.head)
        except GoError as err:
            raise GoError("repos/%s: reading the merged PR %s: %s" % (r.name, r.pr_url, err)) from None
        if refused:
            r.why = "its PR %s is merged outside this step, and %s" % (r.pr_url, refused)
            return
        r.merge_commit, r.by_this_run, r.how = merge, by_this_run, HOW_MERGED
        if outside:
            r.how = HOW_MERGED_ELSEWHERE
        try:
            r.branch_side = g.rev(r.dir, merge + "^2")
        except GoError:
            pass
        self.inv.say("repos/%s: landed as %s (%s)" % (r.name, gostr.short(merge), r.how))

    def judge_local(self, r: MergeRepo) -> None:
        """Land a no-forge publication in the origin-side baseline worktree.
        An optimistic landing that loses its compare-and-swap — the
        baseline moved again under it — is rejudged once against the newer
        baseline and lands there when the intersection is still empty; a
        second miss is the refusal the freshness rule answers today."""
        for attempt in (0, 1):
            try:
                self._judge_local_once(r)
                return
            except BaselineMoved as err:
                if attempt:
                    r.why = "merging %s into %s failed: %s; sync, verify and publish again" % (r.head, r.base, err)
                    r.mode = ""
                    return
                self.inv.say("repos/%s: the baseline moved under the landing — rejudging against the newer baseline"
                             % r.name)

    def _judge_local_once(self, r: MergeRepo) -> None:
        """One landing attempt of judge_local (its body)."""
        g = self.g
        try:
            # the landing target: the capsule's branch pin when set
            # (polyforge#45) — never resolved from origin/HEAD, the pin is
            # the repo's baseline as far as this lane is concerned; else
            # the origin's advertised default
            if r.pin:
                r.base = r.pin
            else:
                base_ref = g.git(r.dir, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
                if base_ref.startswith("origin/"):
                    r.base = base_ref[7:]
                if not r.base:
                    raise GoError("origin/HEAD does not name a baseline branch")
            g.fetch(r.dir, r.base, r.branch)
            r.tip = g.rev(r.dir, "refs/remotes/origin/" + r.branch)
        except GoError as err:
            r.why = "resolving origin baseline: %s" % err
            return
        if r.tip != r.head:
            r.why = ("origin's %s is at %s, not the verified head %s — the branch moved since verification"
                     % (r.branch, gostr.short(r.tip), gostr.short(r.head)))
            return
        if r.verified_base:
            current_base = g.rev(r.dir, "refs/remotes/origin/" + r.base)
            reason = optimistic_reason(g, r, current_base, self.optimistic)
            if reason:
                r.why = reason + " (no forge: sync, verify and publish again)"
                return
            if r.mode:
                self.inv.say("repos/%s: the default branch moved since verification (now %s) but touches no file of this"
                             " change — landing optimistically on the moved baseline" % (r.name, gostr.short(current_base)))
        # The containment judgement: a head already on origin's baseline is
        # landed — recorded as merged, not landed by this run — instead of an
        # empty re-merge that would claim by_this_run with the baseline tip as
        # its merge commit.
        if g.remote_branch_contains(r.dir, r.base, r.head):
            r.merge_commit, r.how, r.by_this_run = r.head, HOW_MERGED, False
            self.inv.say("repos/%s: no forge — the verified head %s is already on origin/%s" %
                         (r.name, gostr.short(r.head), r.base))
            return
        source = ""
        temp = ""
        target = r.dir
        original = ""
        try:
            source = g.git(r.dir, "remote", "get-url", "origin").strip()
            if source.startswith("file://"):
                source = source[7:]
            if not os.path.isabs(source):
                source = os.path.join(r.dir, source)
            local = os.path.isdir(source)
            bare = not local or g.git(source, "rev-parse", "--is-bare-repository").strip() == "true"
            if not bare:
                source_head = g.git(source, "symbolic-ref", "--short", "-q", "HEAD").strip()
                if source_head == r.base:
                    target, r.worktree_synced = source, True
                else:
                    temp = os.path.join(os.path.dirname(r.dir), ".pf-merge-%s-%s-%s" %
                                        (os.environ.get("PF_WI_ID", r.name), os.environ.get("PF_ROUND", "1"), os.getpid()))
                    g.git(source, "worktree", "add", "--detach", temp, "refs/heads/" + r.base)
                    target = temp
            else:
                target = r.dir
                original = g.git(target, "symbolic-ref", "--short", "-q", "HEAD").strip()
                g.git(target, "switch", "--detach", "refs/remotes/origin/" + r.base)
            merge_args = ("-c", "user.name=polyforge", "-c", "user.email=polyforge@local",
                          "merge", "--squash", r.head)
            stashed = False
            try:
                g.git(target, *merge_args)
            except GoError as first:
                if "would be overwritten" not in str(first).lower() and "local changes" not in str(first).lower():
                    try:
                        g.git(target, "merge", "--abort")
                    except GoError:
                        try:
                            g.git(target, "reset", "--merge")
                        except GoError:
                            pass
                    raise first
                try:
                    g.git(target, "merge", "--abort")
                except GoError:
                    pass
                try:
                    # stash internally uses wildcard pathspecs to remove untracked
                    # files; literal-pathspecs would save but not remove them.
                    g.git(target, "--no-literal-pathspecs", "stash", "push", "-u", "-m", "pf-merge-%s-%s" %
                          (os.environ.get("PF_WI_ID", "work"), os.environ.get("PF_ROUND", "1")))
                    r.stash = g.rev(target, "refs/stash")
                    stashed = True
                    g.git(target, *merge_args)
                except GoError:
                    try:
                        g.git(target, "merge", "--abort")
                    except GoError:
                        pass
                    if stashed:
                        try:
                            g.git(target, "stash", "pop")
                        except GoError:
                            pass
                    raise first
            commit_title = r.title  # the PR title: the squash's message
            g.git(target, "-c", "user.name=polyforge", "-c", "user.email=polyforge@local",
                  "commit", "-m", commit_title)
            if stashed:
                try:
                    g.git(target, "stash", "pop")
                except GoError:
                    r.stash_conflict = True
                    g.git(target, "reset", "--merge")
            merge_commit = g.rev(target, "HEAD")
            if bare:
                try:
                    g.git(target, "push", "-q", "origin", "HEAD:refs/heads/" + r.base)
                except GoError as err:
                    raise self._baseline_moved(r, err) from None
            elif temp:
                expected = g.rev(r.dir, "refs/remotes/origin/" + r.base)
                try:
                    g.git(source, "update-ref", "refs/heads/" + r.base, merge_commit, expected)
                except GoError as err:
                    raise self._baseline_moved(r, err) from None
            r.merge_commit = merge_commit
            r.how, r.by_this_run = HOW_SQUASH, True
            self._mark_pending(r, merge_commit, "push" if bare else "update-ref",
                               "" if bare else source)
            delivery = "pushed to origin" if bare else "remote origin not pushed"
            self.inv.say("repos/%s: no forge — local %s advanced to %s; %s" %
                         (r.name, r.base, gostr.short(r.merge_commit), delivery))
            if r.stash_conflict:
                self.inv.say("repos/%s: owner changes retained in stash %s (stash pop conflicted)" %
                             (r.name, r.stash))
        except BaselineMoved:
            raise
        except GoError as err:
            r.why = "merging %s into %s failed: %s; sync, verify and publish again" % (r.head, r.base, err)
            r.mode = ""
        finally:
            if original:
                try:
                    g.git(target, "switch", "--quiet", original)
                except GoError:
                    pass
            if temp:
                try:
                    g.git(source, "worktree", "remove", "--force", temp)
                    g.git(source, "worktree", "prune")
                except GoError:
                    pass

    def _baseline_moved(self, r: MergeRepo, err: GoError) -> GoError:
        """The landing's compare-and-swap failed (bare push rejected, or the
        update-ref's old value no longer the baseline's): a lost race when
        this run lands optimistically — rejudged against the newer
        baseline — else the failure itself, today's refusal."""
        if self.optimistic and r.mode == MODE_OPTIMISTIC:
            return BaselineMoved("the baseline moved under the landing: %s" % err)
        return err

    def judge(self, details: Details) -> int:
        g, inv = self.g, self.inv
        # 1. every repo judged, nothing merged
        opened: List[MergeRepo] = []
        refused: List[str] = []
        for r in details.repos:
            if r.how == "nothing":
                continue
            # the landing target: the capsule's branch pin when set
            # (polyforge#45) — the PR must target it and the squash lands
            # on it; else the origin's advertised default
            r.base = r.pin or g.default_branch(r.dir)
            if r.no_forge:
                self.judge_local(r)
                if r.why:
                    refused.append("repos/" + r.name + ": " + r.why)
                continue
            try:
                pr = g.view_pr(r.dir, r.pr_url)
            except GoError as err:
                return self.not_judged("repos/%s: reading the PR %s: %s" % (r.name, r.pr_url, err))
            if pr.state == "MERGED":
                try:
                    self.take_landing(r, pr.merge_commit, False)
                except GoError as err:
                    return self.not_judged(str(err))
            elif pr.state == "OPEN":
                why = pr.mismatch(r.base, r.branch)
                if why:
                    r.why = "its PR " + why
                else:
                    try:
                        g.fetch(r.dir, r.base, r.branch)
                    except GoError as err:
                        return self.not_judged("repos/%s: fetching %s and %s: %s" % (r.name, r.base, r.branch, err))
                    try:
                        r.tip = g.rev(r.dir, "refs/remotes/origin/" + r.branch)
                    except GoError:
                        r.why = "origin has no branch %s (deleted outside the lane?)" % r.branch
                    else:
                        if r.tip != r.head:
                            r.why = ("origin's %s is at %s, not the verified head %s — the PR moved since verification (publish"
                                     " pushed %s)" % (r.branch, gostr.short(r.tip), gostr.short(r.head), gostr.short(r.published)))
                        else:
                            if r.verified_base:
                                current_base = g.rev(r.dir, "refs/remotes/origin/" + r.base)
                                r.why = optimistic_reason(g, r, current_base, self.optimistic)
                            if not r.why:
                                r.title = pr.title
                                if r.mode:
                                    inv.say("repos/%s: the default branch moved since verification (now %s) but touches"
                                            " no file of this change — landing optimistically on the moved baseline"
                                            % (r.name, gostr.short(current_base)))
                                opened.append(r)
            else:
                r.why = "its PR %s is %s" % (r.pr_url, pr.state.lower())
            if r.why:
                refused.append("repos/" + r.name + ": " + r.why)
        if refused:
            inv.summary = "nothing merged — %d PR(s) cannot be taken: %s" % (len(refused), "; ".join(refused))
            return 1
        # 2. each open PR merged at the verified head
        for i, r in enumerate(opened):
            inv.say("repos/%s: gh pr merge %s --squash --match-head-commit %s" % (r.name, r.pr_url, gostr.short(r.head)))
            merr: Optional[GoError] = None
            try:
                g.merge_pr(r.dir, r.pr_url, r.head)
            except GoError as err:
                merr = err
            try:
                pr = g.view_pr(r.dir, r.pr_url)
            except GoError as err:
                return self.not_judged("repos/%s: reading the PR %s after the merge (%s): %s" % (r.name, r.pr_url, _v(merr), err))
            if pr.state == "MERGED":
                if merr is None:
                    if pr.merge_commit == "":
                        # the read-back of a successful merge named no commit:
                        # not a landing (the merged-elsewhere path keeps the
                        # same refusal)
                        r.why = "the forge names no merge commit for its MERGED answer"
                    else:
                        r.merge_commit, r.by_this_run, r.how = pr.merge_commit, True, HOW_SQUASH
                        self.inv.say("repos/%s: landed as %s (squash)" % (r.name, gostr.short(r.merge_commit)))
                        self._mark_pending(r, r.merge_commit, "push", "")
                else:
                    try:
                        self.take_landing(r, pr.merge_commit, False)
                    except GoError as err:
                        return self.not_judged(str(err))
            elif pr.state != "OPEN":
                r.why = "the merge was refused (%s) and the PR is %s" % (_v(merr), pr.state.lower())
            else:
                try:
                    g.fetch(r.dir, r.base, r.branch)
                except GoError as err:
                    return self.not_judged("repos/%s: fetching %s and %s after the refused merge (%s): %s" % (
                        r.name, r.base, r.branch, _v(merr), err))
                try:
                    tip = g.rev(r.dir, "refs/remotes/origin/" + r.branch)
                except GoError as err:
                    tip = _out(err)
                    moved = True
                else:
                    moved = tip != r.head
                if moved:
                    r.why = "the merge was refused (%s): origin's %s is at %s, not the verified head %s — the PR moved" % (
                        _v(merr), r.branch, gostr.or_text(gostr.short(tip), "none"), gostr.short(r.head))
                else:
                    r.why = ("the forge refused the merge at the verified head %s: %s (a default branch that moved and"
                             " conflicts is the sync step's: sync, verify and publish again)" % (gostr.short(r.head), _v(merr)))
            if r.why:
                later = len(opened) - i - 1
                inv.summary = "repos/%s: %s" % (r.name, r.why)
                if later > 0:
                    inv.summary += "; the %d later PR(s) stay open" % later
                return 1
        ran = details.repos
        forge_ran = [r for r in ran if not r.no_forge]
        local_ran = [r for r in ran if r.no_forge]
        bits: List[str] = []
        if forge_ran:
            bits.append("%d PR(s) landed on the default branch: %s" % (
                len(forge_ran), ", ".join("repos/%s %s (%s)" % (r.name, gostr.short(r.merge_commit), r.how) for r in forge_ran)))
        if local_ran:
            bits.append("%d repo(s) landed on the baseline: %s" % (
                len(local_ran), ", ".join("repos/%s %s (%s)" % (r.name, gostr.short(r.merge_commit), r.how) for r in local_ran)))
        inv.summary = "; ".join(bits)
        for r in ran:
            if r.no_forge and r.worktree_synced:
                inv.summary += "; local %s advanced to %s; remote origin not pushed" % (r.base, r.merge_commit)
            if r.stash_conflict:
                inv.summary += "; repos/%s retained stash %s" % (r.name, r.stash)
            if r.mode == MODE_OPTIMISTIC:
                inv.summary += "; repos/%s landed optimistically on the moved baseline" % r.name
        return 0


def _v(err: Optional[GoError]) -> str:
    """Go's %v of an error (<nil> for none)."""
    return "<nil>" if err is None else str(err)


def _out(err: GoError) -> str:
    out = getattr(err, "stdout", b"")
    return out.decode("utf-8", "surrogateescape").strip() if isinstance(out, bytes) else ""


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=NAME, description="Merge the work item's published PRs at the verified heads.")
    ap.add_argument("--publish", default="", help="the publish step's artifact: {repos: [{name, branch, pr_url, head, skipped_reason}]}")
    ap.add_argument("--verified", default="", help="the verifying gate's result file (pf-step-result/1): its heads are the heads the merge matches")
    ap.add_argument("--landing-out", default="", help="on exit 0 write the landing record there (pf step hub wrap-attrs integration)")
    ap.add_argument("--capsule", default=".", help="the capsule root (its repos/<name> are the clones)")
    ap.add_argument("--deadline", type=duration_flag, default=0,
                    help="the whole run's deadline, a Go duration (default: derived from the step's tool window, two minutes under it)")
    ap.add_argument("--json", action="store_true", help="print the result as one JSON object on stdout")
    ap.add_argument("--out", default="", help="write the result file there (atomically)")
    ap.add_argument("rest", nargs="*", help=argparse.SUPPRESS)
    return ap


def run(inv: Invocation, a: argparse.Namespace, held: List[Details]) -> int:
    """The merge; held receives its details once the invocation is usable."""
    inv.out, inv.json = a.out, a.json
    if a.rest:
        return inv.usage("unexpected arguments %s" % go_list(a.rest))
    if a.publish == "" or a.verified == "":
        return inv.usage("--publish <publish.json> and --verified <result.json> are both required")
    capsule = os.path.abspath(a.capsule)
    try:
        pub = read_json(a.publish)
        entries = _field(pub, "repos", list, a.publish) or []
        for e in entries:
            if not isinstance(e, dict):
                raise GoError("%s is not the JSON expected: a repos entry is not an object" % a.publish)
            for k in ("name", "skipped_reason", "branch", "pr_url", "head"):
                _field(e, k, str, a.publish)
            _field(e, "no_forge", bool, a.publish)
    except GoError as err:
        return inv.usage("--publish: %s" % err)
    try:
        ver = read_json(a.verified)
        vheads = _field(ver, "heads", dict, a.verified) or {}
        vdetails = _field(ver, "details", dict, a.verified) or {}
        vrepos = _field(vdetails, "repos", list, a.verified) or []
        vbases: Dict[str, str] = {}
        for vrepo in vrepos:
            if not isinstance(vrepo, dict):
                raise GoError("%s is not the JSON expected: a details.repos entry is not an object" % a.verified)
            name = vrepo.get("name")
            base = vrepo.get("base")
            if isinstance(name, str) and isinstance(base, str):
                vbases[name] = base
        for v in vheads.values():
            if not isinstance(v, str):
                raise GoError("%s is not the JSON expected: a head is not a string" % a.verified)
    except GoError as err:
        return inv.usage("--verified: %s" % err)
    details = Details(a.publish, a.verified)
    # the capsule's branch pins (polyforge#45): the repos registered as
    # name=url#branch. An unpinned repo reads "" and keeps today's
    # default-branch behavior; the reader never faults the lane on a
    # capsule.json it cannot read.
    pins = repopin.pins_of(capsule)
    for i, p in enumerate(entries):
        name = gostr.trim_text(p.get("name") or "")
        if name == "":
            return inv.usage("--publish %s: repos[%d] has no name" % (a.publish, i))
        # no_forge, or the same fact written by a skill that predates the flag: an
        # entry with a branch and no pr_url was published without a forge, and its
        # skipped_reason says why — it is judged with git, never dropped as a skip.
        no_forge = p.get("no_forge") is True or (
            gostr.trim_text(p.get("pr_url") or "") == "" and gostr.trim_text(p.get("branch") or "") != "")
        if (not gostr.trim_text(p.get("branch") or "") and
                gostr.trim_text(p.get("skipped_reason") or "")):
            details.repos.append(MergeRepo(name=name, pr_url="", branch="", published="",
                                           head=vheads.get(name, ""), dir=os.path.join(capsule, "repos", name),
                                           how="nothing"))
            continue
        branch = gostr.trim_text(p.get("branch") or "")
        if branch.startswith("refs/heads/"):
            branch = branch[len("refs/heads/"):]
        r = MergeRepo(name=name, pr_url=gostr.trim_text(p.get("pr_url") or ""), branch=branch,
                      published=gostr.trim_text(p.get("head") or ""), head=vheads.get(name, ""),
                      title=gostr.trim_text(p.get("title") or ""),
                      verified_base=vbases.get(name, ""),
                      dir=os.path.join(capsule, "repos", name),
                      pin=pins.get(name, ""))
        r.no_forge = no_forge or r.pr_url == ""

        if r.branch == "" or r.published == "":
            return inv.usage("--publish %s: repos[%d] (%s) needs branch and head (or a skipped_reason)" % (a.publish, i, name))
        if r.head == "":
            return inv.usage("--verified %s names no head for the published repo %s: the merge has nothing to match (the"
                             " verification must have run over it)" % (a.verified, name))
        if r.no_forge and r.title == "":
            return inv.usage("--publish %s: repos[%d] (%s) needs a title (the squash commit's message; the publish"
                             " skill records the PR title)" % (a.publish, i, name))
        if not os.path.isdir(r.dir):
            return inv.usage("repos/%s is not a task repo of the capsule %s" % (name, capsule))
        details.repos.append(r)
    if not details.repos:
        return inv.usage("--publish %s names no repo to merge (every entry is skipped, or none is listed)" % a.publish)
    details.repos.sort(key=lambda r: r.name)
    inv.details = details.to_dict
    held.append(details)
    ctx = Ctx(inv.deadline(a.deadline) / 1e9)
    m = Merge(inv, Git(ctx, inv.env), ctx,
              optimistic_allowed(inv.env, work_item_slug(capsule)), capsule)
    try:
        return m.judge(details)
    finally:
        bg = m.g.with_ctx(background())
        for r in details.repos:
            try:
                inv.heads[r.name] = bg.rev(r.dir, "HEAD")
            except GoError:
                pass
            if r.merge_commit:
                details.merge_commits[r.name] = [r.merge_commit]


def main(argv: Optional[List[str]] = None, environ: Optional[Mapping[str, str]] = None) -> int:
    inv = Invocation(NAME, sys.argv[1:] if argv is None else argv, environ)
    runner.raise_on_termination()
    a = parser().parse_args(inv.argv)
    landing_out = a.landing_out
    held: List[Details] = []
    try:
        code = run(inv, a, held)
    except (KeyboardInterrupt, runner.Interrupted):
        inv.summary = "not judged: interrupted (context canceled)"
        code = 2
    except Exception as err:  # a bug, never a verdict: said, and not judged
        traceback.print_exc()
        inv.summary = "not judged: %s" % err
        code = 2
    if code != 0:
        remove_stale(landing_out)
    else:
        # the optimistic landings' post-merge light verification, inside
        # this process — the merge lock is held for the whole run. A red
        # one reverts the baseline and opens a fix ticket without
        # failing the gate; one that could not finish keeps the run not
        # judged (exit 2), its entry pending for the re-run to resume
        if held:
            why = _post_merge(inv, a, held[0])
            if why:
                inv.summary = "not judged: post-merge verification %s" % why
                code = 2
        if code != 0:
            remove_stale(landing_out)
        elif landing_out:
            try:
                atomic.write(landing_out, jsonout.dumps(landing_of(held[0])).encode("utf-8"), 0o644)
            except OSError as err:
                inv.summary = "every PR landed, but the landing record %s could not be written: %s" % (landing_out, err)
                remove_stale(landing_out)
                code = 2
    return inv.finish(code)


def _post_merge(inv: Invocation, a: argparse.Namespace, d: Details) -> str:
    """The optimistic landings' post-merge light verification
    (pfstep/postmerge), run inside this process under the same deadline:
    the merge lock is held for the whole run, so the verification runs
    inside it, never a task lane. Answers "" when it finished — a red
    check included: a fix ticket, not a merge refusal — and why the run
    is not judged otherwise."""
    try:
        return postmerge.run(os.path.abspath(a.capsule), d, inv,
                             Ctx(inv.deadline(a.deadline) / 1e9),
                             default_engine(inv.env))
    except (KeyboardInterrupt, runner.Interrupted):
        return "was interrupted (context canceled)"


if __name__ == "__main__":
    sys.exit(main())
