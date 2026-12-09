"""The optimistic landing's post-merge light verification, its revert and
its fix ticket (polyforge#50).

A squash that landed optimistically on a moved baseline was never verified
against that newer baseline — this module closes the gap before anyone
else can: for every repo the merge run landed optimistically, a detached
worktree at the merge commit runs the scope engine's light plan (the fast
gates plus the scoped selection — the nested engine roots the changed
paths reach included — planned ``--light --base`` the landing's
predecessor), under the merge run's own deadline: the run holds the merge
lock for its whole life, so the verification runs inside it, never a task
lane.

A green check set records ``passed`` and leaves the landing as it is. A
red one reverts the baseline to the landing's predecessor — the squash
itself, not a revert commit, so the baseline reads as if the optimistic
landing never happened: ``update-ref`` with the merge commit as its
expected old value for a landing on a local (non-bare) origin, a
``--force-with-lease`` push to the default branch for a forged or
bare-origin one. A revert that loses its own race — the baseline moved
again under it — reverts nothing and only alarms; either way a fix ticket
lands in ``artifacts/merge/fix-ticket.md`` with the work item it reverts,
the failing checks, their log tails, how to reproduce them and the reverted
commit — and the merge
gate still exits 0: a red post-merge verification is a fix ticket, not a
merge refusal.

The crash window between the landing and its verification is held by
``artifacts/merge/post-merge.json``: the landing writes its ``pending``
entry atomically before anything else, and a re-run of the step — the
landing taken again by the landing rules — verifies the entry's merge
commit while it is still the baseline's tip, marks it ``superseded`` when
the baseline has moved on, and leaves it pending for the next run when
the verification could not finish (the run then reports itself not judged,
exit 2).
"""

import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from . import atomic, duration, jsonout, runner
from .gostr import trim_space
from .engine import (TIER_LIGHT, EngineCommand, EngineReport, ReportError, argv_of as engine_argv_of,
                     choose, decode_report, nested_roots, reached_roots)
from .gitmerge import gostr
from .gitmerge.ctx import Ctx, GoError, background
from .gitmerge.git import Git

# The record's document schema.
SCHEMA = "pf-postmerge/1"

# One entry's state: pending from the landing, one of the finals below
# from the verification, and pending again (unchanged) when the
# verification could not finish.
STATE_PENDING = "pending"
STATE_PASSED = "passed"
STATE_REVERTED = "reverted"
STATE_REVERT_FAILED = "revert-failed"
STATE_SUPERSEDED = "superseded"

# The command set runs under the engine's declared per-command timeouts
# (the conf's own, e.g. "10m"), this one when a command declares none.
DEFAULT_COMMAND_TIMEOUT = 20 * 60 * duration.SECOND
# One engine invocation (the plan) has the git read timeout's own bound.
ENGINE_TIMEOUT = 600.0 * duration.SECOND


def record_path(capsule: str) -> str:
    """The post-merge record: the pending entries and their outcomes."""
    return os.path.join(capsule, "artifacts", "merge", "post-merge.json")


def fix_ticket_path(capsule: str) -> str:
    """The fix ticket a red post-merge verification opens."""
    return os.path.join(capsule, "artifacts", "merge", "fix-ticket.md")


def logs_dir(capsule: str, name: str) -> str:
    """The logs of one repo's post-merge run."""
    return os.path.join(capsule, "artifacts", "merge", "logs", name)


def ticket_of(capsule: str) -> str:
    """The work item a capsule belongs to (``<project>#<number>`` from the
    capsule directory's name, e.g. ``cpm-for-legal-844``), the fact a fix
    ticket has to name: the re-land ticket filed from it otherwise reads as
    a bare "re-land <repo>'s optimistic landing" and the work item it
    re-lands is nowhere in the record, so a re-land that only covers part of
    a run's reverts looks complete. A capsule name that carries no number
    (a test harness's tmp dir) answers its own basename."""
    base = os.path.basename(os.path.normpath(capsule or ""))
    # a quarantined capsule's directory appends a suffix after a dot
    base = base.split(".")[0]
    project, sep, number = base.rpartition("-")
    if not sep or not number.isdigit():
        return base
    return "%s#%s" % (project, number)


