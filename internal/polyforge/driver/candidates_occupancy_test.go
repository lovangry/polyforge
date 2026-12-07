package driver

// candidates_occupancy_test.go: the occupancy-aware FIRST allocation
// (polyforge#49) — DispatchCandidate's half of the rule. The rows pin: a
// step with no anchor in the live list (a fresh step, a rewound reset
// target, an anchor the recomposed list dropped) takes the first
// candidate of the list no in-flight dispatch of this daemon holds; a
// fully held chain answers the list head (never an error, never a wait);
// the occupancy unit is the FULL candidate string — the same model on two
// providers is two candidates — and an anchored step (the plain
// CandidatePointer semantics: a model-class advance, the chain-end cap, a
// resumed step) never consults occupancy. The daemon-side serialization
// of concurrent picks (allocation.go) and the driver's Allocation seam
// are their own tests.

import (
	"testing"

	"github.com/silgrid/polyforge/internal/common/capsule"
)

func TestDispatchCandidate(t *testing.T) {
	list3 := []string{"m1", "m2", "m3"}
	// the same model on two providers: two candidates, two capacity units
	twoProviders := []string{"pi:prov-a/glm-5.3-mb", "pi:prov-b/glm-5.3-mb"}

	cases := []struct {
		name       string
		attempts   []capsule.Attempt
		candidates []string
		held       map[string]bool
		want       string
	}{
		{"no chain answers no candidate", nil, nil, nil, ""},
		{"a fresh step takes the head", nil, list3, nil, "m1"},
		{"an empty hold table answers the head", nil, list3, map[string]bool{}, "m1"},
		{"the held head rotates to the second", nil, list3, map[string]bool{"m1": true}, "m2"},
		{"a held middle does not move the head", nil, list3, map[string]bool{"m2": true}, "m1"},
		{"the last free endpoint of a held pair", nil, list3, map[string]bool{"m1": true, "m2": true}, "m3"},
		{"a fully held chain answers the head", nil, list3, map[string]bool{"m1": true, "m2": true, "m3": true}, "m1"},
		{"occupancy is the full candidate string, not the model", nil, twoProviders,
			map[string]bool{"pi:prov-a/glm-5.3-mb": true}, "pi:prov-b/glm-5.3-mb"},
		// anchored steps: the plain pointer, occupancy never consulted
		{"an anchored step ignores occupancy", []capsule.Attempt{att(FailToolHung, "m2")}, list3,
			map[string]bool{"m2": true}, "m2"},
		{"an anchored step's model-class advance skips nothing",
			[]capsule.Attempt{att(FailExitModel, "m1")}, list3, map[string]bool{"m2": true}, "m2"},
		{"the chain-end cap ignores occupancy",
			[]capsule.Attempt{att(FailExitModel, "m1"), att(FailExitModel, "m2"), att(FailExitModel, "m3"), att(FailExitModel, "m3")},
			list3, map[string]bool{"m3": true}, "m3"},
		// a rewind era reset empties the anchor: the target re-enters the rotation
		{"a rewind reset target participates in the rotation",
			[]capsule.Attempt{att(FailExitModel, "m1"), {Cause: CauseGateFailRewind}}, list3,
			map[string]bool{"m1": true}, "m2"},
		{"an anchor the list dropped scans from the head",
			[]capsule.Attempt{att(FailToolHung, "gone")}, list3, map[string]bool{"m1": true}, "m2"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			anchor := persistedAnchor(tc.attempts)
			var occupied func(string) bool
			if tc.held != nil {
				occupied = func(c string) bool { return tc.held[c] }
			}
			if got := DispatchCandidate(anchor, tc.attempts, tc.candidates, occupied); got != tc.want {
				t.Fatalf("DispatchCandidate(anchor %q) = %q, want %q", anchor, got, tc.want)
			}
		})
	}
}
