// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package lint

import (
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"cel.dev/cel-go/cel"
	"go.yaml.in/yaml/v3"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/descriptorpb"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

const (
	repoRoot  = "../../../.."
	casesPath = repoRoot + "/tests/fixtures/cel/presence/cases.yaml"
)

// generateFixtureScopes generates the test-only scopes of tests/fixtures/cel/test-scopes.yaml into dir, with the
// generator the host's tests use, and returns the folder that holds their profiles. Without uv and buf the test
// is skipped on a developer's machine; CI installs both, so a missing one fails there and no case drops out.
func generateFixtureScopes(t *testing.T, dir string) string {
	t.Helper()
	for _, tool := range []string{"uv", "buf"} {
		if _, err := exec.LookPath(tool); err != nil {
			if os.Getenv("CI") != "" {
				t.Fatalf("%s isn't installed: the generated test scopes need it, and CI installs it (mise.toml)", tool)
			}
			t.Skipf("%s isn't installed: run `mise install` to generate the test scopes", tool)
		}
	}
	command := exec.Command("uv", "run", "--all-packages", "--locked", "python", "-m", "contracts_gen", "fixture-scopes", dir)
	command.Dir = repoRoot
	command.Env = append(os.Environ(), "PYTHONPATH=tools/gen")
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("generating the fixture scopes: %v\n%s", err, output)
	}
	return filepath.Join(dir, "cel")
}

// presenceCase is one case of the shared file. A case's activation and value are the host's to run on eval.
type presenceCase struct {
	Name       string  `yaml:"name"`
	Expression string  `yaml:"expression"`
	Refused    [][]any `yaml:"refused"`
}

type presenceFile struct {
	Scope string         `yaml:"scope"`
	Cases []presenceCase `yaml:"cases"`
}

func loadPresence(t *testing.T) presenceFile {
	t.Helper()
	data, err := os.ReadFile(casesPath)
	if err != nil {
		t.Fatal(err)
	}
	var file presenceFile
	if err := yaml.Unmarshal(data, &file); err != nil {
		t.Fatal(err)
	}
	return file
}

