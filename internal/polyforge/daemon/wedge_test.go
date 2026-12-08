package daemon

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/silgrid/polyforge/internal/polyforge/runtime"
)

// TestWedgedAnswersOnlyAfterTheBound pins the judgement's edges: a zero
// stamp is never judged (a job with no trace at all must not lose its
// slot), and the bound is inclusive.
func TestWedgedAnswersOnlyAfterTheBound(t *testing.T) {
	now := time.Date(2026, 12, 8, 20, 0, 0, 0, time.UTC)
	cases := []struct {
		name string
		last time.Time
		idle time.Duration
		want bool
	}{
		{"no stamp at all", time.Time{}, wedgeIdle, false},
		{"idle bound disabled", now.Add(-time.Hour), 0, false},
		{"just under the bound", now.Add(-wedgeIdle + time.Second), wedgeIdle, false},
		{"exactly the bound", now.Add(-wedgeIdle), wedgeIdle, true},
		{"well past the bound", now.Add(-3 * time.Hour), wedgeIdle, true},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			if got := wedged(now, c.last, c.idle); got != c.want {
				t.Fatalf("wedged(%v, %v) = %v, want %v", c.last, c.idle, got, c.want)
			}
		})
	}
}

// TestJobTraceAtTakesTheNewestTrace is the regression test for the three
// wedges of 2026-12-08: a job whose event log, transcript and capsule
// journals all predate the bound is judged a wedge, while a job that
// keeps writing any one of them is not.
func TestJobTraceAtTakesTheNewestTrace(t *testing.T) {
	dataDir := t.TempDir()
	capsuleDir := t.TempDir()
	if err := os.MkdirAll(filepath.Join(capsuleDir, "runtime-state"), 0o755); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	old := now.Add(-2 * time.Hour)
	write := func(p string, at time.Time) {
		t.Helper()
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte("{}\n"), 0o644); err != nil {
			t.Fatal(err)
		}
		if err := os.Chtimes(p, at, at); err != nil {
			t.Fatal(err)
		}
	}
	ji := runtime.JobInfo{WorkItem: "wi_test", CapsuleDir: capsuleDir}

	// every surface stale: the newest trace is still two hours old
	write(filepath.Join(dataDir, "events", "wi-wi_test.jsonl"), old)
	write(filepath.Join(capsuleDir, "runtime-state", "spawn-journal.jsonl"), old)
	last, ok := jobTraceAt(ji, dataDir, capsuleDir)
	if !ok {
		t.Fatal("jobTraceAt found no trace although both files exist")
	}
	if !last.After(old.Add(-time.Second)) || last.After(now) {
		t.Fatalf("last = %v, want the files' mtime %v", last, old)
	}
	if !wedged(now, last, wedgeIdle) {
		t.Fatalf("a job silent for %v must be judged wedged", now.Sub(last))
	}

	// one fresh write revives it
	fresh := now.Add(-time.Minute)
	write(filepath.Join(capsuleDir, "runtime-state", "step-calls.jsonl"), fresh)
	last, ok = jobTraceAt(ji, dataDir, capsuleDir)
	if !ok {
		t.Fatal("jobTraceAt lost the trace after a fresh write")
	}
	if wedged(now, last, wedgeIdle) {
		t.Fatalf("a job that wrote %v ago must hold its slot (last=%v)", now.Sub(last), last)
	}

	// no file and no stamp: never judged
	empty := runtime.JobInfo{WorkItem: "wi_absent", CapsuleDir: t.TempDir()}
	if _, ok := jobTraceAt(empty, dataDir, empty.CapsuleDir); ok {
		t.Fatal("jobTraceAt invented a trace for a job with no file and no stamp")
	}
}

// TestJobTraceAtFallsBackToTheSpawnStamp covers a job whose capsule
// journals were not written yet: its spawn stamp is the floor, so the
// wedge clock starts at the spawn rather than never.
func TestJobTraceAtFallsBackToTheSpawnStamp(t *testing.T) {
	started := time.Now().Add(-time.Hour).UTC()
	ji := runtime.JobInfo{
		WorkItem:       "wi_stamp",
		CapsuleDir:     t.TempDir(),
		AgentStartedAt: started.Format(time.RFC3339Nano),
	}
	last, ok := jobTraceAt(ji, t.TempDir(), ji.CapsuleDir)
	if !ok {
		t.Fatal("jobTraceAt ignored the spawn stamp")
	}
	if d := last.Sub(started); d > time.Second || d < -time.Second {
		t.Fatalf("last = %v, want the spawn stamp %v", last, started)
	}
}
