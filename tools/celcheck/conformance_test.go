// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"

	"cel.dev/cel-go/cel"
	"go.yaml.in/yaml/v3"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

// The compile tool's half of the supported-profile conformance run (spec 002, FR-035, FR-038; SC-001, SC-006).
// `just cel-conformance` runs it and the host's half, packages/benchhand-core/tests/cel/test_conformance.py, over the
// same case sets in tests/fixtures/cel/. Each set gives one verdict per case, as a string, and the verdicts the case
// file expects are compared with the run's as a whole: a case the run didn't make and a case that gave another
// verdict both fail, each by name. The host evaluates and the tool doesn't, so the evaluations of the presence and
// explanation cases are the host's alone.

const (
	conformanceCases = "../../tests/fixtures/cel"
	scopesFile       = "../../contracts/cel/scopes.yaml"
)

var sc001Kinds = []string{"wrong_field", "wrong_operand", "undeclared_variable"}

// verdicts maps a case's name to what an engine gave for it.
type verdicts map[string]string

// diffVerdicts lists each way got differs from want: a case the run didn't make, one the case file doesn't hold
// and one that gave another verdict.
func diffVerdicts(want, got verdicts) []string {
	var lines []string
	for _, name := range slices.Sorted(maps.Keys(want)) {
		switch gave, ran := got[name]; {
		case !ran:
			lines = append(lines, name+": not run")
		case gave != want[name]:
			lines = append(lines, fmt.Sprintf("%s: gave %q, the case file expects %q", name, gave, want[name]))
		}
	}
	for _, name := range slices.Sorted(maps.Keys(got)) {
		if _, held := want[name]; !held {
			lines = append(lines, name+": not in the case file")
		}
	}
	return lines
}

func requireSame(t *testing.T, want, got verdicts) {
	t.Helper()
	if len(want) == 0 {
		t.Fatal("no case to run")
	}
	if lines := diffVerdicts(want, got); len(lines) > 0 {
		t.Fatalf("the run differs from the case file:\n%s", strings.Join(lines, "\n"))
	}
}

func loadCases[T any](t *testing.T, set string) (file T) {
	t.Helper()
	if err := yaml.Unmarshal(mustRead(t, filepath.Join(conformanceCases, set, "cases.yaml")), &file); err != nil {
		t.Fatalf("%s: %v", set, err)
	}
	return file
}

// generatedScopes generates the test-only scopes of tests/fixtures/cel/test-scopes.yaml, as the host's tests do, and
// returns the folder of their profiles. Without uv and buf the test is skipped on a developer's machine; CI installs
// both, so a missing one fails there and no case drops out.
func generatedScopes(t *testing.T) string {
	t.Helper()
	for _, tool := range []string{"uv", "buf"} {
		if _, err := exec.LookPath(tool); err != nil {
			if os.Getenv("CI") != "" {
				t.Fatalf("%s isn't installed: the generated test scopes need it, and CI installs it (mise.toml)", tool)
			}
			t.Skipf("%s isn't installed: run `mise install` to generate the test scopes", tool)
		}
	}
	dir := t.TempDir()
	command := exec.Command("uv", "run", "--all-packages", "--locked", "python", "-m", "contracts_gen", "fixture-scopes", dir)
	command.Dir = "../.."
	command.Env = append(os.Environ(), "PYTHONPATH=tools/gen")
	if output, err := command.CombinedOutput(); err != nil {
		t.Fatalf("generating the fixture scopes: %v\n%s", err, output)
	}
	return filepath.Join(dir, "cel")
}

// manifestOf is the manifest of a shipped scope, or of a test-only one in the generated folder.
func manifestOf(scope, generated string) string {
	if strings.HasPrefix(scope, "test.") {
		return filepath.Join(generated, scope+".profile.json")
	}
	return filepath.Join(celPackageData, scope+".profile.json")
}

var place = regexp.MustCompile(`^line (\d+), column (\d+):`)

