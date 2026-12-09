# carries: workflows/_shared/scripts/pfstep/postmerge.py
"""The post-merge light verification of polyforge#50: a squash that
landed optimistically on a moved baseline is verified at its merge commit
(the scope engine's light plan against the landing's predecessor), a red
check reverts the baseline to that predecessor and opens a fix ticket
without failing the merge gate, and a crash between the landing and the
verification is resumed from the pending entry the landing wrote."""
import json
import os
import subprocess
import sys
import unittest
from typing import Any, Dict, List, Optional, cast

from .gitworld import GitCase, Repo, git, write
from .test_merge import merge
from pfstep import postmerge
from pfstep.gitmerge.ctx import Ctx

# The stub scope engine: it answers the light report the post-merge
# verification plans with, and records the arguments it was invoked with
# (the --base the plan was asked for) and how many times it ran.
STUB_ENGINE = '''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
out = os.environ.get("STUB_ARGV_OUT", "")
if out:
    with open(out, "a") as f:
        f.write(json.dumps(argv) + "\\n")
cmd = os.environ.get("STUB_CMD", "true")
scoped = os.environ.get("STUB_SCOPED_CMD", cmd)
report = {
    "schema": 1, "mode": "scoped", "stack": "stub", "conf": "",
    "conf_changed_in_diff": False,
    "paths": json.loads(os.environ.get("STUB_PATHS", "[]")),
    "commands": [
        {"name": "stub-fast", "phase": "fast", "cmd": cmd},
        {"name": "stub-scoped", "phase": "scoped", "cmd": scoped},
        {"name": "stub-full", "phase": "full", "cmd": cmd},
    ],
    "test_glob": [], "base_setup": [], "diagnostics": None, "e2e_selection": None,
}
print(json.dumps(report))
'''


class _Inv:
    """The invocation a post-merge run is said through."""

    def __init__(self, env: Optional[Dict[str, str]] = None) -> None:
        self.env = dict(os.environ if env is None else env)
        self.summary = ""
        self.said: List[str] = []

    def say(self, text: str) -> None:
        self.said.append(text)


