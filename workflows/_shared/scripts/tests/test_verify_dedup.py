# carries: workflows/_shared/scripts/verify.py
"""verify.py's identical-argv dedup: within one repo a recorded run (a
unit run or an analysis supplement) whose argv is exactly one already
run there does not run again — it reuses that run's conclusion when its
own marker is proven by that run's log, or when the identical run
failed, and its check and record carry `dedup_of`; every original check
id stays visible. A marker the earlier log does not prove forces the
run's own execution (never a pass on another test's word), and repos do
not share runs: the same argv in two repos runs once in each. The
shapes without an analysis, with a single unit, and with several repos
judge the same as before."""

import json
import os
import tempfile
import unittest
from typing import Any, Dict, List, Tuple

from .verifyfix import (
    HAVE_BASH,
    HAVE_GIT,
    Fixture,
    Run,
    cmd_of,
    fake_engine,
    report,
    run_verify,
)

# the run's script: one byte per execution in $COUNT_FILE, then the marker.
COUNT_RUN = 'printf x >>"$COUNT_FILE"; echo UNIT-PASS'
RED_RUN = 'printf x >>"$COUNT_FILE"; echo UNIT-PASS; exit 1'

ARGV = ["bash", "-c", COUNT_RUN]
RED_ARGV = ["bash", "-c", RED_RUN]


