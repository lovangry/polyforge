# carries: workflows/_shared/scripts/merge.py
"""The optimistic landing of polyforge#50: a default branch that moved
since verification takes the squash directly when the move touches no
file of this ticket — judged per work item by the daemon-injected switch,
landed by a compare-and-swap on the baseline, and refused with today's
exact words otherwise."""
import importlib.util  # noqa: F401 (kept for parity with the sibling merge tests)
import json
import os
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

from .gitworld import GitCase, Repo, git, write
from .test_merge import merge
from pfstep.gitmerge.git import PR


class OptimisticSwitchTest(unittest.TestCase):
    """The switch's three states and the slug the whitelist judges."""

    def test_off_by_default(self) -> None:
        self.assertFalse(merge.optimistic_allowed({}, "app#1"))
        self.assertFalse(merge.optimistic_allowed({merge.ENV_OPTIMISTIC: "off"}, "app#1"))
        self.assertFalse(merge.optimistic_allowed({merge.ENV_OPTIMISTIC: "anything-else"}, "app#1"))

    def test_on_allows_every_work_item(self) -> None:
        self.assertTrue(merge.optimistic_allowed({merge.ENV_OPTIMISTIC: "on"}, "app#1"))
        self.assertTrue(merge.optimistic_allowed({merge.ENV_OPTIMISTIC: "on"}, ""))

    def test_whitelist_judges_the_work_item_slug(self) -> None:
        env = {merge.ENV_OPTIMISTIC: "whitelist", merge.ENV_OPTIMISTIC_WHITELIST: " app#1 , other#2 "}
        self.assertTrue(merge.optimistic_allowed(env, "app#1"))
        self.assertTrue(merge.optimistic_allowed(env, "other#2"))
        self.assertFalse(merge.optimistic_allowed(env, "app#2"))
        self.assertFalse(merge.optimistic_allowed(env, ""))

    def test_the_slug_is_read_from_runtime_state(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pf-optimistic-") as d:
            write(d, {"runtime-state/work-item.json": json.dumps({"id": "wi_x", "slug": "polyforge#50"})})
            self.assertEqual(merge.work_item_slug(d), "polyforge#50")
            self.assertEqual(merge.work_item_slug(os.path.join(d, "absent")), "")

    def test_the_reason_is_three_valued(self) -> None:
        self.assertEqual(merge.default_branch_update_reason("b1", "b1", True), "")
        self.assertEqual(merge.default_branch_update_reason("b1", "b1"), "")
        # the sentinel: the base moved and this work item lands optimistically
        self.assertEqual(merge.default_branch_update_reason("b1", "b2", True), merge.MODE_OPTIMISTIC)
        # without it, today's words exactly (the two-arg call keeps them)
        self.assertEqual(merge.default_branch_update_reason("b1", "b2", False),
                         merge.default_branch_update_reason("b1", "b2"))
        self.assertIn("default branch moved since verification",
                      merge.default_branch_update_reason("b1", "b2"))


class _DiffGit:
    """A git stub answering the intersection's two diff calls."""

    def __init__(self, moved_files: List[str], ticket_files: List[str]) -> None:
        self.moved_files, self.ticket_files = moved_files, ticket_files
        self.diffs: List[Any] = []

    def git(self, cwd: str, *args: str) -> str:
        if args[:2] == ("diff", "--name-only"):
            self.diffs.append(args)
            return "\n".join(self.moved_files if args[3] == "c2" else self.ticket_files) + "\n"
        raise AssertionError(args)


class OptimisticReasonTest(unittest.TestCase):
    """The judgement core: the intersection decides, r.mode records it."""

    def _repo(self, **kw: Any) -> Any:
        base = dict(name="app", pr_url="", branch="topic", head="h2", published="h2",
                    dir="/tmp/app", no_forge=True, base="main", verified_base="v1")
        base.update(kw)
        return merge.MergeRepo(**base)

    def test_no_intersection_lands_optimistically(self) -> None:
        r = self._repo()
        g = _DiffGit(["moved.txt"], ["ticket.txt"])
        self.assertEqual(merge.optimistic_reason(g, r, "c2", True), "")
        self.assertEqual(r.mode, merge.MODE_OPTIMISTIC)
        self.assertEqual(g.diffs, [("diff", "--name-only", "v1", "c2"), ("diff", "--name-only", "v1", "h2")])

    def test_an_intersection_refuses_with_today_s_words(self) -> None:
        r = self._repo()
        g = _DiffGit(["ticket.txt"], ["ticket.txt"])
        self.assertEqual(merge.optimistic_reason(g, r, "c2", True),
                         merge.default_branch_update_reason("v1", "c2"))
        self.assertEqual(r.mode, "")

    def test_the_switch_off_refuses_before_any_diff(self) -> None:
        r = self._repo()
        g = _DiffGit(["moved.txt"], ["ticket.txt"])
        self.assertEqual(merge.optimistic_reason(g, r, "c2", False),
                         merge.default_branch_update_reason("v1", "c2"))
        self.assertEqual(r.mode, "")
        self.assertEqual(g.diffs, [])

    def test_an_unmoved_baseline_lands_without_the_intersection(self) -> None:
        r = self._repo()
        g = _DiffGit([], [])
        self.assertEqual(merge.optimistic_reason(g, r, "v1", True), "")
        self.assertEqual(r.mode, "")


class ModeRecordTest(unittest.TestCase):
    def test_the_landing_record_marks_an_optimistic_landing(self) -> None:
        r = merge.MergeRepo(name="app", pr_url="", branch="topic", head="h", published="h", dir="/tmp/app",
                            no_forge=True, how=merge.HOW_SQUASH, merge_commit="m", mode=merge.MODE_OPTIMISTIC)
        d = merge.Details("p.json", "v.json")
        d.repos.append(r)
        rec = merge.landing_of(d)["repos"][0]
        self.assertEqual(rec["mode"], "optimistic")
        self.assertEqual(r.to_dict()["mode"], "optimistic")

    def test_an_ordinary_landing_carries_no_mode_key(self) -> None:
        r = merge.MergeRepo(name="app", pr_url="", branch="topic", head="h", published="h", dir="/tmp/app",
                            no_forge=True, how=merge.HOW_SQUASH, merge_commit="m")
        d = merge.Details("p.json", "v.json")
        d.repos.append(r)
        rec = merge.landing_of(d)["repos"][0]
        self.assertNotIn("mode", rec)
        self.assertNotIn("mode", r.to_dict())


class ForgeJudgementTest(unittest.TestCase):
    """The forge's judgement point: the intersection is judged before the
    PR is asked to merge, and a shared file keeps today's refusal."""

    def _repo(self) -> Any:
        return merge.MergeRepo(name="app", pr_url="https://forge/app/pull/1", branch="topic",
                               head="h" * 40, published="h" * 40, dir="/tmp/app", verified_base="v" * 40)

    class FakeGit:
        def __init__(self, moved_files: List[str], ticket_files: List[str]) -> None:
            self.state = "OPEN"
            self.calls: List[Any] = []
            self.moved_files, self.ticket_files = moved_files, ticket_files

        def view_pr(self, cwd: str, url: str) -> Any:
            self.calls.append(("view_pr", url))
            pr = PR(state=self.state, base_ref_name="main", head_ref_name="topic",
                    merge_commit="m" * 40, title="app: the change")
            return pr

        def merge_pr(self, cwd: str, url: str, head: str) -> None:
            self.calls.append(("merge_pr", url))
            self.state = "MERGED"

        def fetch(self, cwd: str, *branches: str) -> None:
            self.calls.append(("fetch", branches))

        def remote_branch_contains(self, cwd: str, branch: str, commit: str) -> bool:
            return False

        def rev(self, cwd: str, ref: str) -> str:
            if ref.endswith("origin/topic"):
                return "h" * 40
            if ref.endswith("origin/main"):
                return "c" * 40
            raise AssertionError(ref)

        def default_branch(self, cwd: str) -> str:
            b = self.git(cwd, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD").strip()
            return b[len("origin/"):] if b.startswith("origin/") else b

        def git(self, cwd: str, *args: str) -> str:
            self.calls.append(("git", args))
            if args[:3] == ("symbolic-ref", "--quiet", "--short"):
                return "origin/main\n"
            if args[:2] == ("diff", "--name-only"):
                return "\n".join(self.moved_files if args[3] == "c" * 40 else self.ticket_files) + "\n"
            raise AssertionError(args)

    def _judge(self, g: Any, optimistic: bool = True) -> Any:
        r = self._repo()
        d = merge.Details("", "")
        d.repos.append(r)
        inv = type("I", (), {"say": lambda self, text: None})()
        ctx = merge.Ctx()
        code = merge.Merge(inv, g, ctx, optimistic).judge(d)
        return code, r, d

    def test_zero_intersection_lands_the_pr_optimistically(self) -> None:
        g = self.FakeGit(["moved.txt"], ["ticket.txt"])
        code, r, d = self._judge(g, True)
        self.assertEqual(code, 0, r.why)
        self.assertEqual((r.how, r.by_this_run, r.mode), (merge.HOW_SQUASH, True, merge.MODE_OPTIMISTIC))
        self.assertEqual(merge.landing_of(d)["repos"][0]["mode"], "optimistic")
        # the intersection was judged before the PR was asked to merge
        kinds = [c[0] for c in g.calls]
        self.assertLess(kinds.index("git", kinds.index("fetch")), kinds.index("merge_pr"))

    def test_a_shared_file_refuses_before_the_merge(self) -> None:
        g = self.FakeGit(["ticket.txt"], ["ticket.txt"])
        code, r, _ = self._judge(g, True)
        self.assertEqual(code, 1)
        self.assertEqual(r.why, merge.default_branch_update_reason("v" * 40, "c" * 40))
        self.assertEqual(r.mode, "")
        self.assertNotIn("merge_pr", [c[0] for c in g.calls])

    def test_the_switch_off_keeps_today_s_refusal(self) -> None:
        g = self.FakeGit(["moved.txt"], ["ticket.txt"])
        code, r, _ = self._judge(g, False)
        self.assertEqual(code, 1)
        self.assertEqual(r.why, merge.default_branch_update_reason("v" * 40, "c" * 40))
        self.assertNotIn("merge_pr", [c[0] for c in g.calls])


class _LocalFixture(GitCase):
    """A no-forge repo published from a capsule clone, its baseline free to
    move under the landing (the shapes of test_merge_local's fixtures)."""

    def fixture(self, bare: bool = False, two_worktrees: bool = False, where: str = "") -> Any:
        owner = Repo(self.new_dir("owner"), {"edit": "one\n" + "middle\n" * 30 + "last\n", "other": "keep\n"})
        if two_worktrees:
            owner.git("branch", "-m", "master")
            owner.git("worktree", "add", "-b", "feat-cloud", os.path.join(self.tmp, "feature"))
            self.base = "feat-cloud"
        else:
            self.base = "main"
        source = owner.dir
        if bare:
            source = os.path.join(self.tmp, "bare.git")
            git(self.tmp, "clone", "--bare", owner.dir, source)
        self.owner, self.source = owner, source
        if where:
            os.makedirs(os.path.dirname(where), exist_ok=True)
        capsule = where or os.path.join(self.tmp, "capsule")
        git(self.tmp, "clone", source, capsule)
        git(capsule, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/" + self.base)
        git(capsule, "switch", "-c", "topic", "origin/" + self.base)
        self.capsule = capsule
        self.before = git(source, "rev-parse", "refs/heads/" + self.base)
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

    def land(self, r: Any, g: Any = None, optimistic: bool = True, expected: int = 0) -> Dict[str, Any]:
        inv = type("I", (), {"say": lambda self, text: None})()
        ctx = merge.Ctx()
        details = merge.Details("", "")
        details.repos.append(r)
        code = merge.Merge(inv, g or merge.Git(ctx), ctx, optimistic).judge(details)
        self.assertEqual(code, expected, r.why)
        if expected == 0:
            self.assertEqual(r.how, "squash")
            self.assertEqual(git(self.source, "rev-parse", "refs/heads/" + self.base), r.merge_commit)
        return cast(Dict[str, Any], merge.landing_of(details)["repos"][0])


class OptimisticLandingTest(_LocalFixture):
    """Zero intersection: the squash lands directly on the moved baseline."""

    def test_zero_intersection_lands_on_the_moved_baseline(self) -> None:
        owner = self.fixture()
        r = self.publish({"ticket.txt": "ticket\n"})
        moved = owner.commit("drift on the baseline", {"drift.txt": "drift\n"})
        rec = self.land(r)
        self.assertEqual(rec["mode"], "optimistic")
        self.assertEqual(r.mode, merge.MODE_OPTIMISTIC)
        # the merge commit's parent is the moved baseline, and the landing
        # carries both sides' files
        self.assertEqual(git(self.owner.dir, "rev-parse", r.merge_commit + "^"), moved)
        with open(os.path.join(self.owner.dir, "drift.txt")) as f:
            self.assertEqual(f.read(), "drift\n")
        with open(os.path.join(self.owner.dir, "ticket.txt")) as f:
            self.assertEqual(f.read(), "ticket\n")

    def test_an_intersection_keeps_today_s_refusal(self) -> None:
        owner = self.fixture()
        r = self.publish({"edit": "ticket\n"})
        owner.commit("the baseline edits the same file", {"edit": "baseline\n"})
        current = git(self.owner.dir, "rev-parse", "refs/heads/" + self.base)
        self.land(r, optimistic=True, expected=1)
        today = merge.default_branch_update_reason(self.before, current)
        self.assertEqual(r.why, today + " (no forge: sync, verify and publish again)")
        self.assertEqual(r.mode, "")
        self.assertEqual(git(self.source, "rev-parse", "refs/heads/" + self.base), current)

    def test_the_switch_off_is_byte_for_byte_today(self) -> None:
        owner = self.fixture()
        r = self.publish({"edit": "ticket\n"})
        owner.commit("the baseline edits the same file", {"edit": "baseline\n"})
        current = git(self.owner.dir, "rev-parse", "refs/heads/" + self.base)
        self.land(r, optimistic=False, expected=1)
        self.assertEqual(r.why,
                         "the default branch moved since verification (verified %s, now %s); "
                         "sync, verify and publish again (no forge: sync, verify and publish again)"
                         % (self.before[:12], current[:12]))
        self.assertEqual(git(self.source, "rev-parse", "refs/heads/" + self.base), current)

    def test_zero_intersection_on_a_bare_origin(self) -> None:
        self.fixture(bare=True)
        r = self.publish({"ticket.txt": "ticket\n"})
        moved = self.owner.commit("drift on the baseline", {"drift.txt": "drift\n"})
        git(self.owner.dir, "push", "-q", self.source, "refs/heads/main:refs/heads/main")
        rec = self.land(r)
        self.assertEqual(rec["mode"], "optimistic")
        self.assertEqual(git(self.source, "rev-parse", r.merge_commit + "^"), moved)


class RacingGit:
    """The real git with the baseline racing ahead under the landing's
    compare-and-swap: once, just before the CAS call, the baseline takes
    another zero-intersection commit (or a file-sharing one)."""

    def __init__(self, inner: Any, race: Callable[[], None]) -> None:
        self.inner, self.race, self.raced = inner, race, False

    def _maybe_race(self, args: Tuple[str, ...]) -> None:
        if (not self.raced and args and len(args) >= 2
                and args[0] in ("update-ref", "push")):
            self.raced = True
            self.race()

    def git(self, cwd: str, *args: str) -> str:
        self._maybe_race(args)
        return str(self.inner.git(cwd, *args))

    def fetch(self, cwd: str, *branches: str) -> None:
        self.inner.fetch(cwd, *branches)

    def rev(self, cwd: str, ref: str) -> str:
        return str(self.inner.rev(cwd, ref))

    def remote_branch_contains(self, cwd: str, branch: str, commit: str) -> bool:
        return bool(self.inner.remote_branch_contains(cwd, branch, commit))

    def default_branch(self, cwd: str) -> str:
        return str(self.inner.default_branch(cwd))


class CasRejudgeTest(_LocalFixture):
    """TOCTOU: a landing that loses its compare-and-swap is rejudged once
    against the newer baseline — landed there when the intersection is
    still empty, refused with today's words when it is not."""

    def test_a_lost_cas_rejudges_and_lands_on_the_newer_baseline(self) -> None:
        self.fixture(two_worktrees=True)
        r = self.publish({"ticket.txt": "ticket\n"})
        feature = os.path.join(self.tmp, "feature")
        write(feature, {"drift-1.txt": "one\n"})
        git(feature, "add", "-A")
        git(feature, "commit", "-qm", "drift 1")
        state = {"second": ""}

        def race() -> None:
            write(feature, {"drift-2.txt": "two\n"})
            git(feature, "add", "-A")
            git(feature, "commit", "-qm", "drift 2")
            state["second"] = git(feature, "rev-parse", "HEAD")

        g = RacingGit(merge.Git(merge.Ctx()), race)
        rec = self.land(r, g=g, optimistic=True)
        self.assertEqual(rec["mode"], "optimistic")
        # the landing sits on the newer baseline (the racing second drift),
        # not the one the judgement first saw: the merge commit's parent is
        # it, and its tree carries both drifts and the ticket
        self.assertEqual(git(self.owner.dir, "rev-parse", r.merge_commit + "^"), state["second"])
        mc = r.merge_commit
        for name, body in (("drift-1.txt", "one"), ("drift-2.txt", "two"), ("ticket.txt", "ticket")):
            self.assertEqual(git(self.owner.dir, "show", mc + ":" + name), body)
        # the temp worktree of the lost attempt is cleaned up
        self.assertEqual(len(self.owner.git("worktree", "list", "--porcelain").split("worktree ")) - 1, 2)

    def test_a_rejudge_that_finds_an_intersection_refuses(self) -> None:
        self.fixture(two_worktrees=True)
        r = self.publish({"ticket.txt": "ticket\n"})
        feature = os.path.join(self.tmp, "feature")
        write(feature, {"drift-1.txt": "one\n"})
        git(feature, "add", "-A")
        git(feature, "commit", "-qm", "drift 1")
        state = {"second": ""}

        def race() -> None:
            # the racing drift touches the ticket's file: the rejudge must
            # refuse rather than land an unverified intersection
            write(feature, {"ticket.txt": "raced\n"})
            git(feature, "add", "-A")
            git(feature, "commit", "-qm", "drift 2")
            state["second"] = git(feature, "rev-parse", "HEAD")

        g = RacingGit(merge.Git(merge.Ctx()), race)
        self.land(r, g=g, optimistic=True, expected=1)
        self.assertEqual(r.why, merge.default_branch_update_reason(self.before, state["second"]) +
                         " (no forge: sync, verify and publish again)")
        self.assertEqual(r.mode, "")
        self.assertEqual(git(self.owner.dir, "rev-parse", "refs/heads/feat-cloud"), state["second"])
        with open(os.path.join(self.tmp, "feature", "ticket.txt")) as f:
            self.assertEqual(f.read(), "raced\n")
        self.assertEqual(len(self.owner.git("worktree", "list", "--porcelain").split("worktree ")) - 1, 2)


class SwitchWiringTest(_LocalFixture):
    """The end-to-end switch: the daemon-injected environment and the work
    item's slug decide, through run(), whether the landing is optimistic."""

    def capsule_fixture(self) -> Any:
        r = self.publish({"ticket.txt": "ticket\n"})
        moved = self.owner.commit("drift on the baseline", {"drift.txt": "drift\n"})
        write(self.tmp, {
            "publish.json": json.dumps({"repos": [{"name": "app", "branch": "topic", "pr_url": "",
                                                      "head": r.head, "no_forge": True,
                                                      "title": "app: the change"}]}),
            "verified.json": json.dumps({"schema": "pf-step-result/1", "heads": {"app": r.head},
                                         "details": {"repos": [{"name": "app", "base": self.before}]}}),
            "runtime-state/work-item.json": json.dumps({"id": "wi_x", "slug": "app#1"}),
        })
        return r, moved

    def run_merge(self, env: Dict[str, str]) -> Any:
        out = os.path.join(self.tmp, "result.json")
        landing = os.path.join(self.tmp, "landing.json")
        e = dict(os.environ)
        e.update(env)
        proc = subprocess.run([sys.executable, cast(str, merge.__file__), "--capsule", self.tmp,
                               "--publish", os.path.join(self.tmp, "publish.json"),
                               "--verified", os.path.join(self.tmp, "verified.json"),
                               "--landing-out", landing, "--json", "--out", out],
                              capture_output=True, text=True, env=e)
        res = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else None
        return proc, res, landing

    def test_a_whitelisted_work_item_lands_on_the_moved_baseline(self) -> None:
        self.fixture(where=os.path.join(self.tmp, "repos", "app"))
        r, moved = self.capsule_fixture()
        proc, res, landing = self.run_merge({"PF_MERGE_OPTIMISTIC": "whitelist",
                                             "PF_MERGE_OPTIMISTIC_WHITELIST": "app#1"})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        assert res is not None
        with open(landing) as f:
            rec = json.load(f)["repos"][0]
        self.assertEqual(rec["mode"], "optimistic")
        self.assertEqual(git(self.owner.dir, "rev-parse", rec["merge_commit"] + "^"), moved)
        with open(os.path.join(self.owner.dir, "ticket.txt")) as f:
            self.assertEqual(f.read(), "ticket\n")

    def test_an_unlisted_work_item_is_refused_as_today(self) -> None:
        self.fixture(where=os.path.join(self.tmp, "repos", "app"))
        r, moved = self.capsule_fixture()
        proc, res, landing = self.run_merge({"PF_MERGE_OPTIMISTIC": "whitelist",
                                             "PF_MERGE_OPTIMISTIC_WHITELIST": "other#9"})
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        assert res is not None
        self.assertIn("default branch moved since verification", res["summary"])
        self.assertFalse(os.path.exists(landing))
        self.assertEqual(git(self.owner.dir, "rev-parse", "refs/heads/main"), moved)

    def test_no_environment_refuses_as_today(self) -> None:
        self.fixture(where=os.path.join(self.tmp, "repos", "app"))
        r, moved = self.capsule_fixture()
        proc, res, landing = self.run_merge({})
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        assert res is not None
        self.assertIn("default branch moved since verification", res["summary"])
        self.assertFalse(os.path.exists(landing))
        self.assertEqual(git(self.owner.dir, "rev-parse", "refs/heads/main"), moved)


if __name__ == "__main__":
    import unittest
    unittest.main()