class _Fixture(GitCase):
    """A no-forge repo published from a capsule clone whose optimistic
    landing is post-merge verified against a stub scope engine."""

    def fixture(self, bare: bool = False, nested: bool = False) -> Repo:
        owner = Repo(self.new_dir("owner"), {"edit": "one\n" + "middle\n" * 30 + "last\n"})
        if nested:
            write(owner.dir, {"nested/.polyforge/verify-scope.conf": "[verify-scope]\n",
                             "nested/nested.txt": "nested\n"})
            owner.git("add", "-A")
            owner.git("commit", "-qm", "the nested engine root")
        self.base = "main"
        source = owner.dir
        if bare:
            source = os.path.join(self.tmp, "bare.git")
            git(self.tmp, "clone", "--bare", owner.dir, source)
        self.owner, self.source = owner, source
        capsule = os.path.join(self.tmp, "repos", "app")
        git(self.tmp, "clone", source, capsule)
        git(capsule, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        git(capsule, "switch", "-c", "topic", "origin/main")
        self.capsule = capsule
        self.before = git(source, "rev-parse", "refs/heads/main")
        engine = os.path.join(self.tmp, "engine")
        with open(engine, "w", encoding="utf-8") as f:
            f.write(STUB_ENGINE)
        os.chmod(engine, 0o755)
        self.engine = engine
        self.argv_out = os.path.join(self.tmp, "stub-argv.jsonl")
        return owner

    def publish(self, files: Dict[str, str], title: str = "app: the change") -> Any:
        write(self.capsule, files)
        git(self.capsule, "add", "-A")
        git(self.capsule, "commit", "-qm", "verified")
        head = git(self.capsule, "rev-parse", "HEAD")
        git(self.capsule, "push", "-q", "origin", "HEAD:refs/heads/topic")
        return merge.MergeRepo(name="app", pr_url="", branch="topic", head=head,
                               published=head, dir=self.capsule, no_forge=True,
                               title=title, verified_base=self.before)

    def land(self, r: Any, optimistic: bool = True, expected: int = 0) -> Dict[str, Any]:
        inv = _Inv()
        ctx = merge.Ctx()
        details = merge.Details("", "")
        details.repos.append(r)
        code = merge.Merge(inv, merge.Git(ctx), ctx, optimistic, self.tmp).judge(details)
        self.assertEqual(code, expected, r.why)
        if expected == 0:
            self.assertEqual(r.how, "squash")
            self.assertEqual(git(self.source, "rev-parse", "refs/heads/main"), r.merge_commit)
        return cast(Dict[str, Any], details)

    def landed(self, files: Dict[str, str], **stub: str) -> Any:
        """The full optimistic landing: publish, drift, land, and the
        details its post-merge run is handed."""
        owner = self.fixture()
        r = self.publish(files)
        self.moved = owner.commit("drift on the baseline", {"drift.txt": "drift\n"})
        return self.land(r)

    def post(self, details: Any, ctx: Optional[Ctx] = None,
             stub: Optional[Dict[str, str]] = None) -> str:
        env = dict(os.environ)
        env.setdefault("STUB_ARGV_OUT", self.argv_out)
        if stub:
            env.update(stub)
        inv = _Inv(env=env)
        return postmerge.run(self.tmp, details, inv, ctx or Ctx(), self.engine)

    def record(self) -> Dict[str, Any]:
        with open(os.path.join(self.tmp, "artifacts", "merge", "post-merge.json")) as f:
            return cast(Dict[str, Any], json.load(f))

    def entry(self) -> Dict[str, Any]:
        return cast(Dict[str, Any], self.record()["repos"][0])

    def fix_ticket(self) -> str:
        with open(os.path.join(self.tmp, "artifacts", "merge", "fix-ticket.md")) as f:
            return f.read()

    def base_tip(self) -> str:
        return git(self.source, "rev-parse", "refs/heads/main")


class PostMergeRecordTest(_Fixture):
    """The pending entry a landing writes, and what it is verified into."""

    def test_no_record_without_an_optimistic_landing(self) -> None:
        self.fixture()
        r = self.publish({"ticket.txt": "ticket\n"})
        details = self.land(r)  # the baseline never moved: an ordinary squash
        self.assertEqual(r.mode, "")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "artifacts", "merge", "post-merge.json")))
        self.assertEqual(self.post(details), "")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "artifacts", "merge", "post-merge.json")))

    def test_mark_pending_writes_the_entry_the_resume_reads(self) -> None:
        postmerge.mark_pending(self.tmp, "app", "mc1", "main", "h1", "update-ref", "/src")
        e = self.entry()
        self.assertEqual(e["repo"], "app")
        self.assertEqual(e["state"], "pending")
        self.assertEqual(e["revert"], {"kind": "update-ref", "source": "/src"})
        # the newest landing of a repo wins: the same entry, rewritten
        postmerge.mark_pending(self.tmp, "app", "mc2", "main", "h2", "push", "")
        self.assertEqual(self.entry()["merge_commit"], "mc2")
        self.assertEqual(self.entry()["revert"], {"kind": "push", "source": ""})
        self.assertEqual(postmerge.read(self.tmp)["app"]["merge_commit"], "mc2")
        # a repo without a landing carries no entry — the resume reads
        # the newest landing of ITS OWN repo, never another one's
        self.assertNotIn("other", postmerge.read(self.tmp))

    def test_the_pending_entry_names_the_work_item_it_belongs_to(self) -> None:
        # a capsule directory names its work item; the fix ticket copies
        # it, so the re-land ticket filed from that ticket can say which
        # work item it re-lands
        self.assertEqual(postmerge.ticket_of("/x/capsules/cpm-for-legal-844"), "cpm-for-legal#844")
        self.assertEqual(postmerge.ticket_of("/x/capsules/team-points-7"), "team-points#7")
        # a quarantined capsule's suffixed directory still names the ticket
        self.assertEqual(postmerge.ticket_of("/x/capsules/cpm-for-legal-400.quarantined.dmx8g18641dk"),
                         "cpm-for-legal#400")
        # a name that carries no number answers itself
        self.assertEqual(postmerge.ticket_of("/tmp/cap_wi_hpZ396"), "cap_wi_hpZ396")
        capsule = os.path.join(self.tmp, "cpm-for-legal-844")
        postmerge.mark_pending(capsule, "app", "mc1", "main", "h1", "update-ref", "/src")
        self.assertEqual(postmerge.read(capsule)["app"]["ticket"], "cpm-for-legal#844")


