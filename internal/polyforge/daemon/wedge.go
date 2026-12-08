package daemon

import (
	"fmt"
	"os"
	"path/filepath"
	"time"

	"github.com/silgrid/polyforge/internal/polyforge/runtime"
)

// wedgeIdle is how long a live job may leave NO trace of progress before
// the daemon stops counting it against the concurrency budget.
//
// Why the budget and not the job: the supervisor (observe.Monitor) only
// judges a dispatch it was told about — `step_started` is the first fact
// it sees. A run that wedges between the claim and that announcement is
// invisible to every supervision rule (session_stalled, harness_silent
// and driver_stalled are all judged from facts), so nothing ever ends
// it: the job stays in the runtime's list, pinning a spawn slot until the
// daemon restarts. Three such wedges exhausted `max_concurrent_jobs` on
// 2026-12-08 and froze the whole queue while three of the five "running"
// slots had no agent writing anything.
//
// The bound is deliberately generous: a step that is working writes its
// transcript, its event log and its capsule runtime state continuously,
// so twenty minutes of complete silence is a wedge, not a slow model.
const wedgeIdle = 20 * time.Minute

// jobTraceAt answers the last moment ji left a trace of progress: the
// newest write among its event log, its live transcript and the two
// capsule runtime-state journals. startedAt is the agent's spawn stamp,
// used as the floor when none of those files exist yet. ok=false means
// the job carries no stamp at all and must not be judged.
func jobTraceAt(ji runtime.JobInfo, dataDir, capsuleDir string) (time.Time, bool) {
	var last time.Time
	note := func(t time.Time) {
		if t.After(last) {
			last = t
		}
	}
	for _, p := range []string{
		filepath.Join(dataDir, "events", "wi-"+ji.WorkItem+".jsonl"),
		ji.Transcript,
		filepath.Join(capsuleDir, "runtime-state", "step-calls.jsonl"),
		filepath.Join(capsuleDir, "runtime-state", "spawn-journal.jsonl"),
	} {
		if p == "" {
			continue
		}
		if st, err := os.Stat(p); err == nil {
			note(st.ModTime())
		}
	}
	if ts, err := time.Parse(time.RFC3339Nano, ji.AgentStartedAt); err == nil {
		note(ts)
	}
	return last, !last.IsZero()
}

// wedged reports whether a job that last left a trace at last is silent
// for the whole wedge bound at now.
func wedged(now, last time.Time, idle time.Duration) bool {
	if last.IsZero() || idle <= 0 {
		return false
	}
	return now.Sub(last) >= idle
}

// wedgeNote is the one-line, once-per-work-item account of a job the
// daemon stopped charging to the concurrency budget. It stands in for
// the supervision verdict the wedged run never produced.
func (d *Daemon) wedgeNote(wi string, idle time.Duration) {
	if _, loaded := d.wedgeOnce.LoadOrStore(wi, struct{}{}); loaded {
		return
	}
	fmt.Fprintf(os.Stderr, "daemon: %s: no event, transcript or capsule state write for %s since its last trace: the wedged run holds no concurrency slot until it makes progress (supervision never saw a step_started for it)\n",
		wi, idle.Round(time.Second))
}