// scopeOf builds the environment of a scope's manifest and indexes its descriptor set.
func scopeOf(t *testing.T, folder, scope string) (*cel.Env, *Fields) {
	t.Helper()
	verified, err := profile.Load(filepath.Join(folder, scope+".profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	env, err := profile.NewEnv(verified)
	if err != nil {
		t.Fatal(err)
	}
	set := &descriptorpb.FileDescriptorSet{}
	if err := proto.Unmarshal(verified.DescriptorSet, set); err != nil {
		t.Fatal(err)
	}
	return env, NewFields(set)
}

func lintExpression(t *testing.T, env *cel.Env, fields *Fields, expression string) []Refusal {
	t.Helper()
	checked, issues := env.Compile(expression)
	if issues != nil && issues.Err() != nil {
		t.Fatalf("%s doesn't check: %v", expression, issues.Err())
	}
	refused, err := Check(checked.NativeRep(), fields)
	if err != nil {
		t.Fatal(err)
	}
	return refused
}

// Every case of the file the host's lint runs (packages/benchhand-core/tests/cel/test_presence.py) gives its
// verdict: the same refusals at the same lines and columns, none for a passing case.
func TestEverySharedPresenceCaseGivesItsVerdict(t *testing.T) {
	file := loadPresence(t)
	env, fields := scopeOf(t, generateFixtureScopes(t, t.TempDir()), file.Scope)
	if len(file.Cases) == 0 {
		t.Fatal("the case file holds no case")
	}
	for _, c := range file.Cases {
		t.Run(c.Name, func(t *testing.T) {
			want := []Refusal{}
			for _, entry := range c.Refused {
				want = append(want, Refusal{entry[0].(string), entry[1].(int), entry[2].(int)})
			}
			got := lintExpression(t, env, fields, c.Expression)
			if !slices.Equal(got, want) {
				t.Fatalf("%s: refused %v, want %v", c.Expression, got, want)
			}
		})
	}
}

const (
	shippedScopes = repoRoot + "/packages/benchhand-contracts/src/benchhand_contracts/cel"
	current       = "record.selection.current"
)

// A read its own has() decides passes, as on the host (test_presence.py): the guard positions of FR-031.
func TestAReadItsOwnHasDecidesPasses(t *testing.T) {
	env, fields := scopeOf(t, shippedScopes, "flow.gate")
	for _, expression := range []string{
		"has(" + current + ") && " + current,
		"has(" + current + ") && !" + current,
		"has(" + current + ") && record.use_case.present && !" + current,
		"!has(" + current + ") || " + current,
		"has(" + current + ") ? !" + current + " : false",
		"!has(" + current + ") ? false : !" + current,
		"!(!has(" + current + ") || !" + current + ")",
		"has(" + current + ") && [1].all(x, !" + current + ")",
		"[record.selection].all(s, has(s.current) && !s.current)",
		"record.selection.?current.orValue(true)",
		"record.selection.decision.present",
	} {
		t.Run(expression, func(t *testing.T) {
			if refused := lintExpression(t, env, fields, expression); len(refused) != 0 {
				t.Fatalf("refused %v", refused)
			}
		})
	}
}

// A read no has() of its own path decides is refused at its first identifier, as on the host.
func TestAReadNoHasOfItsOwnPathDecidesIsRefused(t *testing.T) {
	env, fields := scopeOf(t, shippedScopes, "flow.gate")
	// read is the text of the refused read, its first occurrence in the expression, with a leading ! skipped.
	cases := []struct{ expression, read string }{
		{"!" + current, current},
		{current + " && has(" + current + ")", current},
		{"has(" + current + ") || !" + current, "!" + current},
		{"!has(" + current + ") ? !" + current + " : false", "!" + current},
		{"(has(" + current + ") && record.use_case.present) || !" + current, "!" + current},
		{"has(record.selection.decision) && !" + current, "!" + current},
		{"[record.selection].all(s, !s.current)", "s.current"},
	}
	for _, c := range cases {
		t.Run(c.expression, func(t *testing.T) {
			column := strings.Index(c.expression, c.read) + 1
			if strings.HasPrefix(c.read, "!") {
				column++
			}
			want := []Refusal{{CodeUnguarded, 1, column}}
			if got := lintExpression(t, env, fields, c.expression); !slices.Equal(got, want) {
				t.Fatalf("refused %v, want %v", got, want)
			}
		})
	}
}

// The comprehension's own variable record shadows the guard on the path it roots: the inner read is refused at
// its own column, the second occurrence of the path. The shared file holds the same case on the part scope.
func TestAComprehensionVariableShadowsTheGuardOnItsPath(t *testing.T) {
	env, fields := scopeOf(t, shippedScopes, "flow.gate")
	expression := "has(" + current + ") && [record].all(record, !" + current + ")"
	want := []Refusal{{CodeUnguarded, 1, strings.LastIndex(expression, current) + 1}}
	if got := lintExpression(t, env, fields, expression); !slices.Equal(got, want) {
		t.Fatalf("refused %v, want %v", got, want)
	}
}

func TestEachUnguardedReadIsRefusedAtItsLineAndColumn(t *testing.T) {
	env, fields := scopeOf(t, shippedScopes, "flow.gate")
	got := lintExpression(t, env, fields, "record.use_case.present\n  && !"+current+"\n  || "+current)
	want := []Refusal{{CodeUnguarded, 2, 7}, {CodeUnguarded, 3, 6}}
	if !slices.Equal(got, want) {
		t.Fatalf("refused %v, want %v", got, want)
	}
}

// A message or field the descriptor set doesn't hold is the lint's own error, never a pass.
func TestAMessageTheDescriptorSetDoesNotHoldIsAnErrorNotAPass(t *testing.T) {
	env, _ := scopeOf(t, shippedScopes, "flow.gate")
	checked, issues := env.Compile("has(" + current + ") && " + current)
	if issues != nil && issues.Err() != nil {
		t.Fatal(issues.Err())
	}
	refused, err := Check(checked.NativeRep(), NewFields(&descriptorpb.FileDescriptorSet{}))
	if err == nil || refused != nil {
		t.Fatalf("refused %v, error %v; want an error and no verdict", refused, err)
	}
}

func TestAnExpressionThatIsNotCheckedIsAnErrorNotAPass(t *testing.T) {
	env, fields := scopeOf(t, shippedScopes, "flow.gate")
	parsed, issues := env.Parse(current)
	if issues != nil && issues.Err() != nil {
		t.Fatal(issues.Err())
	}
	if refused, err := Check(parsed.NativeRep(), fields); err == nil || refused != nil {
		t.Fatalf("refused %v, error %v; want an error and no verdict", refused, err)
	}
}