def read(capsule: str) -> Dict[str, Dict[str, Any]]:
    """The record's entries by repo name ({} when there is no record, or
    it is unreadable — a broken record never faults the run)."""
    try:
        with open(record_path(capsule), "rb") as f:
            doc = json.loads(f.read().decode("utf-8", "replace"))
    except (OSError, ValueError):
        return {}
    repos = doc.get("repos") if isinstance(doc, dict) else None
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(repos, list):
        for e in repos:
            if isinstance(e, dict) and isinstance(e.get("repo"), str):
                out[e["repo"]] = e
    return out


def write(capsule: str, entries: Dict[str, Dict[str, Any]]) -> None:
    """The record, atomically (a reader sees every entry or none)."""
    p = record_path(capsule)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    doc = {"schema": SCHEMA, "repos": [entries[k] for k in sorted(entries)]}
    atomic.write(p, jsonout.dumps(doc).encode("utf-8"), 0o644)


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def mark_pending(capsule: str, name: str, merge_commit: str, base: str, head: str,
                 revert_kind: str, source: str) -> None:
    """The landing's pending entry, written the moment the optimistic
    squash is on the baseline (merge.py's call): the crash window's own
    record. The newest landing of a repo wins — the entry is rewritten,
    not accumulated."""
    if not capsule:
        return
    entries = read(capsule)
    entries[name] = {
        "repo": name,
        "ticket": ticket_of(capsule),
        "merge_commit": merge_commit,
        "base": base,
        "head": head,
        # how the baseline is restored: update-ref at a local non-bare
        # origin, or a force-with-lease push from the capsule's clone
        "revert": {"kind": revert_kind, "source": source},
        "state": STATE_PENDING,
        "recorded_at": _stamp(),
    }
    write(capsule, entries)


class _Interrupted(Exception):
    """The run's deadline ended the verification: the entry stays pending."""


def run(capsule: str, d: Any, inv: Any, ctx: Ctx, engine: str) -> str:
    """Verify the merge run's optimistic landings (the pending entries of
    the repos its details name), record their outcomes and revert the red
    ones. ``d`` is the run's Details (its repos get their ``post_merge``
    state); ``inv`` is its Invocation (its say, its environment); ``ctx``
    its deadline; ``engine`` the scope engine the verification step uses.

    Answers "" when every entry reached a final state — a red one
    included, the merge gate stays green — and why the run is not judged
    otherwise (the deadline interrupted a verification, or one could not
    run): exit 2, the entries left pending for the re-run to resume.
    """
    names = {r.name for r in d.repos}
    pending = {n: e for n, e in read(capsule).items()
               if e.get("state") == STATE_PENDING and n in names}
    if not pending:
        return ""
    if not os.path.isfile(engine):
        return ("the scope engine %s cannot be resolved for a post-merge run: no such file"
                " (the shared tree's is <PF_SHARED_DIR>/scripts/verify-scope)" % engine)
    by_name = {r.name: r for r in d.repos}
    rem = ctx.remaining()
    r = runner.Runner(capsule, time.time() + (rem if rem is not None else 24 * 3600.0),
                      env=inv.env, deadline_what="the merge run's deadline",
                      command_timeout=DEFAULT_COMMAND_TIMEOUT / duration.SECOND)
    g = Git(ctx, getattr(inv, "env", None))
    not_judged: List[str] = []
    current: Any = None
    try:
        for name in sorted(pending):
            e = pending[name]
            current = by_name.get(name)
            inv.say("repos/%s: post-merge light verification of the landing %s"
                    % (name, gostr.short(str(e.get("merge_commit") or ""))))
            state, checks, why = _verify(capsule, name, e, g, inv, ctx, engine, r)
            if state:
                _settle(capsule, by_name.get(name), e, state, checks, why)
                _say_outcome(inv, name, e, state, why)
            else:
                not_judged.append(why)
    except _Interrupted as err:
        if current is not None:
            current.post_merge = "interrupted"
        not_judged.append(str(err))
    return "; ".join(not_judged)