def units_file(root: str, decls: List[Dict[str, Any]]) -> str:
    path = os.path.join(root, "units.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(decls, f)
    return path


def unit(uid: str, argv: List[str], repo: str = "app") -> Dict[str, Any]:
    return {"id": uid, "impl_commit": "", "marker": "^UNIT-PASS$",
            "run": {"repo": repo, "cwd": "", "argv": argv}}


def a_entry(aid: str, argv: List[str], repo: str = "app", marker: str = "^UNIT-PASS$") -> Dict[str, Any]:
    return {"id": aid, "repo": repo, "file": "tests/test_a.py", "cwd": ".",
            "argv": argv, "marker": marker, "why": "pins the changed behaviour"}


def analysis_file(fx: Fixture, doc: Dict[str, Any]) -> str:
    path = os.path.join(fx.capsule, "artifacts", "build", "change-analysis.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return path


def counted_fixture(root: str) -> Tuple[Fixture, str]:
    """The app repo (a change over base) whose engine plans one fast
    command, and the fake engine answering it."""
    fx = Fixture(root, {"app": {"tests/test_a.py": "def test_ok():\n"}})
    fx.commit_in_repo("app", {"lib/x.py": "x = 2\n"}, "feature")
    eng = fake_engine(root, {"app": report("scoped", cmd_of("gate", "fast", "echo plan-ok"))})
    return fx, eng


def executions(path: str) -> int:
    """How many times the counted run executed (its bytes in path)."""
    try:
        with open(path, encoding="utf-8") as f:
            return len(f.read())
    except OSError:
        return 0


@unittest.skipUnless(HAVE_GIT and HAVE_BASH, "git and bash are required")
class DedupTest(unittest.TestCase):
    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = os.path.realpath(td.name)
        self.count = os.path.join(self.root, "counted")

    def doc(self, r: Run) -> Dict[str, Any]:
        self.assertIsNotNone(r.doc, "no result.json: %s\n%s" % (json.dumps(r.result, indent=1), r.stderr))
        assert r.doc is not None
        return r.doc

    def run_case(self, fx: Fixture, eng: str, units: str, analysis: str = "", count: str = "") -> Run:
        extra = ["--analysis", analysis] if analysis else []
        return run_verify(fx.capsule, eng, "--unit-runs", units, *extra, env={"COUNT_FILE": count or self.count})

    def sub_root(self, name: str) -> str:
        """A fresh subdirectory of the test's root (subtests need one each)."""
        path = os.path.join(self.root, name)
        os.makedirs(path, exist_ok=True)
        return path

    def test_identical_argv_runs_once_and_is_recorded_as_dedup(self) -> None:
        """Two unit runs with the same argv and an analysis entry with it
        too: the run executes once, the others reuse its conclusion with
        `dedup_of`, and every original check id stays in the report."""
        fx, eng = counted_fixture(self.root)
        units = units_file(self.root, [unit("u1", ARGV), unit("u2", ARGV)])
        path = analysis_file(fx, {"tests": [a_entry("a1", ARGV)]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 0, r.result.get("summary"))
        self.assertEqual(executions(self.count), 1, "the identical argv ran more than once")
        self.assertEqual(r.check("app:gate")["status"], "pass")
        first = r.check("app:unit-run:u1")
        self.assertEqual(first["status"], "pass", first)
        self.assertNotIn("dedup_of", first)
        for name, whose in (("app:unit-run:u2", "app:unit-run:u1"), ("app:analysis:a1", "app:unit-run:u1")):
            c = r.check(name)
            self.assertEqual(c["status"], "pass", c)
            self.assertEqual(c.get("dedup_of"), whose, c)
        # the records carry it too, and the report names every original id
        doc = self.doc(r)
        recs = {rec["id"]: rec for rec in doc.get("unit_runs", [])} | {rec["id"]: rec for rec in doc.get("analysis_runs", [])}
        self.assertEqual(recs["u2"].get("dedup_of"), "app:unit-run:u1")
        self.assertEqual(recs["a1"].get("dedup_of"), "app:unit-run:u1")
        for name in ("app:unit-run:u1", "app:unit-run:u2", "app:analysis:a1"):
            self.assertIn(name, r.report)

    def test_no_reuse_when_the_markers_log_does_not_prove_it(self) -> None:
        """A duplicate whose marker the earlier log does not match runs
        itself: never a pass on another run's word."""
        fx, eng = counted_fixture(self.root)
        units = units_file(self.root, [unit("u1", ARGV)])
        path = analysis_file(fx, {"tests": [a_entry("a1", ARGV, marker="^NOPE$")]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 1, r.result.get("summary"))
        self.assertEqual(executions(self.count), 3, "u1 once, a1 itself and its re-run")
        a = r.check("app:analysis:a1")
        self.assertEqual(a["status"], "fail", a)
        self.assertIn("NOPE", a.get("detail", ""), a)
        self.assertNotIn("dedup_of", a)

    def test_identical_red_reuses_the_failure_without_running(self) -> None:
        """An identical run that failed hands its failure to the
        duplicates: they neither execute nor re-run."""
        fx, eng = counted_fixture(self.root)
        units = units_file(self.root, [unit("u1", RED_ARGV), unit("u2", RED_ARGV)])
        path = analysis_file(fx, {"tests": [a_entry("a1", RED_ARGV)]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 1, r.result.get("summary"))
        self.assertEqual(executions(self.count), 2, "u1 itself and its single re-run; the duplicates none")
        for name in ("app:unit-run:u2", "app:analysis:a1"):
            c = r.check(name)
            self.assertEqual(c["status"], "fail", c)
            self.assertEqual(c.get("dedup_of"), "app:unit-run:u1", c)

    def test_the_shapes_without_analysis_single_unit_and_several_repos(self) -> None:
        """No analysis supplement and one unit run judge as before; one
        unit beside one supplement with a different argv both run; the
        same argv in two repos runs once in each (repos share no runs)."""
        with self.subTest("no analysis, single unit"):
            root = self.sub_root("none")
            fx, eng = counted_fixture(root)
            units = units_file(root, [unit("u1", ARGV)])
            r = self.run_case(fx, eng, units, count=os.path.join(root, "counted"))
            self.assertEqual(r.exit, 0, r.result.get("summary"))
            self.assertEqual(r.check("app:unit-run:u1")["status"], "pass")
            self.assertEqual(executions(os.path.join(root, "counted")), 1)
        with self.subTest("single unit beside a different supplement"):
            root = self.sub_root("beside")
            fx, eng = counted_fixture(root)
            units = units_file(root, [unit("u1", ARGV)])
            path = analysis_file(fx, {"tests": [a_entry("a1", ["bash", "-c", 'printf y >>"$COUNT_FILE"; echo UNIT-PASS'])]})
            r = self.run_case(fx, eng, units, path, count=os.path.join(root, "counted"))
            self.assertEqual(r.exit, 0, r.result.get("summary"))
            for name in ("app:unit-run:u1", "app:analysis:a1"):
                c = r.check(name)
                self.assertEqual(c["status"], "pass", c)
                self.assertNotIn("dedup_of", c)
            self.assertEqual(executions(os.path.join(root, "counted")), 2)
        with self.subTest("two repos with the same argv"):
            root = self.sub_root("multi")
            fx = Fixture(root, {"app": {"tests/test_a.py": "def test_ok():\n"},
                               "web": {"tests/test_a.py": "def test_ok():\n"}})
            fx.commit_in_repo("app", {"lib/x.py": "x = 2\n"}, "feature")
            fx.commit_in_repo("web", {"lib/y.py": "y = 3\n"}, "feature")
            eng = fake_engine(root, {
                "app": report("scoped", cmd_of("gate", "fast", "echo plan-ok")),
                "web": report("scoped", cmd_of("gate", "fast", "echo plan-ok")),
            })
            units = units_file(root, [unit("u1", ARGV), unit("w1", ARGV, repo="web")])
            path = analysis_file(fx, {"tests": [a_entry("a1", ARGV), a_entry("b1", ARGV, repo="web")]})
            r = self.run_case(fx, eng, units, path, count=os.path.join(root, "counted"))
            self.assertEqual(r.exit, 0, r.result.get("summary"))
            self.assertEqual(executions(os.path.join(root, "counted")), 2, "once per repo, never across")
            self.assertEqual(r.check("app:analysis:a1").get("dedup_of"), "app:unit-run:u1")
            self.assertEqual(r.check("web:analysis:b1").get("dedup_of"), "web:unit-run:w1")
            self.assertNotIn("dedup_of", r.check("web:unit-run:w1"))


if __name__ == "__main__":
    unittest.main()
