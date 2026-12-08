# carries: workflows/_shared/scripts/verify-scope
# carries: workflows/_shared/scripts/verify.py
# carries: workflows/_shared/scripts/fast_checks.py
"""verify.py, fast_checks.py and the scope engine's diff-base injection
(polyforge#51): a conf command can carry the run's diff base — the
``{base}`` placeholder, expanded to the base sha in the engine's reported
command strings (so it runs on the host and in a container alike), and the
``PF_VERIFY_BASE`` variable of every host command — so a diff-based gate
(``lint-diff``) asks git for this ticket's changed files only, never the
branch default's whole diff (#805's 3401-file fallback chain)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from typing import Any, Dict

from .gitworld import GitCase, Repo, git
from .verifyfix import (
    HAVE_BASH,
    HAVE_GIT,
    Fixture,
    cmd_of,
    executable,
    git_t,
    report,
    run_verify,
)

REAL_ENGINE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "verify-scope"))
FAST_CHECKS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "fast_checks.py"))

# A diff-based gate: records the --base word it was given, PF_VERIFY_BASE,
# and the file set git names for that base, then passes. With neither the
# word nor the variable it would fall back to the branch default — the
# whole-diff chain this unit exists to end.
LINT_DIFF = """#!/bin/sh
base=""
while [ $# -gt 0 ]; do
  case "$1" in
    --base) base=$2; shift 2;;
    *) shift;;
  esac
done
[ -n "$base" ] || base="$PF_VERIFY_BASE"
{
  printf 'base: %s\\n' "$base"
  printf 'env: %s\\n' "$PF_VERIFY_BASE"
  printf 'files: %s\\n' "$(git diff --name-only "${base}..HEAD" | sort | tr '\\n' ' ')"
} >"$LINT_DIFF_RECORD" 2>&1
exit 0
"""

# The engine invocation itself records PF_VERIFY_BASE (a report follows it).
ENV_ENGINE = """#!/bin/bash
printf '%s\\n' "$PF_VERIFY_BASE" >"$ENGINE_ENV_RECORD"
cat "$(dirname "$0")/report.json"
"""


def record_of(path: str) -> Dict[str, str]:
    """The gate's record file as a dict (its `<key>: <value>` lines)."""
    with open(path, encoding="utf-8") as f:
        out: Dict[str, str] = {}
        for ln in f.read().splitlines():
            if ": " in ln:
                k, v = ln.split(": ", 1)
                out[k] = v.strip()
        return out


def real_engine(root: str) -> str:
    """The repository's own verify-scope, copied with its pfstep library
    into a tools directory of root (the engine resolves its imports beside
    itself)."""
    tools = os.path.join(root, "tools")
    os.makedirs(tools)
    engine = os.path.join(tools, "verify-scope")
    shutil.copy2(REAL_ENGINE, engine)
    src = os.path.dirname(REAL_ENGINE)
    pfstep_dir = os.path.join(tools, "pfstep")
    os.makedirs(pfstep_dir, exist_ok=True)
    for name in os.listdir(os.path.join(src, "pfstep")):
        if name.endswith(".py"):
            shutil.copy2(os.path.join(src, "pfstep", name), os.path.join(pfstep_dir, name))
    return engine


