package runtime

// merge_env_test.go: the dispatch-time merge-gate env (polyforge#50) —
// the daemon's live read of the workspace yaml's `merge:` section rides
// the step env onto the step process on BOTH harnesses (PF_MERGE_OPTIMISTIC,
// PF_MERGE_OPTIMISTIC_WHITELIST), each name exactly once and never from an
// inherited copy, and the source (mergeEnvFor) reads the yaml fresh at
// every call — an edit governs the next dispatch, so the greyroll's
// one-switch rollback needs no re-claim.
//
// carries: internal/polyforge/runtime/stepenv.go,
// internal/polyforge/runtime/recover.go (mergeEnvFor, dispatchWorkspace)

import (
	"context"
	"os"
	"path/filepath"
	"slices"
	"testing"

	"github.com/silgrid/polyforge/internal/common/protocol"
	"github.com/silgrid/polyforge/internal/common/spawn"
	"github.com/silgrid/polyforge/internal/polyforge/supervise"
)

// Params.Env rides both harness children exactly once each, and an
// inherited copy of either name never leaks in (the sanitize point
// strips every PF_*); no source adds neither name.
func TestStepEnvCarriesMerge(t *testing.T) {
	clearBashTimeoutEnv(t)
	t.Setenv("PATH", "/inherited/bin")
	t.Setenv(spawn.EnvMergeOptimistic, "inherited") // never reaches a child
	t.Setenv(spawn.EnvMergeWhitelist, "inherited")
	cfg := &Config{}
	env := []string{
		spawn.EnvMergeOptimistic + "=whitelist",
		spawn.EnvMergeWhitelist + "=cpm-for-legal#805,cpm-for-legal#806",
	}
	pi := newPiSpawner(cfg).buildCmd(SpawnParams{CapsuleDir: "/c", SpawnN: 1, Env: env})
	cl, err := (&claudeSpawner{cfg: cfg}).buildCmd(SpawnParams{CapsuleDir: "/c", HarnessSession: testSession, Env: env})
	if err != nil {
		t.Fatal(err)
	}
	for name, e := range map[string][]string{"pi": pi.Env, "claude": cl.Env} {
		if got := envEntries(e, spawn.EnvMergeOptimistic); !slices.Equal(got, []string{"whitelist"}) {
			t.Errorf("%s: %s %q, want exactly [whitelist]", name, spawn.EnvMergeOptimistic, got)
		}
		if got := envEntries(e, spawn.EnvMergeWhitelist); !slices.Equal(got, []string{"cpm-for-legal#805,cpm-for-legal#806"}) {
			t.Errorf("%s: %s %q, want exactly the comma-separated slug list", name, spawn.EnvMergeWhitelist, got)
		}
	}
	// negative control: a derivation without the source adds neither
	// name — and the inherited copies stay out
	pi = newPiSpawner(cfg).buildCmd(SpawnParams{CapsuleDir: "/c", SpawnN: 1})
	cl, err = (&claudeSpawner{cfg: cfg}).buildCmd(SpawnParams{CapsuleDir: "/c", HarnessSession: testSession})
	if err != nil {
		t.Fatal(err)
	}
	for name, e := range map[string][]string{"pi": pi.Env, "claude": cl.Env} {
		for _, k := range []string{spawn.EnvMergeOptimistic, spawn.EnvMergeWhitelist} {
			if got := envEntries(e, k); got != nil {
				t.Errorf("%s: %s %q present with no source", name, k, got)
			}
		}
	}
}

