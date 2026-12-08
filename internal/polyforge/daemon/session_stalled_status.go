package daemon

import (
	"time"

	"github.com/silgrid/polyforge/internal/polyforge/runtime"
	"github.com/silgrid/polyforge/internal/polyforge/supervise"
)

// stalledRow reports whether a status row reads `stalled` (polyforge#42,
// #54): a running dispatch that has gone `idle` for the whole
// session_stall_window. The caller passes the idle span — the time since
// the newest of the dispatch's step start and its last work-class signal —
// so the row and the supervisor's own rule 0 (`session_stalled`) read the
// same clock.
//
// An agent pid is deliberately NOT part of the judgement (polyforge#54):
// under the v2 driver the agent handle is a bridge whose pid is the
// daemon's own, recorded as 0, so `agentPID == 0` held for every live
// dispatch — the rule had degenerated into "running for longer than the
// window" and presented every healthy step past five minutes as stalled,
// which cost three mis-killed runs in one afternoon.
//
// Presentation only — never workflow state. A pending question (already
// presented as needs_input) and every closing state keep their own name; a
// negative window disables it.
func stalledRow(status string, inDispatch bool, idle, window time.Duration) bool {
	return status == string(runtime.StateRunning) && inDispatch &&
		window > 0 && idle >= window
}

// sessionStallWindow is the window the status row shares with the verdict:
// the configured session_stall_window, zero taking the default.
func (d *Daemon) sessionStallWindow() time.Duration {
	return supervise.Defaults{SessionStall: d.cfg.Supervision.SessionStallWindow}.Fill().SessionStall
}
