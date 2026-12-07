package workspace

// merge_optimistic_test.go: the optional `merge:` top-level section of
// .polyforge.yaml — the merge gate's optimistic landing switch
// (merge.<project>.optimistic: off | whitelist | on, default off) and
// the whitelist of work-item slugs the `whitelist` mode lands
// optimistically (merge.<project>.whitelist). The section is parsed
// strictly: unknown values, unknown keys and unknown shapes are refused
// whole, an unmapped project is refused like `tiers:`'s, and the
// accessor answers `off` for a project that declared nothing.

import (
	"reflect"
	"strings"
	"testing"
)

func TestMergeOptimistic(t *testing.T) {
	ok := "steps:\n  p:\n    default: { models: [\"pi:m\"] }\n"
	cases := []struct {
		name    string
		body    string
		want    MergeSettings // when wantMerge is true
		wantNil bool          // the section governs nothing
		errPart string        // the refusal must carry it
	}{
		{
			name: "whitelist 模式带白名单",
			body: "merge:\n  p:\n    optimistic: whitelist\n    whitelist: [\"cpm-for-legal#805\", \"other#3\"]\n" + ok,
			want: MergeSettings{Optimistic: "whitelist", Whitelist: []string{"cpm-for-legal#805", "other#3"}},
		},
		{
			name: "off 显式",
			body: "merge:\n  p:\n    optimistic: off\n" + ok,
			want: MergeSettings{Optimistic: "off"},
		},
		{
			name: "on",
			body: "merge:\n  p:\n    optimistic: on\n" + ok,
			want: MergeSettings{Optimistic: "on"},
		},
		{
			name: "缺 optimistic 键默认 off（白名单照读，whitelist 模式才生效）",
			body: "merge:\n  p:\n    whitelist: [\"cpm-for-legal#805\"]\n" + ok,
			want: MergeSettings{Optimistic: "off", Whitelist: []string{"cpm-for-legal#805"}},
		},
		{
			name:    "无 merge 节",
			body:    ok,
			wantNil: true,
		},
		{
			name:    "merge 节为空",
			body:    "merge:\n" + ok,
			wantNil: true,
		},
		{
			name:    "optimistic 是布尔",
			body:    "merge:\n  p:\n    optimistic: true\n" + ok,
			errPart: "merge.p.optimistic: must be one of `off`, `whitelist`, `on`",
		},
		{
			name:    "optimistic 是未知值",
			body:    "merge:\n  p:\n    optimistic: always\n" + ok,
			errPart: "merge.p.optimistic: must be one of `off`, `whitelist`, `on`",
		},
		{
			name:    "whitelist 不是列表",
			body:    "merge:\n  p:\n    optimistic: whitelist\n    whitelist: \"cpm-for-legal#805\"\n" + ok,
			errPart: "merge.p.whitelist: must be a list of work-item slugs (non-empty strings)",
		},
		{
			name:    "whitelist 有空串",
			body:    "merge:\n  p:\n    optimistic: whitelist\n    whitelist: [\"cpm-for-legal#805\", \"\"]\n" + ok,
			errPart: "merge.p.whitelist: must be a list of work-item slugs (non-empty strings)",
		},
		{
			name:    "whitelist 有非字符串项",
			body:    "merge:\n  p:\n    optimistic: whitelist\n    whitelist: [\"cpm-for-legal#805\", 42]\n" + ok,
			errPart: "merge.p.whitelist: must be a list of work-item slugs (non-empty strings)",
		},
		{
			name:    "whitelist 重复 slug",
			body:    "merge:\n  p:\n    optimistic: whitelist\n    whitelist: [\"cpm-for-legal#805\", \"cpm-for-legal#805\"]\n" + ok,
			errPart: `merge.p.whitelist[1]: repeats "cpm-for-legal#805"`,
		},
		{
			name:    "项目条目带未知键",
			body:    "merge:\n  p:\n    colour: red\n" + ok,
			errPart: "merge.p.colour: not allowed (a project entry's keys are `optimistic` and `whitelist`)",
		},
		{
			name:    "项目条目为空",
			body:    "merge:\n  p:\n" + ok,
			errPart: "merge.p: entry is empty — declare `optimistic` or `whitelist`, or remove it",
		},
		{
			name:    "merge 节不是映射",
			body:    "merge: [p]\n" + ok,
			errPart: "merge: must be a mapping of project → `{ optimistic: …, whitelist: […] }`",
		},
		{
			name:    "项目条目不是映射",
			body:    "merge:\n  p: [optimistic]\n" + ok,
			errPart: "merge.p: must be a mapping of `{ optimistic: …, whitelist: […] }`",
		},
		{
			name:    "项目未映射进本工作区",
			body:    "merge:\n  zz:\n    optimistic: on\n" + ok,
			errPart: "zz",
		},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			cfg, err := w479Load(t, c.body, "p", "q")
			if c.errPart != "" {
				if err == nil {
					t.Fatalf("refused nowhere, cfg %+v", cfg)
				}
				if !strings.Contains(err.Error(), c.errPart) {
					t.Fatalf("the refusal carries %q: %v", c.errPart, err)
				}
				return
			}
			if err != nil {
				t.Fatalf("loads: %v", err)
			}
			if c.wantNil {
				if cfg.Merge != nil {
					t.Fatalf("governs nothing, got %+v", cfg.Merge)
				}
				return
			}
			if !reflect.DeepEqual(cfg.Merge, map[string]MergeSettings{"p": c.want}) {
				t.Fatalf("Merge = %+v, want p: %+v", cfg.Merge, c.want)
			}
		})
	}

	// the accessor answers the declared settings and `off` everywhere else
	cfg, err := w479Load(t, "merge:\n  p:\n    optimistic: whitelist\n    whitelist: [\"cpm-for-legal#805\"]\n"+ok, "p", "q")
	if err != nil {
		t.Fatal(err)
	}
	if mode, list := cfg.OptimisticMerge("p"); mode != "whitelist" || !reflect.DeepEqual(list, []string{"cpm-for-legal#805"}) {
		t.Fatalf("declared project: %q %v", mode, list)
	}
	for _, project := range []string{"q", "zz"} {
		if mode, list := cfg.OptimisticMerge(project); mode != "off" || list != nil {
			t.Fatalf("undeclared project %s: %q %v", project, mode, list)
		}
	}
	cfg, err = w479Load(t, ok, "p", "q")
	if err != nil {
		t.Fatal(err)
	}
	if mode, list := cfg.OptimisticMerge("p"); mode != "off" || list != nil {
		t.Fatalf("no section: %q %v", mode, list)
	}
}
