package daemon

// allocation_test.go: the daemon's occupancy table (allocation.go) —
// the daemon half of the occupancy-aware first allocation (polyforge#49).
// The rows pin: two concurrent first allocations of one daemon differ
// (the pick runs under the table's lock, so the read and the record are
// one step — two dispatches composed in the same tick cannot both take
// the head); the third takes the third; a fully held chain answers the
// head (never an error, never a wait); a work item's own hold is
// invisible to itself (a serial single-ticket run keeps the head); a
// dead job releases its hold; an empty answer records nothing; a
// re-allocation overwrites (never accumulates); and N concurrent
// allocations over an N-long chain are pairwise distinct. The pure
// selection is driver's candidates_occupancy_test.go; the driver's seam
// is driver's candidates_allocation_test.go.

import (
	"fmt"
	"sort"
	"sync"
	"testing"

	"github.com/silgrid/polyforge/internal/polyforge/driver"
)

// pickOf builds the production-shaped pick: a first allocation (no
// anchor, no attempts) over the chain, run against whatever occupied
// predicate the table hands it.
func pickOf(chain []string) func(occupied func(string) bool) string {
	return func(occupied func(string) bool) string {
		return driver.DispatchCandidate("", nil, chain, occupied)
	}
}

func TestCandidateAllocations(t *testing.T) {
	chain := []string{"pi:eff-a", "pi:eff-b", "pi:eff-c"}
	always := func(string) bool { return true }

	t.Run("two concurrent first allocations differ", func(t *testing.T) {
		a := newCandidateAllocations()
		if got := a.allocate("wi-1", always, pickOf(chain)); got != "pi:eff-a" {
			t.Fatalf("wi-1 allocated %q, want the head pi:eff-a", got)
		}
		if got := a.allocate("wi-2", always, pickOf(chain)); got != "pi:eff-b" {
			t.Fatalf("wi-2 allocated %q, want the second pi:eff-b (the head is held)", got)
		}
	})

	t.Run("the third takes the third", func(t *testing.T) {
		a := newCandidateAllocations()
		a.allocate("wi-1", always, pickOf(chain))
		a.allocate("wi-2", always, pickOf(chain))
		if got := a.allocate("wi-3", always, pickOf(chain)); got != "pi:eff-c" {
			t.Fatalf("wi-3 allocated %q, want the third pi:eff-c", got)
		}
	})

	t.Run("a fully held chain answers the head", func(t *testing.T) {
		a := newCandidateAllocations()
		a.allocate("wi-1", always, pickOf(chain))
		a.allocate("wi-2", always, pickOf(chain))
		a.allocate("wi-3", always, pickOf(chain))
		got := a.allocate("wi-4", always, pickOf(chain))
		if got != "pi:eff-a" {
			t.Fatalf("wi-4 allocated %q, want the head fallback pi:eff-a (no error, no wait)", got)
		}
	})

	t.Run("a work item's own hold is invisible to itself", func(t *testing.T) {
		a := newCandidateAllocations()
		if got := a.allocate("wi-1", always, pickOf(chain)); got != "pi:eff-a" {
			t.Fatalf("wi-1 allocated %q, want pi:eff-a", got)
		}
		// the serial single-ticket run: nobody else holds anything, and
		// wi-1's own previous hold must not push it off its head
		if got := a.allocate("wi-1", always, pickOf(chain)); got != "pi:eff-a" {
			t.Fatalf("wi-1 re-allocated %q, want pi:eff-a again (its own hold is invisible to itself)", got)
		}
	})

	t.Run("a dead job releases its hold", func(t *testing.T) {
		a := newCandidateAllocations()
		live := map[string]bool{"wi-1": true, "wi-2": true}
		isLive := func(w string) bool { return live[w] }
		a.allocate("wi-1", isLive, pickOf(chain))
		a.allocate("wi-2", isLive, pickOf(chain))
		delete(live, "wi-1") // wi-1's job left the runtime (sealed, purged, crashed)
		if got := a.allocate("wi-3", isLive, pickOf(chain)); got != "pi:eff-a" {
			t.Fatalf("wi-3 allocated %q, want the released pi:eff-a", got)
		}
	})

	t.Run("an empty answer records nothing", func(t *testing.T) {
		a := newCandidateAllocations()
		if got := a.allocate("wi-1", always, pickOf(nil)); got != "" {
			t.Fatalf("no chain allocated %q, want \"\"", got)
		}
		// wi-1's empty answer must not hold anything back: the head is free
		if got := a.allocate("wi-2", always, pickOf(chain)); got != "pi:eff-a" {
			t.Fatalf("wi-2 allocated %q, want the head pi:eff-a (an empty answer holds nothing)", got)
		}
	})

	t.Run("a re-allocation overwrites the hold", func(t *testing.T) {
		a := newCandidateAllocations()
		a.allocate("wi-1", always, pickOf(chain))
		a.allocate("wi-2", always, pickOf(chain))
		// wi-1's next dispatch picks the third candidate (its anchor moved)
		if got := a.allocate("wi-1", always, pickOf(chain[2:])); got != "pi:eff-c" {
			t.Fatalf("wi-1 re-allocated %q, want pi:eff-c", got)
		}
		// wi-1's old head hold must be replaced, not accumulated: the head
		// is free for a newcomer, the second stays wi-2's
		if got := a.allocate("wi-3", always, pickOf(chain)); got != "pi:eff-a" {
			t.Fatalf("wi-3 allocated %q, want the freed head pi:eff-a", got)
		}
	})

	t.Run("concurrent allocations stay pairwise distinct", func(t *testing.T) {
		const n = 8
		wide := make([]string, n)
		for i := range wide {
			wide[i] = fmt.Sprintf("pi:eff-%02d", i)
		}
		a := newCandidateAllocations()
		got := make([]string, n)
		var wg sync.WaitGroup
		for i := 0; i < n; i++ {
			wg.Add(1)
			go func(i int) {
				defer wg.Done()
				got[i] = a.allocate(fmt.Sprintf("wi-%d", i), always, pickOf(wide))
			}(i)
		}
		wg.Wait()
		seen := map[string]bool{}
		for _, c := range got {
			if c == "" || seen[c] {
				sort.Strings(got)
				t.Fatalf("allocations not pairwise distinct: %v", got)
			}
			seen[c] = true
		}
	})
}
