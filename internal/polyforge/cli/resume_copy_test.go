package cli

import (
	"encoding/json"
	"testing"
)

// TestCleanPauseRestored: a refusal that puts the operator pause back
// (polyforge#52) carries clean_pause_restored, and the answer's copy must
// skip the "hub side succeeded (clean_pause is cleared)" note then.
func TestCleanPauseRestored(t *testing.T) {
	for _, tc := range []struct {
		name  string
		extra json.RawMessage
		want  bool
		known bool
	}{
		{"restored", json.RawMessage(`{"clean_pause_restored":true}`), true, true},
		{"not restored", json.RawMessage(`{"clean_pause_restored":false}`), false, true},
		{"no extra", nil, false, false},
		{"other extra", json.RawMessage(`{"something":1}`), false, true},
	} {
		got, known := cleanPauseRestored(tc.extra)
		if got != tc.want || known != tc.known {
			t.Fatalf("%s: cleanPauseRestored = (%v, %v), want (%v, %v)", tc.name, got, known, tc.want, tc.known)
		}
	}
}