def _say_outcome(inv: Any, name: str, e: Dict[str, Any], state: str, why: str) -> None:
    """The merge run's summary grows the landing's post-merge outcome."""
    bit = "repos/%s passed its post-merge light verification" % name
    if state == STATE_REVERTED:
        bit = ("repos/%s failed its post-merge light verification — reverted to %s (fix ticket %s)"
               % (name, gostr.short(str(e.get("pre_head") or "")), e.get("fix_ticket") or ""))
    elif state == STATE_REVERT_FAILED:
        bit = ("repos/%s failed its post-merge light verification and its revert lost its race — the baseline"
               " stands (fix ticket %s)" % (name, e.get("fix_ticket") or ""))
    elif state == STATE_SUPERSEDED:
        bit = ("repos/%s's optimistic landing was superseded before its post-merge verification (%s)"
               % (name, why))
    inv.summary = (inv.summary + "; " + bit) if inv.summary else bit


def _verify(capsule: str, name: str, e: Dict[str, Any], g: Git, inv: Any, ctx: Ctx,
            engine: str, r: runner.Runner) -> Tuple[str, List[Dict[str, Any]], str]:
    """One entry's verification: (its final state — "" when the run is
    not judged —, its checks, why; "" for the finals)."""
    r_dir = os.path.join(capsule, "repos", name)
    if not os.path.isdir(r_dir):
        return "", [], "repos/%s is not a task repo of the capsule %s" % (name, capsule)
    base = str(e.get("base") or "")
    mc = str(e.get("merge_commit") or "")
    if not base or not mc:
        return "", [], "its pending entry names no baseline or merge commit"
    try:
        g.fetch(r_dir, base)
        tip = g.rev(r_dir, "refs/remotes/origin/" + base)
    except GoError as err:
        return "", [], "repos/%s: fetching origin %s: %s" % (name, base, err)
    if tip != mc:
        return STATE_SUPERSEDED, [], "the baseline moved past the landing (now %s)" % gostr.short(tip)
    c = ctx.err()
    if c is not None:
        raise _Interrupted("repos/%s: the verification was interrupted (%s) before it could run" % (name, c))
    worktree = os.path.join(os.path.dirname(r_dir), ".pf-postmerge-%s" % name)
    # the worktree's cleanup never waits on the deadline (a run the
    # deadline interrupted leaves nothing behind for the re-run)
    bg = g.with_ctx(background())

    def _clean() -> None:
        try:
            bg.git(r_dir, "worktree", "remove", "--force", worktree)
        except GoError:
            pass
        try:
            bg.git(r_dir, "worktree", "prune")
        except GoError:
            pass

    _clean()
    try:
        g.git(r_dir, "worktree", "add", "--detach", worktree, mc)
    except GoError as err:
        return "", [], "repos/%s: the verification worktree could not be added: %s" % (name, err)
    try:
        pre_head = g.rev(worktree, mc + "^")
        e["pre_head"] = pre_head
        checks, why = _checks(name, worktree, pre_head, engine, r, logs_dir(capsule, name))
        if why:
            return "", checks, "repos/%s: %s" % (name, why)
    finally:
        _clean()
    if not any(ch["status"] == "fail" for ch in checks):
        return STATE_PASSED, checks, ""
    state, why = _revert(name, r_dir, e, g)
    return state, checks, why