class GreenPathTest(_Fixture):
    """A green check set: the landing stands, recorded passed."""

    def test_a_green_check_set_records_passed_and_leaves_the_landing(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        self.assertEqual(self.post(details), "")
        e = self.entry()
        self.assertEqual(e["state"], "passed")
        self.assertEqual(self.base_tip(), r.merge_commit)
        self.assertEqual(r.post_merge, "passed")
        self.assertEqual(merge.landing_of(details)["repos"][0]["post_merge"], "passed")
        # the light tier's own set ran: the fast gates and the scoped
        # selection, never the full tail
        self.assertEqual([c["name"] for c in e["checks"]], ["stub-fast", "stub-scoped"])
        self.assertEqual({c["status"] for c in e["checks"]}, {"pass"})

    def test_the_engine_plans_light_against_the_landing_s_predecessor(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        self.assertEqual(self.post(details), "")
        with open(self.argv_out) as f:
            calls = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(calls, [["--json", "--light", "--base", self.moved]])
        self.assertEqual(git(self.owner.dir, "rev-parse", r.merge_commit + "^"), self.moved)

    def test_the_nested_roots_join_the_check_set(self) -> None:
        self.fixture(nested=True)
        r = self.publish({"ticket.txt": "ticket\n"})
        self.moved = self.owner.commit("drift on the baseline", {"drift.txt": "drift\n"})
        details = self.land(r)
        self.assertEqual(self.post(details, stub={"STUB_PATHS": '["nested/nested.txt"]'}), "")
        e = self.entry()
        self.assertEqual([c["name"] for c in e["checks"]], ["stub-fast", "stub-scoped", "nested/stub-fast", "nested/stub-scoped"])
        with open(self.argv_out) as f:
            calls = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(calls), 2)  # the root and the nested root
        self.assertEqual(calls[1][-1], self.moved)


class RedRevertTest(_Fixture):
    """A red check set: the baseline reverts to the predecessor, a fix
    ticket opens, the merge gate stays green."""

    RED = "echo postmerge-boom; false"

    def test_a_red_check_reverts_the_baseline(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        # the merge gate stays green: a red post-merge is not a refusal
        self.assertEqual(self.post(details, stub={"STUB_CMD": self.RED}), "")
        e = self.entry()
        self.assertEqual(e["state"], "reverted")
        self.assertEqual(self.base_tip(), self.moved)
        self.assertEqual(r.post_merge, "reverted")
        failing = [c for c in e["checks"] if c["status"] == "fail"]
        self.assertEqual([c["name"] for c in failing], ["stub-fast", "stub-scoped"])
        self.assertEqual({c["exit"] for c in failing}, {1})
        self.assertTrue(all(c["log"] for c in failing))

    def test_the_fix_ticket_carries_the_four_facts(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        self.assertEqual(self.post(details, stub={"STUB_CMD": self.RED}), "")
        ticket = self.fix_ticket()
        # the work item it reverts, first of all — the re-land ticket
        # reads it from here and must name it in its goal
        self.assertIn("Ticket: ", ticket)
        # the failing checks' names
        self.assertIn("stub-fast", ticket)
        # the log tail of a failing check
        self.assertIn("postmerge-boom", ticket)
        # the reverted commit and what it was restored to
        self.assertIn(r.merge_commit, ticket)
        self.assertIn(self.moved, ticket)
        # how to reproduce
        self.assertIn("--light --base %s" % self.moved, ticket)

    def test_the_revert_of_a_bare_origin_restores_the_predecessor(self) -> None:
        self.fixture(bare=True)
        r = self.publish({"ticket.txt": "ticket\n"})
        self.moved = self.owner.commit("drift on the baseline", {"drift.txt": "drift\n"})
        git(self.owner.dir, "push", "-q", self.source, "refs/heads/main:refs/heads/main")
        details = self.land(r)
        self.assertEqual(self.post(details, stub={"STUB_CMD": self.RED}), "")
        self.assertEqual(self.entry()["state"], "reverted")
        self.assertEqual(self.base_tip(), self.moved)

    def test_a_revert_that_loses_its_race_leaves_the_baseline_and_alarms(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        # the failing check itself moves the baseline, so the revert's
        # compare-and-swap finds a newer tip than the landing
        drift = ("git -C %s -c user.name=dr -c user.email=dr@dr commit --allow-empty -qm raced; "
                 "echo postmerge-boom; false" % self.source)
        self.assertEqual(self.post(details, stub={"STUB_CMD": drift}), "")
        e = self.entry()
        self.assertEqual(e["state"], "revert-failed")
        self.assertNotEqual(self.base_tip(), self.moved)
        self.assertNotEqual(self.base_tip(), r.merge_commit)
        self.assertIn("revert", self.fix_ticket())
        self.assertEqual(r.post_merge, "revert-failed")


class PendingResumeTest(_Fixture):
    """The crash window: the pending entry a crashed run leaves behind."""

    def test_a_pending_entry_resumes_after_a_crash(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        # the crash: no post-merge run happened, the entry stays pending
        self.assertEqual(self.entry()["state"], "pending")
        # the re-run takes the landing by the landing rules (merged), and
        # the post-merge run verifies what the entry names
        again = merge.MergeRepo(name="app", pr_url="", branch="topic", head=r.head,
                               published=r.head, dir=self.capsule, no_forge=True,
                               how="merged", merge_commit=r.merge_commit)
        rerun = merge.Details("", "")
        rerun.repos.append(again)
        self.assertEqual(self.post(rerun), "")
        self.assertEqual(self.entry()["state"], "passed")
        self.assertEqual(again.post_merge, "passed")
        # the landing was not taken again: the baseline still sits at it
        self.assertEqual(self.base_tip(), r.merge_commit)

    def test_a_superseded_landing_is_not_verified(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        # the crash, then the baseline moved on past the landing
        git(self.source, "commit", "--allow-empty", "-qm", "raced on")
        raced = git(self.source, "rev-parse", "refs/heads/main")
        self.assertEqual(self.post(details), "")
        e = self.entry()
        self.assertEqual(e["state"], "superseded")
        self.assertIn(raced[:12], e["why"])
        # the engine was never asked for a plan
        self.assertFalse(os.path.exists(self.argv_out))
        self.assertEqual(r.post_merge, "superseded")


class InterruptedTest(_Fixture):
    """A verification the deadline interrupts: the entry stays pending and
    the merge run reports itself not judged."""

    def test_a_deadline_interrupted_verification_stays_pending(self) -> None:
        details = self.landed({"ticket.txt": "ticket\n"})
        r = details.repos[0]
        why = self.post(details, ctx=merge.Ctx(2.0), stub={"STUB_CMD": "sleep 30"})
        self.assertIn("interrupted", why)
        # the entry keeps its pending state for the re-run to resume
        self.assertEqual(self.entry()["state"], "pending")
        self.assertEqual(r.post_merge, "interrupted")
        self.assertEqual(self.post(details, stub={"STUB_CMD": "true"}), "")
        self.assertEqual(self.entry()["state"], "passed")
        self.assertEqual(self.base_tip(), r.merge_commit)


class WiringTest(_Fixture):
    """The merge step itself runs the post-merge verification."""

    def capsule_fixture(self) -> Any:
        shared = os.path.join(self.tmp, "shared", "scripts")
        os.makedirs(shared, exist_ok=True)
        engine = os.path.join(shared, "verify-scope")
        with open(engine, "w", encoding="utf-8") as f:
            f.write(STUB_ENGINE)
        os.chmod(engine, 0o755)
        r = self.publish({"ticket.txt": "ticket\n"})
        self.moved = self.owner.commit("drift on the baseline", {"drift.txt": "drift\n"})
        write(self.tmp, {
            "publish.json": json.dumps({"repos": [{"name": "app", "branch": "topic", "pr_url": "",
                                                   "head": r.head, "no_forge": True,
                                                   "title": "app: the change"}]}),
            "verified.json": json.dumps({"schema": "pf-step-result/1", "heads": {"app": r.head},
                                         "details": {"repos": [{"name": "app", "base": self.before}]}}),
            "runtime-state/work-item.json": json.dumps({"id": "wi_x", "slug": "app#1"}),
        })
        return r

    def run_merge(self, extra: Dict[str, str]) -> Any:
        out = os.path.join(self.tmp, "result.json")
        landing = os.path.join(self.tmp, "landing.json")
        e = dict(os.environ)
        e["PF_SHARED_DIR"] = os.path.join(self.tmp, "shared")
        e["STUB_ARGV_OUT"] = self.argv_out
        e.update(extra)
        proc = subprocess.run([sys.executable, cast(str, merge.__file__), "--capsule", self.tmp,
                               "--publish", os.path.join(self.tmp, "publish.json"),
                               "--verified", os.path.join(self.tmp, "verified.json"),
                               "--landing-out", landing, "--json", "--out", out],
                              capture_output=True, text=True, env=e)
        res = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else None
        return proc, res, landing

    def test_the_step_verifies_a_green_landing_and_records_it(self) -> None:
        self.fixture()
        r = self.capsule_fixture()
        proc, res, landing = self.run_merge({"PF_MERGE_OPTIMISTIC": "on"})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        assert res is not None
        with open(landing) as f:
            rec = json.load(f)["repos"][0]
        self.assertEqual(rec["mode"], "optimistic")
        self.assertEqual(rec["post_merge"], "passed")
        self.assertEqual(self.entry()["state"], "passed")
        self.assertEqual(self.base_tip(), rec["merge_commit"])
        self.assertIn("passed its post-merge light verification", res["summary"])

    def test_a_red_landing_reverts_and_keeps_the_gate_green(self) -> None:
        self.fixture()
        r = self.capsule_fixture()
        proc, res, landing = self.run_merge({"PF_MERGE_OPTIMISTIC": "on",
                                            "STUB_CMD": RedRevertTest.RED})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        assert res is not None
        with open(landing) as f:
            rec = json.load(f)["repos"][0]
        self.assertEqual(rec["post_merge"], "reverted")
        self.assertEqual(self.base_tip(), self.moved)
        self.assertIn("Post-merge fix ticket", self.fix_ticket())
        self.assertIn("failed its post-merge light verification", res["summary"])
        self.assertIn("reverted", res["summary"])


if __name__ == "__main__":
    import unittest
    unittest.main()