// mergeEnvFor answers the project's merge-gate env LIVE: the mode rides
// always (off without a section), the whitelist name only when the
// list holds entries, the same closure answers an edit, and a yaml that
// does not parse — or a project not mapped to the workspace — answers
// none (the dispatch's candidate composition reads the same file and
// refuses the dispatch, DAEMON-414).
func TestMergeEnvFor(t *testing.T) {
	hub := newFakeHub()
	r, ws, _ := newWorkspaceTestRuntime(t, hub, "proj")
	env := r.mergeEnvFor("proj")

	writeWorkspaceYaml(t, ws, "steps:\n  proj:\n    fix: { models: [pi:a/one] }\n")
	if got := env(); !slices.Equal(got, []string{spawn.EnvMergeOptimistic + "=off"}) {
		t.Fatalf("no section: %v, want the off mode alone", got)
	}

	writeWorkspaceYaml(t, ws, "steps:\n  proj:\n    fix: { models: [pi:a/one] }\n"+
		"merge:\n  proj:\n    optimistic: whitelist\n    whitelist: [cpm-for-legal#805, cpm-for-legal#806]\n")
	if got := env(); !slices.Equal(got, []string{
		spawn.EnvMergeOptimistic + "=whitelist",
		spawn.EnvMergeWhitelist + "=cpm-for-legal#805,cpm-for-legal#806",
	}) {
		t.Fatalf("whitelist mode: %v, want the mode and the comma-separated slug list", got)
	}

	writeWorkspaceYaml(t, ws, "steps:\n  proj:\n    fix: { models: [pi:a/one] }\n"+
		"merge:\n  proj:\n    optimistic: on\n")
	if got := env(); !slices.Equal(got, []string{spawn.EnvMergeOptimistic + "=on"}) {
		t.Fatalf("on mode: %v, want the mode alone", got)
	}

	writeWorkspaceYaml(t, ws, "merge:\n  proj: [\n") // torn
	if got := env(); got != nil {
		t.Fatalf("a yaml that does not parse: %v, want none (the composition refuses the dispatch)", got)
	}

	if got := r.mergeEnvFor("unmapped")(); got != nil {
		t.Fatalf("an unmapped project: %v, want none", got)
	}
}

// The engine start (startEngine) hands the job's merge-gate env source
// to the AgentStarter, live per derivation: the claimed job's dispatches
// read the workspace yaml's `merge:` section at dispatch time.
func TestMergeEnvRidesTheEngineStart(t *testing.T) {
	setGitIdentity(t)
	wfDir := laneBundle(t, w079Lane)
	hub := newFakeHub()
	ws := filepath.Join(t.TempDir(), "ws")
	if err := os.MkdirAll(ws, 0o755); err != nil {
		t.Fatal(err)
	}
	sp := &scriptedSpawner{}
	inner := scriptedEngineStarter(sp)
	var mergeEnv func() []string
	cfg := Config{
		MachineID:     "m-test",
		Mapping:       mappingFor(ws, "proj"),
		DataDir:       filepath.Join(t.TempDir(), "data"),
		MaxRecoveries: 2,
		AgentStarter: func(ctx context.Context, in AgentStartInput) (AgentHandle, error) {
			mergeEnv = in.MergeEnv
			return inner(ctx, in)
		},
	}
	toOB := supervise.NewQueue[protocol.RTMsg]()
	fromOB := supervise.NewQueue[protocol.OBMsg]()
	r := New(cfg, hub, sp, toOB, fromOB)
	hub.capsuleRepoBase = filepath.Join(r.cfg.DataDir, "capsule-remotes")
	r.cfg.GitRemoteBase = hub.capsuleRepoBase
	r.cfg.WorkflowsDir = wfDir

	writeWorkspaceYaml(t, ws, "steps:\n  proj:\n    fix: { models: [pi:w50/code-a] }\n"+
		"merge:\n  proj:\n    optimistic: whitelist\n    whitelist: [cpm-for-legal#805]\n")
	if err := r.Start(context.Background(), "wi_w050mrgenv", StartOpts{}); err != nil {
		t.Fatalf("Start: %v", err)
	}
	if mergeEnv == nil {
		t.Fatal("the engine start must carry the job's merge-gate env source")
	}
	if got := mergeEnv(); !slices.Equal(got, []string{
		spawn.EnvMergeOptimistic + "=whitelist",
		spawn.EnvMergeWhitelist + "=cpm-for-legal#805",
	}) {
		t.Fatalf("merge env %v, want the declared mode and whitelist", got)
	}
	if err := r.Stop(context.Background(), "wi_w050mrgenv", protocol.FinishWrapped); err != nil {
		t.Fatalf("Stop: %v", err)
	}
}