@unittest.skipUnless(HAVE_GIT and HAVE_BASH, "git and bash are required")
class BaseInjectionTest(unittest.TestCase):
    """The light run's own diff base reaches the gate both ways: expanded
    into the engine-reported command string and set as the host command's
    environment."""

    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = os.path.realpath(td.name)

    def fixture(self) -> Fixture:
        fx = Fixture(self.root, {"app": {
            "go.mod": "module app\n\ngo 1.21\n",
            "app/a.go": "package app\n\nfunc A() int { return 1 }\n",
            "README.md": "readme\n",
            "lint-diff.sh": LINT_DIFF,
            ".polyforge/verify-scope.conf": "stack=go\nfast_gate=sh ./lint-diff.sh --base {base}\n",
        }})
        fx.commit_in_repo("app", {"README.md": "readme 2\n"}, "feature")
        return fx

    def test_the_placeholder_and_the_variable_carry_the_merge_base(self) -> None:
        """A conf gate with `{base}` runs with the base sha in place of the
        placeholder and in PF_VERIFY_BASE, and the diff it names is exactly
        this ticket's changed files."""
        if not os.path.isfile(REAL_ENGINE):
            self.skipTest("no scripts/verify-scope at %s" % REAL_ENGINE)
        fx = self.fixture()
        base = git_t(fx.repo("app"), "merge-base", "HEAD", "origin/main").strip()
        engine = real_engine(self.root)
        r = run_verify(fx.capsule, engine, env={"LINT_DIFF_RECORD": os.path.join(self.root, "lint-record")})
        self.assertEqual(r.exit, 0, r.result.get("summary"))
        self.assertEqual(r.check("app:fast-1")["status"], "pass")
        rec = record_of(os.path.join(self.root, "lint-record"))
        self.assertEqual(rec.get("base"), base, "the {base} placeholder must expand to the run's diff base")
        self.assertEqual(rec.get("env"), base, "PF_VERIFY_BASE must be the run's diff base")
        self.assertEqual(rec.get("files"), "README.md ", "the gate's diff is this ticket's files only: %r" % rec)

    def test_the_engine_invocation_carries_the_variable(self) -> None:
        """The engine itself is asked with PF_VERIFY_BASE set to the run's
        diff base (a fake engine records its environment and answers a
        scoped report)."""
        fx = Fixture(self.root, {"app": {"a.txt": "x\n"}})
        fx.commit_in_repo("app", {"a.txt": "y\n"}, "feature")
        d = tempfile.mkdtemp(prefix="engine-", dir=self.root)
        with open(os.path.join(d, "report.json"), "w", encoding="utf-8") as f:
            json.dump(report("scoped", cmd_of("fast-1", "fast", "echo GATE")), f)
        engine = executable(os.path.join(d, "verify-scope"), ENV_ENGINE)
        rec = os.path.join(self.root, "engine-record")
        r = run_verify(fx.capsule, engine, env={"ENGINE_ENV_RECORD": rec})
        self.assertEqual(r.exit, 0, r.result.get("summary"))
        base = git_t(fx.repo("app"), "merge-base", "HEAD", "origin/main").strip()
        with open(rec, encoding="utf-8") as f:
            self.assertEqual(f.read().strip(), base)


@unittest.skipUnless(HAVE_GIT and HAVE_BASH, "git and bash are required")
class FastChecksBaseTest(GitCase):
    """fast_checks.py's own run of the fast gates carries the same base:
    the placeholder is expanded by the engine's report and PF_VERIFY_BASE is
    set for every host command."""

    def setUp(self) -> None:
        super().setUp()
        if not (shutil.which("python3") and os.path.exists(REAL_ENGINE)):
            self.skipTest("python3 or the engine missing")
        self.capsule = self.new_dir("capsule")
        self.out = os.path.join(self.capsule, "fast-checks.json")

    def test_the_gate_sees_the_base_and_the_ticket_files(self) -> None:
        bare = os.path.join(self.tmp, "app.git")
        git(self.tmp, "init", "-q", "--bare", "-b", "main", "app.git")
        clone = Repo(os.path.join(self.capsule, "repos", "app"), {
            "go.mod": "module app\n\ngo 1.21\n",
            "app/a.go": "package app\n\nfunc A() int { return 1 }\n",
            "README.md": "readme\n",
            "lint-diff.sh": LINT_DIFF,
            ".polyforge/verify-scope.conf": "stack=go\nfast_gate=sh ./lint-diff.sh --base {base}\n",
        })
        git(clone.dir, "remote", "add", "origin", bare)
        git(clone.dir, "push", "-q", "origin", "main")
        git(clone.dir, "remote", "set-head", "origin", "-a")
        clone.commit("the change", {"README.md": "readme 2\n"})
        rec = os.path.join(self.tmp, "lint-record")
        env = dict(os.environ)
        env["LINT_DIFF_RECORD"] = rec
        c = subprocess.run([sys.executable, FAST_CHECKS, "--capsule", self.capsule,
                            "--engine", REAL_ENGINE, "--deadline", "10m", "--out", self.out,
                            "--repo", "app"], capture_output=True, text=True, env=env)
        self.assertEqual(c.returncode, 0, c.stdout[-500:] + c.stderr[-500:])
        with open(self.out, encoding="utf-8") as f:
            res: Dict[str, Any] = json.load(f)
        self.assertEqual(res.get("verdict"), "pass", res.get("summary"))
        base = git(clone.dir, "merge-base", "HEAD", "origin/main").strip()
        got = record_of(rec)
        self.assertEqual(got.get("base"), base, "the {base} placeholder must expand to the report's base")
        self.assertEqual(got.get("env"), base, "PF_VERIFY_BASE must be the report's base")
        self.assertEqual(got.get("files"), "README.md ", "the gate's diff is this ticket's files only: %r" % got)


if __name__ == "__main__":
    unittest.main()