// refusalVerdict is each finding of a standalone expression's refusal as code@line:column, from the place its
// message names: the expression is no file, so the finding carries no line or column field.
func refusalVerdict(t *testing.T, stdout string) string {
	t.Helper()
	var found []string
	for _, finding := range findingLines(t, stdout) {
		at := place.FindStringSubmatch(finding.Message)
		if at == nil || finding.Line != nil || finding.Column != nil || finding.HostPath != nil || finding.Path != nil {
			t.Fatalf("finding %+v names no place in its message, or names a file", finding)
		}
		found = append(found, fmt.Sprintf("%s@%s:%s", finding.Code, at[1], at[2]))
	}
	return strings.Join(found, ",")
}

// checkVerdict runs `check` on an expression: "accepted", or the refusal's findings. The tool knows the slot of a
// shipped scope only (contracts.ScopeSlots), so an expression of a test-only scope runs the same check in process,
// with the type of the slot test-scopes.yaml gives the scope.
func checkVerdict(t *testing.T, scope, generated, expression string) string {
	t.Helper()
	manifest := manifestOf(scope, generated)
	var code int
	var stdout, stderr strings.Builder
	if strings.HasPrefix(scope, "test.") {
		verified, built, failed := loadEnv(manifest, &stdout, &stderr)
		if built == nil {
			t.Fatalf("%s: exit %d, %s%s", scope, failed, stdout.String(), stderr.String())
		}
		code = checkExpression(verified, built, scope, testSlotType(t, scope), expression, &stdout, &stderr)
	} else {
		var out, errOut string
		code, out, errOut = runTool("check", "--scope", manifest, expression)
		stdout.WriteString(out)
		stderr.WriteString(errOut)
	}
	switch {
	case code == 0 && stdout.Len() == 0 && stderr.Len() == 0:
		return "accepted"
	case code == 1 && stderr.Len() == 0:
		return refusalVerdict(t, stdout.String())
	}
	t.Fatalf("check %q: exit %d, stdout %q, stderr %q", expression, code, stdout.String(), stderr.String())
	return ""
}

// testSlotType is the type of the slot a test-only scope types.
func testSlotType(t *testing.T, scope string) *cel.Type {
	t.Helper()
	var file struct {
		Scopes []struct {
			Name string `yaml:"name"`
			Slot string `yaml:"slot"`
		} `yaml:"scopes"`
	}
	if err := yaml.Unmarshal(mustRead(t, filepath.Join(conformanceCases, "test-scopes.yaml")), &file); err != nil {
		t.Fatal(err)
	}
	for _, found := range file.Scopes {
		if found.Name != scope {
			continue
		}
		if found.Slot == "gate_requirement" {
			return cel.BoolType
		}
		if output, ok := profile.KindOutputType(contracts.RuleListKind(found.Slot)); ok {
			return output
		}
		t.Fatalf("%s: no output type known for slot %s", scope, found.Slot)
	}
	t.Fatalf("%s: not a scope of test-scopes.yaml", scope)
	return nil
}

func outputType(t *testing.T, manifest, expression string) string {
	t.Helper()
	_, built, code := loadEnv(manifest, io.Discard, io.Discard)
	if built == nil {
		t.Fatalf("%s: exit %d", manifest, code)
	}
	checked, issues := built.Compile(expression)
	if issues != nil && issues.Err() != nil {
		t.Fatalf("%s: %v", expression, issues.Err())
	}
	return checked.OutputType().String()
}

// --- accept ---------------------------------------------------------------------------------------------------

type scopedCase struct {
	Name       string `yaml:"name"`
	Kind       string `yaml:"kind"`
	Scope      string `yaml:"scope"`
	Expression string `yaml:"expression"`
	Type       string `yaml:"type"`
	Code       string `yaml:"code"`
	Line       int    `yaml:"line"`
	Column     int    `yaml:"column"`
}

type scopedCases struct {
	Cases []scopedCase `yaml:"cases"`
}

func runAccept(t *testing.T, cases []scopedCase) verdicts {
	got := verdicts{}
	for _, c := range cases {
		got[c.Name] = checkVerdict(t, c.Scope, "", c.Expression)
		if got[c.Name] == "accepted" {
			got[c.Name] += ":" + outputType(t, manifestOf(c.Scope, ""), c.Expression)
		}
	}
	return got
}

func TestConformanceAcceptCasesAreAcceptedWithTheirType(t *testing.T) {
	cases := loadCases[scopedCases](t, "accept").Cases
	want := verdicts{}
	for _, c := range cases {
		want[c.Name] = "accepted:" + c.Type
	}
	requireSame(t, want, runAccept(t, cases))
}