def _checks(name: str, worktree: str, base: str, engine: str, r: runner.Runner,
            log_dir: str) -> Tuple[List[Dict[str, Any]], str]:
    """The engine's light plan run over the worktree — the root's fast
    gates and scoped selection, the nested engine roots the changed paths
    reach included — and their outcomes; "" or why no check could be
    judged (an engine that answered nothing usable)."""
    checks: List[Dict[str, Any]] = []
    rep, why = _report(worktree, base, engine, r, log_dir)
    if why or rep is None:
        return checks, why or "the scope engine answered nothing usable"
    chosen, _ = choose(rep, TIER_LIGHT)
    for d in reached_roots(nested_roots(worktree), rep.paths or []):
        nrep, nwhy = _report(os.path.join(worktree, d), base, engine, r, log_dir)
        if nwhy or nrep is None:
            return checks, nwhy or "the scope engine answered nothing usable"
        nchosen, _ = choose(nrep, TIER_LIGHT)
        chosen += [EngineCommand(name=d + "/" + c.name, phase=c.phase,
                                 cmd="cd " + _quote(d) + " && " + c.cmd,
                                 requires_env=c.requires_env, requires_cmd=c.requires_cmd,
                                 timeout=c.timeout, report=c.report, rerun=c.rerun,
                                 source=c.source, dir=d, inner=c.cmd)
                   for c in nchosen]
    for c in chosen:
        why = r.unmet(c.requires_env, c.requires_cmd, worktree, None)
        if why:
            checks.append({"name": c.name, "cmd": c.cmd, "status": "skip", "why": why})
            continue
        try:
            t = duration.parse(trim_space(c.timeout)) / duration.SECOND
        except ValueError:
            t = 0.0
        er = r.exec(log_dir, runner.ExecSpec(argv=runner.bash_argv(c.cmd), dir=worktree,
                                             cwd=r.rel(worktree), timeout=t, private_tmp=True))
        if er.not_started or er.deadline_hit:
            raise _Interrupted("repos/%s: the verification was interrupted at %s (%s)"
                               % (name, c.name, r.deadline_note()))
        check: Dict[str, Any] = {"name": c.name, "cmd": c.cmd, "log": r.rel(er.log_path)}
        if er.exit == 0:
            check["status"] = "pass"
        else:
            check.update({"status": "fail", "exit": er.exit})
            if er.timed_out:
                check["timed_out"] = True
        if er.error:
            check["error"] = er.error
        checks.append(check)
    return checks, ""


def _report(worktree: str, base: str, engine: str, r: runner.Runner,
            log_dir: str) -> Tuple[Optional[EngineReport], str]:
    """The engine's light report over worktree, or why there is none. The
    plan is asked for ``--light --base`` explicitly: the post-merge run
    has no verified head of its own to measure against — the landing's
    predecessor is the base it names."""
    argv = engine_argv_of(engine) + ["--json", "--light", "--base", base]
    er = r.exec(log_dir, runner.ExecSpec(argv=argv, dir=worktree, cwd=r.rel(worktree),
                                         timeout=ENGINE_TIMEOUT / duration.SECOND, capture=True))
    if er.not_started or er.deadline_hit:
        raise _Interrupted("the scope engine could not run before %s" % r.deadline_note())
    if er.error:
        return None, "the scope engine %s could not start: %s" % (engine, er.error)
    if er.exit != 0:
        return None, "the scope engine exited %d: %s" % (er.exit, _tail(er.log_path))
    try:
        return decode_report(er.stdout), ""
    except ReportError as err:
        return None, "the scope engine's report is unreadable: %s" % err


def _quote(d: str) -> str:
    return "'" + d.replace("'", "'\\''") + "'"


def _revert(name: str, r_dir: str, e: Dict[str, Any], g: Git) -> Tuple[str, str]:
    """Restore the baseline to the landing's predecessor (the squash
    itself, never a revert commit): update-ref with the merge commit as
    its expected old value at a local non-bare origin, a force-with-lease
    push otherwise. (reverted, "") or (revert-failed, why the baseline
    stands — the revert lost its own race)."""
    base, mc, pre = str(e.get("base") or ""), str(e.get("merge_commit") or ""), str(e.get("pre_head") or "")
    kind = e.get("revert") if isinstance(e.get("revert"), dict) else {}
    if not isinstance(kind, dict):
        kind = {}
    try:
        if kind.get("kind") == "update-ref" and kind.get("source"):
            g.git(str(kind["source"]), "update-ref", "refs/heads/" + base, pre, mc)
        else:
            g.git(r_dir, "push", "--force-with-lease=refs/heads/%s:%s" % (base, mc),
                  "origin", "%s:refs/heads/%s" % (pre, base))
    except GoError as err:
        return STATE_REVERT_FAILED, "the revert lost its race — the baseline stands: %s" % err
    return STATE_REVERTED, ""


