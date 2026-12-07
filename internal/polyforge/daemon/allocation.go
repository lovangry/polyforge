package daemon

// allocation.go: the daemon's occupancy table for the occupancy-aware
// first allocation (polyforge#49, INV-1g): which candidate each live
// work item's current-or-next dispatch holds. It exists to make the
// read (what the OTHER in-flight dispatches hold) and the write (what
// THIS dispatch takes) one atomic step — a purely read-only query face
// would leave a window where two dispatches composed in the same tick
// both take the head, so the acceptance's pairwise-distinct concurrent
// allocations would be a race, not a rule.
//
// It is in-memory dispatch-time state ONLY: never persisted, never
// recovery state. A daemon restart starts it empty — an anchored step
// (every crash-recovered dispatch) derives its candidate from its
// persisted Step.Candidate anchor alone and never consults this table;
// only a first allocation (no anchor in the live list) reads it, and its
// answer is persisted as the anchor by the very step_start that follows.
// Occupancy is per-daemon (this machine's in-flight dispatches), never
// cross-Cell, and the occupancy unit is the FULL candidate string
// (<harness>:<provider>/<model>[:effort]) — the same model on two
// providers is two candidates.

import "sync"

// candidateAllocations is the table: work item -> the candidate its
// dispatch holds ("" never recorded — no chain in effect holds nothing).
type candidateAllocations struct {
	mu   sync.Mutex
	held map[string]string
}

func newCandidateAllocations() *candidateAllocations {
	return &candidateAllocations{held: map[string]string{}}
}

// allocate runs pick under the table's lock with every OTHER live work
// item's held candidate visible to it, and records pick's answer as wi's
// own hold (a re-allocation overwrites it). Before pick runs, every
// work item whose job left the runtime (live answers false) releases its
// hold — a sealed, purged or crashed work item occupies nothing. A nil
// live counts everything live.
func (a *candidateAllocations) allocate(wi string, live func(string) bool, pick func(occupied func(string) bool) string) string {
	a.mu.Lock()
	defer a.mu.Unlock()
	// a work item whose job left the runtime releases its hold: a
	// sealed, purged or crashed work item occupies nothing (a nil live
	// counts everything live)
	for w := range a.held {
		if live != nil && !live(w) {
			delete(a.held, w)
		}
	}
	chosen := pick(func(c string) bool {
		for w, cand := range a.held {
			if w != wi && cand == c {
				return true
			}
		}
		return false
	})
	if chosen != "" {
		a.held[wi] = chosen
	}
	return chosen
}

// driverAllocation binds the table to one work item's driver
// (driver.StartConfig.Allocation): the candidate pick a dispatch runs
// through the table's lock, its occupied predicate the candidates the
// daemon's OTHER live jobs hold — a job gone from the runtime (Info
// answers false) releases its hold at the next pick. Read at call time,
// like every daemon binding the starter closure carries.
func (d *Daemon) driverAllocation(wi string) func(pick func(occupied func(string) bool) string) string {
	return func(pick func(occupied func(string) bool) string) string {
		return d.allocs.allocate(wi, func(w string) bool {
			_, ok := d.rt.Info(w)
			return ok
		}, pick)
	}
}