// --- reject, and SC-001 in every shipped scope ------------------------------------------------------------------

func runReject(t *testing.T, cases []scopedCase, generated string) verdicts {
	got := verdicts{}
	for _, c := range cases {
		got[c.Name] = checkVerdict(t, c.Scope, generated, c.Expression)
	}
	return got
}

func TestConformanceRejectCasesAreRefusedAtTheirPlace(t *testing.T) {
	cases := loadCases[scopedCases](t, "reject").Cases
	want := verdicts{}
	for _, c := range cases {
		want[c.Name] = fmt.Sprintf("%s@%d:%d", c.Code, c.Line, c.Column)
	}
	requireSame(t, want, runReject(t, cases, generatedScopes(t)))
}

// uncovered lists each shipped scope that lacks an SC-001 reject case: all but the omitted field's, which a scope
// needs when it omits a field.
func uncovered(cases []scopedCase, scopes []shippedScope) []string {
	have := map[[2]string]bool{}
	for _, c := range cases {
		have[[2]string{c.Scope, c.Kind}] = true
	}
	var missing []string
	for _, scope := range scopes {
		kinds := slices.Clone(sc001Kinds)
		if len(scope.Omit) > 0 {
			kinds = append(kinds, "omitted_field")
		}
		for _, kind := range kinds {
			if !have[[2]string{scope.Name, kind}] {
				missing = append(missing, scope.Name+" has no "+kind+" case")
			}
		}
	}
	return missing
}

type shippedScope struct {
	Name string `yaml:"name"`
	Omit []any  `yaml:"omit"`
}

func shippedScopes(t *testing.T) []shippedScope {
	t.Helper()
	var file struct {
		Scopes []shippedScope `yaml:"scopes"`
	}
	if err := yaml.Unmarshal(mustRead(t, scopesFile), &file); err != nil || len(file.Scopes) == 0 {
		t.Fatalf("%s: %d scopes, %v", scopesFile, len(file.Scopes), err)
	}
	return file.Scopes
}

func TestConformanceEveryShippedScopeHasEachSC001RejectCase(t *testing.T) {
	cases := loadCases[scopedCases](t, "reject").Cases
	if missing := uncovered(cases, shippedScopes(t)); len(missing) > 0 {
		t.Fatalf("%s", strings.Join(missing, "\n"))
	}
}

func TestConformanceAShippedScopeWithoutARejectCaseFailsTheRun(t *testing.T) {
	cases := loadCases[scopedCases](t, "reject").Cases
	scopes := shippedScopes(t)
	dropped := slices.DeleteFunc(slices.Clone(cases), func(c scopedCase) bool { return c.Name == "flow.edge.wrong_operand" })
	if got := uncovered(dropped, scopes); !slices.Equal(got, []string{"flow.edge has no wrong_operand case"}) {
		t.Errorf("a dropped case: %v", got)
	}
	for i := range scopes {
		if scopes[i].Name == "flow.edge" {
			scopes[i].Omit = []any{"x"}
		}
	}
	if got := uncovered(cases, scopes); !slices.Equal(got, []string{"flow.edge has no omitted_field case"}) {
		t.Errorf("a scope that omits a field: %v", got)
	}
}

// --- a run that drops a case or gives another verdict fails ---------------------------------------------------------

func TestConformanceARunWithoutACaseOrWithAnotherVerdictFails(t *testing.T) {
	cases := loadCases[scopedCases](t, "accept").Cases
	want := verdicts{}
	for _, c := range cases {
		want[c.Name] = "accepted:" + c.Type
	}
	if got := diffVerdicts(want, runAccept(t, cases[1:])); !slices.Equal(got, []string{cases[0].Name + ": not run"}) {
		t.Errorf("a dropped case: %v", got)
	}
	if got := diffVerdicts(verdicts{"a": "x"}, verdicts{"a": "y", "b": "x"}); !slices.Equal(got,
		[]string{`a: gave "y", the case file expects "x"`, "b: not in the case file"}) {
		t.Errorf("another verdict: %v", got)
	}
}

// --- profile --------------------------------------------------------------------------------------------------

