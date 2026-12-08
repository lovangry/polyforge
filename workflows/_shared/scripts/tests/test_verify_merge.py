# carries: workflows/_shared/scripts/verify.py
"""verify.py's merged supplement calls: the vitest-shaped analysis
entries of one repo — the same words but for their test-file words —
merge into one call whose file list is the union of theirs minus what
the unit runs already covered (the difference set), sorted. The merged
call's check is `analysis:merged(<k>)` and names the entries it runs
and their files; every entry keeps its own check id: one that rides the
merged call, one whose files a unit run already covered reuses that
run's conclusion with `dedup_of`, and one whose marker no covering or
merged log proves fails (never a pass on another run's word). A single
entry whose whole file list survives judges exactly as before."""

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

# the fixture's vitest stand-in: one byte per execution, then every
# asked-for file's own marker.
VITEST = """#!/bin/sh
printf x >>"$COUNT_FILE"
for f in "$@"; do
  case "$f" in
    run) ;;
    tests/one.test.ts) echo ONE-PASS;;
    tests/two.test.ts) echo TWO-PASS;;
    tests/three.test.ts) echo THREE-PASS;;
  esac
done
"""
# the same call, red: the marker still shows, the exit does not pass.
VITEST_RED = VITEST + "exit 1\n"

ONE, TWO, THREE = "tests/one.test.ts", "tests/two.test.ts", "tests/three.test.ts"
ONE_M, TWO_M = "^ONE-PASS$", "^TWO-PASS$"


def vitest_argv(*files: str) -> List[str]:
    return ["sh", "vitest", "run"] + list(files)


