package driver

// merge_env_test.go: the merge-gate env of a dispatch (polyforge#50) —
// the adapter's MergeEnv source is read at every dispatch and its
// KEY=VALUE entries ride spawn.Params.Env; no source adds none.
//
// carries: internal/polyforge/driver/spawn.go (StepSpawnAdapter.MergeEnv,
// launch), internal/polyforge/driver/start.go (StartConfig.MergeEnv)

import (
	"context"
	"slices"
	"testing"

	"github.com/silgrid/polyforge/internal/common/spawn"
)

// A dispatch reads the adapter's MergeEnv source once and carries its
// entries on spawn.Params.Env; the next dispatch rereads it (the live
// workspace yaml governs the NEXT dispatch), and an adapter without a
// source dispatches with no entries.
func TestStepEnvCarriesMergeEnvRidesTheDispatch(t *testing.T) {
	ad, sp, _ := spawnEnv(t)
	calls := 0
	ad.MergeEnv = func() []string {
		calls++
		return []string{
			spawn.EnvMergeOptimistic + "=whitelist",
			spawn.EnvMergeWhitelist + "=cpm-for-legal#805",
		}
	}
	if _, err := ad.SpawnStep(context.Background(), StepSpawn{StepID: "grill", SpawnN: 1}); err != nil {
		t.Fatalf("SpawnStep: %v", err)
	}
	p, _ := sp.last()
	if want := []string{
		spawn.EnvMergeOptimistic + "=whitelist",
		spawn.EnvMergeWhitelist + "=cpm-for-legal#805",
	}; !slices.Equal(p.Env, want) {
		t.Fatalf("Params.Env %q, want %q", p.Env, want)
	}
	if calls != 1 {
		t.Fatalf("MergeEnv read %d times, want once per dispatch", calls)
	}

	// the next dispatch rereads the source: an edit (here: the greyroll
	// switch back to off) governs it without any re-claim
	ad.MergeEnv = func() []string { return []string{spawn.EnvMergeOptimistic + "=off"} }
	if _, err := ad.SpawnStep(context.Background(), StepSpawn{StepID: "grill", SpawnN: 2}); err != nil {
		t.Fatalf("SpawnStep second: %v", err)
	}
	p, _ = sp.last()
	if !slices.Equal(p.Env, []string{spawn.EnvMergeOptimistic + "=off"}) {
		t.Fatalf("second dispatch Params.Env %q, want the reread off mode", p.Env)
	}

	// no source: no entries (the switch stays closed where the daemon
	// binds none)
	ad.MergeEnv = nil
	if _, err := ad.SpawnStep(context.Background(), StepSpawn{StepID: "grill", SpawnN: 3}); err != nil {
		t.Fatalf("SpawnStep third: %v", err)
	}
	p, _ = sp.last()
	if len(p.Env) != 0 {
		t.Fatalf("no source: Params.Env %q, want none", p.Env)
	}
}
