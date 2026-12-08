package daemon

// w442_status_stalled_test.go: `pf ops status` reads `stalled`, not
// `running`, for a running row whose dispatch has gone idle for the whole
// session_stall_window (polyforge#42, AC3). polyforge#54 took the agent
// pid out of the judgement: under the v2 driver the handle is a bridge
// (pid 0) for every live dispatch, so `agentPID == 0` marked healthy steps
// stalled and three runs were mis-killed.

import (
	"testing"
	"time"

	"github.com/silgrid/polyforge/internal/common/protocol"
	"github.com/silgrid/polyforge/internal/polyforge/supervise"
)

func TestStalledRowCondition(t *testing.T) {
	const win = 5 * time.Minute
	cases := []struct {
		name       string
		status     string
		inDispatch bool
		idle, win  time.Duration
		want       bool
	}{
		{"past the window", "running", true, 10 * time.Minute, win, true},
		{"exactly at the window", "running", true, win, win, true},
		// the #54 regression: work still arriving is life, whatever the
		// agent handle looks like
		{"a fresh work signal keeps it running", "running", true, 30 * time.Second, win, false},
		{"inside the window", "running", true, 4 * time.Minute, win, false},
		{"window disabled", "running", true, time.Hour, -1, false},
		{"no dispatch in flight", "running", false, time.Hour, win, false},
		{"pending question wins", protocol.JobNeedsInput, true, time.Hour, win, false},
		{"closing keeps its name", "sealing", true, time.Hour, win, false},
	}
	for _, c := range cases {
		if got := stalledRow(c.status, c.inDispatch, c.idle, c.win); got != c.want {
			t.Errorf("%s: stalledRow = %v, want %v", c.name, got, c.want)
		}
	}
}

// the incident: a claimed job, no agent pid, dispatch started 10 minutes ago
// with nothing since — jobs[] must say stalled, and say running again once
// the window is longer than the idle time.
func TestStatusJobsStalledProjection(t *testing.T) {
	for _, tc := range []struct {
		name   string
		window time.Duration
		want   string
	}{
		{"default window passed", 0, protocol.JobStalled},
		{"window longer than the idle time", time.Hour, "running"},
		{"window disabled", -time.Minute, "running"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			td := newTestDaemon(t, func(c *Config) { c.Supervision.SessionStallWindow = tc.window })
			td.submitClaim(t, "wi_stall")
			td.waitMonitored(t, "wi_stall")
			td.sup.Link("wi_stall").Fact(supervise.StepStarted{
				Step: "build", SpawnN: 1, Model: "gpt-6.1-sol", Harness: "pi",
				StartedAt:  time.Now().Add(-10 * time.Minute),
				Thresholds: supervise.Thresholds{Silence: time.Hour, Tool: time.Hour, StepTimeout: time.Hour},
			})
			deadline := time.Now().Add(5 * time.Second)
			for {
				st := td.statusOf(t)
				j := statusJobOf(&st, "wi_stall")
				if j != nil && j.Candidate != "" && j.StepAgeSec != nil {
					if j.Status != tc.want {
						t.Fatalf("status %q, want %q (row %+v)", j.Status, tc.want, j)
					}
					return
				}
				if time.Now().After(deadline) {
					t.Fatalf("the dispatch never surfaced on /status: %+v", st.Jobs)
				}
				time.Sleep(10 * time.Millisecond)
			}
		})
	}
}

// the polyforge#54 incident, end to end: a dispatch that started ten
// minutes ago and has since received work signals is ALIVE and must read
// `running`. Every live dispatch carries agentPID 0 under the v2 driver
// (the handle is a bridge whose pid is the daemon's own), so the pid can
// never separate a dead run from a busy one — only the work clock can, and
// the row now reads the same clock the supervisor's rule 0 does.
func TestStatusStalledRowFollowsWorkSignals(t *testing.T) {
	td := newTestDaemon(t, nil)
	td.submitClaim(t, "wi_busy")
	td.waitMonitored(t, "wi_busy")
	td.sup.Link("wi_busy").Fact(supervise.StepStarted{
		Step: "build", SpawnN: 1, Model: "gpt-6.1-sol", Harness: "pi",
		StartedAt:  time.Now().Add(-10 * time.Minute),
		Thresholds: supervise.Thresholds{Silence: time.Hour, Tool: time.Hour, StepTimeout: time.Hour},
	})
	// ten minutes of nothing: past the default window, presented stalled
	awaitStatus(t, td, "wi_busy", protocol.JobStalled)
	// work arrives now: the row must go back to running, though the step
	// is still ten minutes old
	td.sup.Link("wi_busy").Tracker(1).Alive()
	awaitStatus(t, td, "wi_busy", "running")
}

// awaitStatus polls /status until the row for wi reads want.
func awaitStatus(t *testing.T, td *testDaemon, wi, want string) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for {
		st := td.statusOf(t)
		if j := statusJobOf(&st, wi); j != nil && j.Candidate != "" && j.StepAgeSec != nil {
			if j.Status != want {
				t.Fatalf("status %q, want %q (row %+v)", j.Status, want, j)
			}
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("the dispatch never surfaced on /status: %+v", st.Jobs)
		}
		time.Sleep(10 * time.Millisecond)
	}
}