def _settle(capsule: str, r: Any, e: Dict[str, Any], state: str, checks: List[Dict[str, Any]],
            why: str) -> None:
    """One entry's final state: recorded in the entry (atomically, whole),
    the repo's post_merge mark, and the fix ticket a red one opens."""
    e["state"], e["why"], e["checks"] = state, why, checks
    e["updated_at"] = _stamp()
    if state in (STATE_REVERTED, STATE_REVERT_FAILED):
        e["fix_ticket"] = _fix_ticket(capsule, e, checks, why)
    entries = read(capsule)
    entries[str(e.get("repo") or "")] = e
    write(capsule, entries)
    if r is not None:
        r.post_merge = state


def _fix_ticket(capsule: str, e: Dict[str, Any], checks: List[Dict[str, Any]],
                revert_why: str) -> str:
    """The fix ticket of a red post-merge verification, appended to
    artifacts/merge/fix-ticket.md: the failing checks with their log
    tails, how to reproduce them, and the reverted commit — the four
    facts a fix ticket carries. Answers the ticket's capsule-relative
    path."""
    name = str(e.get("repo") or "")
    mc, pre = str(e.get("merge_commit") or ""), str(e.get("pre_head") or "")
    base = str(e.get("base") or "")
    # the pending entry carries it; an entry written before that field
    # existed falls back to the capsule's own name
    t = str(e.get("ticket") or ticket_of(capsule))
    if e.get("state") == STATE_REVERTED:
        outcome = ("was reverted: the baseline %s is restored to %s, the landing's"
                   " predecessor — as if the optimistic landing never happened." % (base, pre))
    else:
        outcome = ("could not be reverted (%s) — the baseline stands at the landing:"
                   " verify by hand and revert by hand." % revert_why.strip())
    out: List[str] = [
        "# Post-merge fix ticket (auto) — %s" % t,
        "",
        "Ticket: %s" % t,
        "",
        "The merge step's post-merge light verification failed for repos/%s: the" % name,
        "optimistic landing %s on %s %s" % (mc, base, outcome),
        "",
        "## Failing checks",
        "",
    ]
    for c in checks:
        if c.get("status") != "fail":
            continue
        out.append("- %s (exit %s, log %s):" % (c.get("name"), c.get("exit"), c.get("log")))
        for line in _tail(os.path.join(capsule, str(c.get("log") or ""))).splitlines():
            out.append("      " + line)
    out += [
        "",
        "## Reproduce",
        "",
        "    git worktree add --detach <path> %s" % mc,
        "    # the scope engine's light plan over that worktree (--light --base %s), then:" % pre,
    ]
    for c in checks:
        if c.get("status") == "fail":
            out.append("    (cd <worktree> && %s)" % c.get("cmd"))
    out += [
        "",
        "## Next",
        "",
        "A fix ticket lands this change on a fresh capsule (sync, verify,",
        "publish, merge); the verification step will judge it fully.",
        "",
        "A revert is recorded per repo while the work item is reverted whole:",
        "the re-land ticket filed from this one must name %s in its goal, and" % t,
        "its plan must account for that ticket alone —",
        "",
        "- re-landed: the new merge commit, or",
        "- superseded by a later work item: which one, and the commit carrying",
        "  the same change.",
        "",
        "Other work items reverted by the same run keep their own fix tickets;",
        "this one covers %s alone." % t,
        "",
    ]
    os.makedirs(os.path.dirname(fix_ticket_path(capsule)), exist_ok=True)
    with open(fix_ticket_path(capsule), "a", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    return os.path.relpath(fix_ticket_path(capsule), capsule)


def _tail(path: str, lines: int = 5) -> str:
    """The last lines of a log ("" when unreadable)."""
    try:
        with open(path, "rb") as f:
            body = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    return "\n".join(body[-lines:]).strip()