type profileCase struct {
	Name          string         `yaml:"name"`
	Manifest      map[string]any `yaml:"manifest"`
	DescriptorSet string         `yaml:"descriptor_set"`
	Refused       []string       `yaml:"refused"`
}

type profileCases struct {
	Scope string        `yaml:"scope"`
	Cases []profileCase `yaml:"cases"`
}

// profileCopy writes a copy of the scope's manifest and descriptor set with the case's edit.
func profileCopy(t *testing.T, scope string, c profileCase) string {
	t.Helper()
	manifest := map[string]any{}
	if err := json.Unmarshal(mustRead(t, filepath.Join(celPackageData, scope+".profile.json")), &manifest); err != nil {
		t.Fatal(err)
	}
	maps.Copy(manifest, c.Manifest)
	encoded, err := json.MarshalIndent(manifest, "", "  ")
	if err != nil {
		t.Fatal(err)
	}
	set := mustRead(t, filepath.Join(celPackageData, scope+".binpb"))
	if c.DescriptorSet == "flip_last_byte" {
		set[len(set)-1] ^= 0x01
	}
	dir := t.TempDir()
	writeFile(t, filepath.Join(dir, scope+".binpb"), set)
	return writeFile(t, filepath.Join(dir, scope+".profile.json"), encoded)
}

func runProfile(t *testing.T, file profileCases) verdicts {
	got := verdicts{}
	for _, c := range file.Cases {
		path := profileCopy(t, file.Scope, c)
		code, stdout, stderr := runTool("check", "--scope", path, "true")
		switch {
		case code == 0 && stdout == "" && stderr == "":
			got[c.Name] = "loads"
		case code == 1 && stderr == "":
			var codes []string
			for _, finding := range findingLines(t, stdout) {
				codes = append(codes, string(finding.Code))
			}
			got[c.Name] = strings.Join(codes, ",")
		default:
			t.Fatalf("%s: exit %d, stdout %q, stderr %q", c.Name, code, stdout, stderr)
		}
	}
	return got
}

func TestConformanceProfileCasesAreRefusedWithTheirCodes(t *testing.T) {
	file := loadCases[profileCases](t, "profile")
	want := verdicts{}
	for _, c := range file.Cases {
		want[c.Name] = strings.Join(c.Refused, ",")
		if len(c.Refused) == 0 {
			want[c.Name] = "loads"
		}
	}
	requireSame(t, want, runProfile(t, file))
}

// --- presence -------------------------------------------------------------------------------------------------

type presenceCase struct {
	Name       string  `yaml:"name"`
	Expression string  `yaml:"expression"`
	Refused    [][]any `yaml:"refused"`
}

func TestConformancePresenceCasesGiveTheirVerdict(t *testing.T) {
	file := loadCases[struct {
		Scope string         `yaml:"scope"`
		Cases []presenceCase `yaml:"cases"`
	}](t, "presence")
	generated := generatedScopes(t)
	want, got := wantPresence(file.Cases), verdicts{}
	for _, c := range file.Cases {
		got[c.Name] = checkVerdict(t, file.Scope, generated, c.Expression)
	}
	requireSame(t, want, got)
}

// wantPresence is the case file's verdict of every case, built from the whole file before any case runs, so a case
// the run skips is missing from got only.
func wantPresence(cases []presenceCase) verdicts {
	want := verdicts{}
	for _, c := range cases {
		var refused []string
		for _, entry := range c.Refused {
			refused = append(refused, fmt.Sprintf("%v@%v:%v", entry[0], entry[1], entry[2]))
		}
		want[c.Name] = strings.Join(refused, ",")
		if len(refused) == 0 {
			want[c.Name] = "accepted"
		}
	}
	return want
}

// --- the lists that compile, and those that refuse --------------------------------------------------------------

type listCase struct {
	File         string `yaml:"file"`
	Kind         string `yaml:"kind"`
	Explanations *bool  `yaml:"explanations"`
	Code         string `yaml:"code"`
	Line         int    `yaml:"line"`
	Column       int    `yaml:"column"`
	At           []struct {
		Line   int `yaml:"line"`
		Column int `yaml:"column"`
	} `yaml:"at"`
}