def units_file(root: str, decls: List[Dict[str, Any]]) -> str:
    path = os.path.join(root, "units.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(decls, f)
    return path


def unit(uid: str, argv: List[str], marker: str = ONE_M) -> Dict[str, Any]:
    return {"id": uid, "impl_commit": "", "marker": marker,
            "run": {"repo": "app", "cwd": "", "argv": argv}}


def a_entry(aid: str, argv: List[str], file: str = ONE, marker: str = ONE_M) -> Dict[str, Any]:
    return {"id": aid, "repo": "app", "file": file, "cwd": ".",
            "argv": argv, "marker": marker, "why": "pins the changed behaviour"}


def analysis_file(fx: Fixture, doc: Dict[str, Any]) -> str:
    path = os.path.join(fx.capsule, "artifacts", "build", "change-analysis.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    return path


def merged_fixture(root: str, script: str = VITEST) -> Tuple[Fixture, str]:
    """The app repo (a change over base) with the vitest stand-in and its
    three test files, and the fake engine planning one fast command."""
    fx = Fixture(root, {"app": {"vitest": script,
                                ONE: "test('one', () => {});\n",
                                TWO: "test('two', () => {});\n",
                                THREE: "test('three', () => {});\n"}})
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
class MergeTest(unittest.TestCase):
    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = os.path.realpath(td.name)
        self.count = os.path.join(self.root, "counted")

    def doc(self, r: Run) -> Dict[str, Any]:
        self.assertIsNotNone(r.doc, "no result.json: %s\n%s" % (json.dumps(r.result, indent=1), r.stderr))
        assert r.doc is not None
        return r.doc

    def run_case(self, fx: Fixture, eng: str, units: str, analysis: str, count: str = "") -> Run:
        return run_verify(fx.capsule, eng, "--unit-runs", units, "--analysis", analysis,
                          env={"COUNT_FILE": count or self.count})

    def sub_root(self, name: str) -> str:
        path = os.path.join(self.root, name)
        os.makedirs(path, exist_ok=True)
        return path

    def records(self, doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        recs: Dict[str, Dict[str, Any]] = {}
        for rec in doc.get("analysis_runs", []):
            recs[rec["id"]] = rec
        return recs

    def test_entries_of_one_prefix_merge_into_one_call(self) -> None:
        """Three entries of the same words — one file, another file, and
        both files — run as one call: the merged check names the entries
        and the union of their files, and every entry keeps its own check
        id, riding the merged call's conclusion."""
        fx, eng = merged_fixture(self.root)
        units = units_file(self.root, [])
        path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE), file=ONE, marker=ONE_M),
                                           a_entry("a2", vitest_argv(TWO), file=TWO, marker=TWO_M),
                                           a_entry("a3", vitest_argv(ONE, TWO), file=ONE, marker=ONE_M)]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 0, r.result.get("summary"))
        self.assertEqual(executions(self.count), 1, "the merged call ran more than once")
        merged = r.check("app:analysis:merged(3)")
        self.assertEqual(merged["status"], "pass", merged)
        for aid in ("a1", "a2", "a3"):
            c = r.check("app:analysis:" + aid)
            self.assertEqual(c["status"], "pass", c)
            self.assertNotIn("dedup_of", c, c)
        recs = self.records(self.doc(r))
        m = recs["merged(3)"]
        self.assertEqual(m["argv"], vitest_argv(ONE, TWO), m)
        self.assertEqual(set(m["files"]), {ONE, TWO}, m)
        self.assertEqual(m["merged"], ["a1", "a2", "a3"], m)
        for aid in ("a1", "a2", "a3"):
            self.assertEqual(recs[aid].get("merged_into"), "app:analysis:merged(3)", recs[aid])
        # the report names every original id beside the merged one
        for name in ("app:analysis:a1", "app:analysis:a2", "app:analysis:a3", "app:analysis:merged(3)"):
            self.assertIn(name, r.report)

    def test_files_a_unit_run_covered_leave_the_supplement_call(self) -> None:
        """A unit run's files are the difference: the entry it fully
        covers reuses its conclusion (dedup_of, no execution of its own),
        and the merged call asks only for the files no unit run covered."""
        with self.subTest("the surviving entry runs as written"):
            root = self.sub_root("as-written")
            fx, eng = merged_fixture(root)
            units = units_file(root, [unit("u1", vitest_argv(ONE))])
            path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE)),
                                                a_entry("a2", vitest_argv(TWO), file=TWO, marker=TWO_M)]})
            r = self.run_case(fx, eng, units, path, count=os.path.join(root, "counted"))
            self.assertEqual(r.exit, 0, r.result.get("summary"))
            self.assertEqual(executions(os.path.join(root, "counted")), 2, "u1 and the one surviving entry")
            a1 = r.check("app:analysis:a1")
            self.assertEqual((a1["status"], a1.get("dedup_of")), ("pass", "app:unit-run:u1"), a1)
            a2 = r.check("app:analysis:a2")
            self.assertEqual(a2["status"], "pass", a2)
            self.assertNotIn("dedup_of", a2, a2)
            self.assertNotIn("app:analysis:merged", r.report)
        with self.subTest("the partly-covered entry rides a merged call of its remainder"):
            root = self.sub_root("remainder")
            fx, eng = merged_fixture(root)
            units = units_file(root, [unit("u1", vitest_argv(ONE))])
            path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE)),
                                                a_entry("a3", vitest_argv(ONE, TWO), file=ONE, marker=ONE_M)]})
            r = self.run_case(fx, eng, units, path, count=os.path.join(root, "counted"))
            self.assertEqual(r.exit, 0, r.result.get("summary"))
            self.assertEqual(executions(os.path.join(root, "counted")), 2, "u1 and the merged remainder")
            merged = r.check("app:analysis:merged(1)")
            self.assertEqual(merged["status"], "pass", merged)
            recs = self.records(self.doc(r))
            self.assertEqual(set(recs["merged(1)"]["files"]), {TWO}, recs["merged(1)"])
            self.assertEqual(recs["merged(1)"]["argv"], vitest_argv(TWO), recs["merged(1)"])
            self.assertEqual(recs["a3"].get("merged_into"), "app:analysis:merged(1)", recs["a3"])
            self.assertEqual(recs["a1"].get("dedup_of"), "app:unit-run:u1", recs["a1"])
            self.assertEqual(set(recs["a1"].get("covered_by", [])), {"app:unit-run:u1"}, recs["a1"])

    def test_full_coverage_runs_no_supplement_and_reuses_the_conclusions(self) -> None:
        """When the unit runs cover every listed file, no supplement
        executes: each entry reuses the covering run's conclusion, its
        own check and id still in the report."""
        fx, eng = merged_fixture(self.root)
        units = units_file(self.root, [unit("u1", vitest_argv(ONE)), unit("u2", vitest_argv(TWO), marker=TWO_M)])
        path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE)),
                                            a_entry("a2", vitest_argv(TWO), file=TWO, marker=TWO_M),
                                            a_entry("a3", vitest_argv(ONE, TWO), file=ONE, marker=ONE_M)]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 0, r.result.get("summary"))
        self.assertEqual(executions(self.count), 2, "the two unit runs and nothing else")
        self.assertNotIn("app:analysis:merged", r.report)
        recs = self.records(self.doc(r))
        self.assertEqual(recs["a1"].get("dedup_of"), "app:unit-run:u1", recs["a1"])
        self.assertEqual(recs["a2"].get("dedup_of"), "app:unit-run:u2", recs["a2"])
        self.assertEqual(recs["a3"].get("dedup_of"), "app:unit-run:u1", recs["a3"])
        self.assertEqual(set(recs["a3"].get("covered_by", [])), {"app:unit-run:u1", "app:unit-run:u2"}, recs["a3"])
        for aid in ("a1", "a2", "a3"):
            self.assertEqual(r.check("app:analysis:" + aid)["status"], "pass")

    def test_a_red_merged_call_fails_every_entry_it_runs(self) -> None:
        """A merged call that fails (and fails its one re-run) hands its
        failure to the entries it runs: red, but never run one by one."""
        fx, eng = merged_fixture(self.root, VITEST_RED)
        units = units_file(self.root, [])
        path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE)),
                                            a_entry("a2", vitest_argv(TWO), file=TWO, marker=TWO_M)]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 1, r.result.get("summary"))
        self.assertEqual(executions(self.count), 2, "the merged call and its single re-run")
        merged = r.check("app:analysis:merged(2)")
        self.assertEqual(merged["status"], "fail", merged)
        for aid in ("a1", "a2"):
            c = r.check("app:analysis:" + aid)
            self.assertEqual(c["status"], "fail", c)
            self.assertNotIn("dedup_of", c, c)
        recs = self.records(self.doc(r))
        for aid in ("a1", "a2"):
            self.assertEqual(recs[aid].get("merged_into"), "app:analysis:merged(2)", recs[aid])

    def test_an_unproven_marker_fails_the_entry_and_the_merged_call(self) -> None:
        """A merged call that passes proves only the entries whose
        markers its log shows: one it does not show fails (its own check
        and the merged call's), and nothing re-runs for it."""
        fx, eng = merged_fixture(self.root)
        units = units_file(self.root, [])
        path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE)),
                                            a_entry("a2", vitest_argv(TWO), file=TWO, marker="^NOPE$")]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 1, r.result.get("summary"))
        self.assertEqual(executions(self.count), 1, "the one merged call, nothing re-run for the marker")
        self.assertEqual(r.check("app:analysis:a1")["status"], "pass")
        a2 = r.check("app:analysis:a2")
        self.assertEqual(a2["status"], "fail", a2)
        self.assertIn("NOPE", a2.get("detail", ""), a2)
        self.assertEqual(r.check("app:analysis:merged(2)")["status"], "fail")

    def test_a_covered_entrys_unproven_marker_red_names_no_log_of_its_own(self) -> None:
        """A fully covered entry whose marker no covering log shows is the
        entry's own red — and its detail names no log, since nothing of
        its own ran (r1#7: the detail used to render `(log /)`."""
        fx, eng = merged_fixture(self.root)
        units = units_file(self.root, [unit("u1", vitest_argv(ONE))])
        path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE), marker="^NO-SUCH-MARKER$")]})
        r = self.run_case(fx, eng, units, path)
        self.assertNotEqual(r.exit, 0, r.result.get("summary"))
        self.assertEqual(executions(self.count), 1, "the unit run and nothing else")
        c = r.check("app:analysis:a1")
        self.assertEqual(c["status"], "fail", c)
        self.assertIn("never showed it", c["detail"], c["detail"])
        self.assertNotIn("(log /)", c["detail"], c["detail"])

    def test_a_single_entry_with_no_coverage_judges_as_before(self) -> None:
        """One entry whose whole file list survives is its own check, run
        as written — no merged call, no dedup_of."""
        fx, eng = merged_fixture(self.root)
        units = units_file(self.root, [])
        path = analysis_file(fx, {"tests": [a_entry("a1", vitest_argv(ONE, TWO))]})
        r = self.run_case(fx, eng, units, path)
        self.assertEqual(r.exit, 0, r.result.get("summary"))
        self.assertEqual(executions(self.count), 1)
        a1 = r.check("app:analysis:a1")
        self.assertEqual(a1["status"], "pass", a1)
        self.assertNotIn("dedup_of", a1, a1)
        self.assertNotIn("app:analysis:merged", r.report)


if __name__ == "__main__":
    unittest.main()
