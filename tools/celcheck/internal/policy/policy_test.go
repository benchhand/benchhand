// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package policy

import (
	"errors"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"

	"cel.dev/cel-go/cel"
	"go.yaml.in/yaml/v3"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

const (
	celPackageData   = "../../../../packages/benchhand-contracts/src/benchhand_contracts/cel"
	refusalFixtures  = "../../../../tests/fixtures/cel/policy-refusals"
	explanationCases = "../../../../tests/fixtures/cel/explanations"
	yamlRefusals     = "../../../../tests/fixtures/cel/yaml-refusals"
)

type position struct {
	Line   int `yaml:"line"`
	Column int `yaml:"column"`
}

// fixtureCase is one entry of a fixture folder's cases.yaml.
type fixtureCase struct {
	File         string     `yaml:"file"`
	Kind         string     `yaml:"kind"`
	Code         string     `yaml:"code"`
	Line         int        `yaml:"line"`
	Column       int        `yaml:"column"`
	At           []position `yaml:"at"`
	Explanations bool       `yaml:"explanations"`
}

func loadCases(t *testing.T, dir string) []fixtureCase {
	t.Helper()
	var file struct {
		Cases []fixtureCase `yaml:"cases"`
	}
	if err := yaml.Unmarshal(readFile(t, filepath.Join(dir, "cases.yaml")), &file); err != nil {
		t.Fatal(err)
	}
	if len(file.Cases) == 0 {
		t.Fatalf("%s lists no case", dir)
	}
	return file.Cases
}

func readFile(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// compileFixture compiles a list of a fixture folder in the environment of its kind's shipped scope.
func compileFixture(t *testing.T, dir string, c fixtureCase) (*Compiled, string, error) {
	t.Helper()
	scope := "rule_list." + c.Kind
	verified, err := profile.Load(filepath.Join(celPackageData, scope+".profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	built, err := profile.NewEnv(verified)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, c.File+".celpolicy")
	compiled, err := Compile(built, scope, path, path, readFile(t, path), contracts.RuleListKind(c.Kind))
	return compiled, path, err
}

func refusalOf(t *testing.T, err error) *profile.Refusal {
	t.Helper()
	var refusal *profile.Refusal
	if !errors.As(err, &refusal) {
		t.Fatalf("err = %v, want a refusal", err)
	}
	return refusal
}

func assertFinding(t *testing.T, finding contracts.Finding, path, scope, code string, at position) {
	t.Helper()
	if string(finding.Code) != code || finding.Severity != contracts.FindingSeverityError {
		t.Errorf("finding %s/%s, want error %s", finding.Severity, finding.Code, code)
	}
	if finding.HostPath == nil || *finding.HostPath != path {
		t.Errorf("host_path %v, want %s", finding.HostPath, path)
	}
	assertPosition(t, finding, at)
	if finding.Subject == nil || *finding.Subject != scope {
		t.Errorf("subject %v, want %s", finding.Subject, scope)
	}
}

func assertPosition(t *testing.T, finding contracts.Finding, at position) {
	t.Helper()
	if finding.Line == nil || finding.Column == nil || int(*finding.Line) != at.Line || int(*finding.Column) != at.Column {
		t.Errorf("%s: position %v:%v, want %d:%d", finding.Code, finding.Line, finding.Column, at.Line, at.Column)
	}
}

// Each fixture is refused with its code, naming the list file and the line and column of the field it refuses,
// and never compiled.
func TestEachRefusalFixtureIsRefusedWithItsCodeFileLineAndColumn(t *testing.T) {
	cases := loadCases(t, refusalFixtures)
	listed := map[string]bool{}
	for _, c := range cases {
		listed[c.File+".celpolicy"] = true
		t.Run(c.File, func(t *testing.T) {
			compiled, path, err := compileFixture(t, refusalFixtures, c)
			if compiled != nil {
				t.Fatal("the list compiled")
			}
			refusal := refusalOf(t, err)
			if len(refusal.Findings) != 1 {
				t.Fatalf("findings %+v, want exactly one", refusal.Findings)
			}
			assertFinding(t, refusal.Findings[0], path, "rule_list."+c.Kind, c.Code, position{c.Line, c.Column})
		})
	}
	files, err := filepath.Glob(filepath.Join(refusalFixtures, "*.celpolicy"))
	if err != nil || len(files) != len(cases) {
		t.Fatalf("%d fixture files for %d cases: %v", len(files), len(cases), err)
	}
	for _, file := range files {
		if !listed[filepath.Base(file)] {
			t.Errorf("%s has no case", file)
		}
	}
}

// The excluded features of FR-017 and the wrong slot types of FR-018 are each covered: one fixture for each.
func TestTheFixturesCoverEveryExcludedFeatureAndEverySlotType(t *testing.T) {
	have := map[string]bool{}
	for _, c := range loadCases(t, refusalFixtures) {
		have[c.File] = true
	}
	for _, name := range []string{
		"imports", "variables", "aggregate", "nested-rule", "policy-description", "rule-id", "rule-description",
		"choice-unknown-field", "final-conditional", "missing-condition", "missing-output",
		"slot-checks-by-iteration", "slot-rigor", "slot-dispatch", "slot-fidelity",
	} {
		if !have[name] {
			t.Errorf("no refusal fixture %s", name)
		}
	}
}

// A list with an explanation on every choice compiles two checked expressions: the outputs' and the
// explanations', whose type is string.
func TestAListWithExplanationsOnEveryChoiceCompilesTwoCheckedExpressions(t *testing.T) {
	cases := map[string]struct{ output, explanation string }{
		"dispatch-all-explained": {
			output: `(obligation.family == "process") ? "process-check" : ((obligation.family == "geometry") ? "geometry-check" : "unknown")`,
			explanation: `(obligation.family == "process") ? "the obligation is a process check" : ((obligation.family == "geometry") ? ` +
				`("the obligation is a geometry check, level " + obligation.level) : ("no handler for family " + obligation.family))`,
		},
		"checks-all-explained": {
			output:      `(iteration == "1") ? ["intake", "scope"] : []`,
			explanation: `(iteration == "1") ? "the first iteration runs intake and scope" : "later iterations run nothing"`,
		},
	}
	for _, c := range loadCases(t, explanationCases) {
		want, found := cases[c.File]
		if !found {
			continue
		}
		t.Run(c.File, func(t *testing.T) {
			compiled, _, err := compileFixture(t, explanationCases, c)
			if err != nil {
				t.Fatal(err)
			}
			if compiled.Output == nil || compiled.Explanation == nil {
				t.Fatalf("compiled %+v, want an output and an explanation", compiled)
			}
			if !compiled.Output.IsChecked() || !compiled.Explanation.IsChecked() {
				t.Error("an expression isn't checked")
			}
			if !compiled.Explanation.OutputType().IsExactType(cel.StringType) {
				t.Errorf("the explanation's type is %s, want string", compiled.Explanation.OutputType())
			}
			assertUnparsed(t, compiled.Output, want.output)
			assertUnparsed(t, compiled.Explanation, want.explanation)
		})
	}
}

func assertUnparsed(t *testing.T, checked *cel.Ast, want string) {
	t.Helper()
	got, err := cel.AstToString(checked)
	if err != nil {
		t.Fatal(err)
	}
	if got != want {
		t.Errorf("expression %s, want %s", got, want)
	}
}

// A list with no explanation compiles one expression.
func TestAListWithNoExplanationCompilesOneExpression(t *testing.T) {
	for _, c := range loadCases(t, explanationCases) {
		if c.File != "dispatch-none-explained" {
			continue
		}
		compiled, _, err := compileFixture(t, explanationCases, c)
		if err != nil {
			t.Fatal(err)
		}
		if compiled.Output == nil || compiled.Explanation != nil {
			t.Fatalf("compiled %+v, want an output and no explanation", compiled)
		}
		return
	}
	t.Fatal("no fixture dispatch-none-explained")
}

// A list with explanations on only some choices is refused with cel.policy.explanation, one finding at each choice
// that has none: the final choice alone explained leaves every other choice named.
func TestAListWithExplanationsOnSomeChoicesIsRefused(t *testing.T) {
	for _, c := range loadCases(t, explanationCases) {
		if c.Code == "" {
			continue
		}
		t.Run(c.File, func(t *testing.T) {
			compiled, path, err := compileFixture(t, explanationCases, c)
			if compiled != nil {
				t.Fatal("the list compiled")
			}
			refusal := refusalOf(t, err)
			if len(refusal.Findings) != len(c.At) {
				t.Fatalf("findings %+v, want %d", refusal.Findings, len(c.At))
			}
			for i, finding := range refusal.Findings {
				assertFinding(t, finding, path, "rule_list."+c.Kind, c.Code, c.At[i])
			}
		})
	}
}

// The text of a refusal never repeats the list's own values (FR-049): a field name that isn't an identifier is
// shown as "a cel-policy field".
func TestRefusalsDoNotQuoteTheListsValues(t *testing.T) {
	source := "name: dispatch\nrule:\n  match:\n    - output: '\"unknown\"'\n  \"secret value\": x\n"
	c := fixtureCase{File: "unused", Kind: "dispatch"}
	verified, err := profile.Load(filepath.Join(celPackageData, "rule_list.dispatch.profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	built, err := profile.NewEnv(verified)
	if err != nil {
		t.Fatal(err)
	}
	_, err = Compile(built, "rule_list."+c.Kind, "list.celpolicy", "list.celpolicy", []byte(source), contracts.RuleListKindDispatch)
	refusal := refusalOf(t, err)
	if len(refusal.Findings) != 1 || strings.Contains(refusal.Findings[0].Message, "secret") ||
		refusal.Findings[0].Message != "a cel-policy field is outside the restricted profile" {
		t.Fatalf("findings %+v", refusal.Findings)
	}
}

// A file that isn't YAML is refused, never compiled and never an infrastructure error that a caller might retry.
func TestAListThatIsNotYAMLIsRefused(t *testing.T) {
	verified, err := profile.Load(filepath.Join(celPackageData, "rule_list.dispatch.profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	built, err := profile.NewEnv(verified)
	if err != nil {
		t.Fatal(err)
	}
	for _, source := range []string{"name: [", "", "- a\n- b\n"} {
		compiled, err := Compile(built, "rule_list.dispatch", "list.celpolicy", "list.celpolicy", []byte(source), contracts.RuleListKindDispatch)
		if compiled != nil {
			t.Errorf("%q compiled", source)
		}
		_ = refusalOf(t, err)
	}
}

// A list the YAML parser can't read is refused at the line the parser names, with no column, which it never
// names; and with no line at all when the parser names none, never at an invented 1:1.
func TestAListThatIsNotYAMLIsRefusedAtTheParsersLineOnly(t *testing.T) {
	for _, c := range loadCases(t, yamlRefusals) {
		t.Run(c.File, func(t *testing.T) {
			_, path, err := compileFixture(t, yamlRefusals, c)
			refusal := refusalOf(t, err)
			if len(refusal.Findings) != 1 {
				t.Fatalf("findings %+v, want exactly one", refusal.Findings)
			}
			finding := refusal.Findings[0]
			if string(finding.Code) != c.Code || finding.HostPath == nil || *finding.HostPath != path {
				t.Errorf("finding %s at %v, want %s at %s", finding.Code, finding.HostPath, c.Code, path)
			}
			if !atLine(finding, c.Line) || finding.Column != nil {
				t.Errorf("position %s:%s, want line %d (0 for none) and no column", shown(finding.Line), shown(finding.Column), c.Line)
			}
		})
	}
}

// atLine reports whether the finding names the 1-based line, or no line when line is 0.
func atLine(finding contracts.Finding, line int) bool {
	if line == 0 {
		return finding.Line == nil
	}
	return finding.Line != nil && int(*finding.Line) == line
}

// shown is a finding's optional line or column as text.
func shown(value *int64) string {
	if value == nil {
		return "none"
	}
	return strconv.FormatInt(*value, 10)
}

func TestAKindTheToolDoesNotKnowIsAnErrorNotARefusal(t *testing.T) {
	_, err := Compile(nil, "x", "list.celpolicy", "list.celpolicy", nil, "nonsense")
	var refusal *profile.Refusal
	if err == nil || errors.As(err, &refusal) {
		t.Fatalf("err = %v, want a plain error", err)
	}
}
