package driver

// candidates_allocation_test.go: the driver's Consumption of the daemon's
// occupancy serialization (polyforge#49) — the Allocation seam the
// dispatch-time candidate selection runs through (modelForLocked →
// DispatchCandidate). The rows pin: a first allocation whose head is
// held takes the second candidate (the seam's occupied predicate
// governs); a nil seam keeps today's head; an anchored step's candidate
// ignores the seam's occupancy entirely (the plain pointer). The pure
// selection itself is candidates_occupancy_test.go; the daemon-side
// table is daemon/allocation_test.go.

import (
	"path/filepath"
	"testing"

	"github.com/silgrid/polyforge/internal/common/capsule"
)

// allocDriver wires one driver over a seeded execution with the chain
// {pi:eff-a, pi:eff-b, pi:eff-c} on step "fix" and the given Allocation
// seam, ready for composeDispatch + prepareDispatch.
func allocDriver(t *testing.T, attempts []capsule.Attempt, allocation func(pick func(occupied func(string) bool) string) string) (*Driver, *fakeSpawner) {
	t.Helper()
	dir := t.TempDir()
	execPath := filepath.Join(dir, capsule.ExecutionJSON)
	seedExecution(t, execPath, "fix", capsule.StepInProgress, attempts)
	sp := &fakeSpawner{}
	d, err := New(Config{
		WI:         WIInfo{ID: "wi_run", CapsuleDir: dir, BundleName: "b"},
		ExecPath:   execPath,
		Workflow:   testLane(4, []StepSpec{{ID: "fix"}}...),
		Spawner:    sp,
		Log:        &eventLog{},
		Compose:    composeOf(map[string][]string{"fix": {"pi:eff-a", "pi:eff-b", "pi:eff-c"}}),
		Allocation: allocation,
	})
	if err != nil {
		t.Fatalf("New: %v", err)
	}
	return d, sp
}

// allocSpawn answers the candidate prepareDispatch derives for one
// dispatch of step "fix".
func allocSpawn(t *testing.T, d *Driver) string {
	t.Helper()
	d.composeDispatch("fix")
	spawn, _, err := d.prepareDispatch("fix")
	if err != nil {
		t.Fatalf("prepareDispatch: %v", err)
	}
	return spawn.Candidate
}

func TestAllocationSeamGovernsFirstAllocation(t *testing.T) {
	t.Run("a held head rotates the first allocation to the second", func(t *testing.T) {
		var seamRan bool
		d, _ := allocDriver(t, nil, func(pick func(occupied func(string) bool) string) string {
			return pick(func(c string) bool {
				seamRan = true
				return c == "pi:eff-a" // the daemon's other in-flight dispatch holds the head
			})
		})
		if got := allocSpawn(t, d); got != "pi:eff-b" {
			t.Fatalf("candidate %q, want the first unheld pi:eff-b", got)
		}
		if !seamRan {
			t.Fatal("the seam never ran: modelForLocked did not consult Allocation")
		}
	})
	t.Run("a nil seam keeps today's head", func(t *testing.T) {
		d, _ := allocDriver(t, nil, nil)
		if got := allocSpawn(t, d); got != "pi:eff-a" {
			t.Fatalf("candidate %q, want the head pi:eff-a", got)
		}
	})
	t.Run("an anchored step ignores the seam's occupancy", func(t *testing.T) {
		// one tool_hung death on pi:eff-b: the anchor is pi:eff-b, and the
		// seam holding it must not move the dispatch
		d, _ := allocDriver(t, []capsule.Attempt{att(FailToolHung, "pi:eff-b")},
			func(pick func(occupied func(string) bool) string) string {
				return pick(func(string) bool { return true }) // everything held
			})
		if got := allocSpawn(t, d); got != "pi:eff-b" {
			t.Fatalf("candidate %q, want the anchored pi:eff-b", got)
		}
	})
}