// wantList is what the case file expects of compiling the list: its refusals, or that it compiles.
func wantList(c listCase) string {
	switch {
	case c.Explanations != nil && *c.Explanations:
		return "compiled+explanation"
	case c.Explanations != nil:
		return "compiled"
	case len(c.At) > 0:
		var found []string
		for _, at := range c.At {
			found = append(found, fmt.Sprintf("%s@%d:%d", c.Code, at.Line, at.Column))
		}
		return strings.Join(found, ",")
	}
	return fmt.Sprintf("%s@%d:%d", c.Code, c.Line, c.Column)
}

// compileVerdict compiles the list in a folder of its own: its refusals as code@line:column, or whether the bundle
// it wrote holds an explanation.
func compileVerdict(t *testing.T, set string, c listCase) string {
	t.Helper()
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, c.File+".celpolicy"), mustRead(t, filepath.Join(conformanceCases, set, c.File+".celpolicy")))
	scope := filepath.Join(celPackageData, "rule_list."+c.Kind+".profile.json")
	code, stdout, stderr := runTool("compile", "--scope", scope, "--kind", c.Kind, list)
	switch {
	case code == 1 && stderr == "":
		return filePlaces(t, c.File, stdout)
	case code == 0 && stdout == "" && stderr == "":
		return bundleVerdict(t, filepath.Join(dir, c.File+".celbundle.json"))
	}
	t.Fatalf("%s: exit %d, stdout %q, stderr %q", c.File, code, stdout, stderr)
	return ""
}

// filePlaces is each finding of a refusal as code@line:column, from the line and column it carries.
func filePlaces(t *testing.T, file, stdout string) string {
	t.Helper()
	var found []string
	for _, finding := range findingLines(t, stdout) {
		if finding.Line == nil || finding.Column == nil {
			t.Fatalf("%s: finding %+v names no line and column", file, finding)
		}
		found = append(found, fmt.Sprintf("%s@%d:%d", finding.Code, *finding.Line, *finding.Column))
	}
	return strings.Join(found, ",")
}

func bundleVerdict(t *testing.T, path string) string {
	t.Helper()
	var bundle map[string]json.RawMessage
	if err := json.Unmarshal(mustRead(t, path), &bundle); err != nil {
		t.Fatal(err)
	}
	if _, explained := bundle["explanation"]; explained {
		return "compiled+explanation"
	}
	return "compiled"
}

func runLists(t *testing.T, set string, cases []listCase) verdicts {
	got := verdicts{}
	for _, c := range cases {
		got[c.File] = compileVerdict(t, set, c)
	}
	return got
}

func listVerdicts(cases []listCase) verdicts {
	want := verdicts{}
	for _, c := range cases {
		want[c.File] = wantList(c)
	}
	return want
}

func TestConformanceExplanationCasesCompileOrAreRefusedAsTheFileSays(t *testing.T) {
	cases := loadCases[struct {
		Cases []listCase `yaml:"cases"`
	}](t, "explanations").Cases
	requireSame(t, listVerdicts(cases), runLists(t, "explanations", cases))
}

func TestConformancePolicyRefusalsAreRefusedAtTheirPlace(t *testing.T) {
	cases := loadCases[struct {
		Cases []listCase `yaml:"cases"`
	}](t, "policy-refusals").Cases
	requireSame(t, listVerdicts(cases), runLists(t, "policy-refusals", cases))
}

// --- the stale bundles ----------------------------------------------------------------------------------------

func TestConformanceStaleBundlesAreRefusedWithTheirCodeAndReason(t *testing.T) {
	cases := loadCases[struct {
		Cases []staleCase `yaml:"cases"`
	}](t, "stale").Cases
	want, got := verdicts{"valid": "loads"}, verdicts{}
	for _, c := range cases {
		want[c.File] = c.Code + "/" + c.Reason
	}
	if code, findings := verifyFixture(t, "valid"); code == 0 && findings == nil {
		got["valid"] = "loads"
	}
	for _, c := range cases {
		code, findings := verifyFixture(t, c.File)
		if code != 1 || len(findings) != 1 {
			t.Fatalf("%s: exit %d, findings %+v", c.File, code, findings)
		}
		reason := c.Reason
		if !strings.Contains(findings[0].Message, reason) {
			reason = "?"
		}
		got[c.File] = string(findings[0].Code) + "/" + reason
	}
	requireSame(t, want, got)
}
