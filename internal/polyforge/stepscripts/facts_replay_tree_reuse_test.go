package stepscripts

// facts_replay_tree_reuse_test.go: a host replay keeps one worktree per repo
// across the units of one run — base_setup (an install) runs once, each later
// unit resets that tree to its own commit, and the untracked-but-ignored files
// base_setup left behind survive the switch (polyforge#53's five replay
// minutes were per-unit installs: 156s/unit against 10.7s of real run).

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const reuseRedScript = "if [ ! -f marker.txt ]; then echo NO_MARKER; exit 1; fi\nexit 1\n"

func TestFactsBuildReplayReusesOneWorktreeAcrossUnits(t *testing.T) {
	base := t.TempDir()
	setupLog := filepath.Join(base, "setup.log")
	f := newCapsule(t, map[string]string{
		"a.txt":                        "a\n",
		".gitignore":                   "marker.txt\n",
		".polyforge/verify-scope.conf": "not_runnable_rule=sh|no-marker|NO_MARKER\nbase_setup=sh setup.sh\n",
		"setup.sh":                     "echo run >> " + setupLog + "\ntouch marker.txt\n",
	})
	tc1 := f.change(t, map[string]string{"test/run.sh": reuseRedScript})
	ic1 := f.change(t, map[string]string{"impl1.txt": "done\n"})
	tc2 := f.change(t, map[string]string{"test/run2.sh": reuseRedScript})
	ic2 := f.change(t, map[string]string{"impl2.txt": "done\n"})
	writeUnits(t, f, []factsUnitDecl{
		{ID: "u1", TestCommit: tc1, ImplCommit: ic1, Run: &factsUnitRun{Repo: "app", Cwd: ".", Argv: []string{"sh", "test/run.sh"}}},
		{ID: "u2", TestCommit: tc2, ImplCommit: ic2, Run: &factsUnitRun{Repo: "app", Cwd: ".", Argv: []string{"sh", "test/run2.sh"}}},
	})
	rt := newFakeRuntime(t)
	rt.unavailable = nil
	exit, res, errb := factsRun(t, f, rt, FactsBuild, "--replay", "--isolation", "host", "--unit-timeout", "2m")
	if exit != 0 || res.Verdict != VerdictPass {
		t.Fatalf("exit %d verdict %q (want 0/pass: both units are red) %s\n%s", exit, res.Verdict, res.Summary, errb)
	}
	var d buildDetails
	detailsOf(t, res, &d)
	if len(d.Units) != 2 {
		t.Fatalf("units: %+v", d)
	}
	u1, u2 := d.Units[0], d.Units[1]
	for _, u := range []buildUnit{u1, u2} {
		if r := u.Replay; r == nil || !r.Red || r.Exit != 1 || !r.Host {
			t.Fatalf("unit %s replays red on the host: %+v (%s)", u.ID, r, u.ReplayError)
		}
	}
	// one tree, reset between units: a second worktree would have installed
	// its own marker and paid base_setup again
	if u1.Replay.Worktree == "" || u1.Replay.Worktree != u2.Replay.Worktree {
		t.Fatalf("both units replay in one worktree: u1 %q, u2 %q", u1.Replay.Worktree, u2.Replay.Worktree)
	}
	raw, err := os.ReadFile(setupLog)
	if err != nil {
		t.Fatalf("base_setup ran at all: %v", err)
	}
	if got := strings.Count(string(raw), "run\n"); got != 1 {
		t.Fatalf("base_setup runs once for the repo's units, ran %d time(s):\n%s", got, raw)
	}
	// the shared tree is dropped after the run's last unit (read the replay
	// directory itself: `git worktree list` answers real paths, and on a
	// machine whose TMPDIR is a symlink they differ from the fixture's)
	if left, err := os.ReadDir(filepath.Join(f.repo(), ".git", "pf-replay")); err == nil && len(left) > 0 {
		t.Fatalf("%d replay tree(s) left behind", len(left))
	}
}
