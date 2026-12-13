// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"bytes"
	"errors"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"go.yaml.in/yaml/v3"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

const gateScope = "flow.gate"

// runTool runs the tool's entry point and returns its exit code, standard output and standard error.
func runTool(args ...string) (int, string, string) {
	var stdout, stderr bytes.Buffer
	code := run(args, &stdout, &stderr)
	return code, stdout.String(), stderr.String()
}

// scopeCopy copies the shipped manifest and descriptor set of the gate scope into a folder of its own, with
// edit applied to the manifest's text and descriptorEdit applied to the descriptor set's bytes, and returns the
// manifest's path.
func scopeCopy(t *testing.T, edit func(string) string, descriptorEdit func([]byte) []byte) string {
	t.Helper()
	manifest, err := os.ReadFile(filepath.Join(celPackageData, gateScope+".profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	set, err := os.ReadFile(filepath.Join(celPackageData, gateScope+".binpb"))
	if err != nil {
		t.Fatal(err)
	}
	dir := t.TempDir()
	path := filepath.Join(dir, gateScope+".profile.json")
	if err := os.WriteFile(path, []byte(edit(string(manifest))), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, gateScope+".binpb"), descriptorEdit(set), 0o600); err != nil {
		t.Fatal(err)
	}
	return path
}

func unchanged(text string) string { return text }

func unchangedBytes(data []byte) []byte { return data }

// findingLines decodes the JSON lines of standard output, each strictly into a generated Finding.
func findingLines(t *testing.T, stdout string) []contracts.Finding {
	t.Helper()
	var findings []contracts.Finding
	for _, line := range strings.Split(strings.TrimSuffix(stdout, "\n"), "\n") {
		var finding contracts.Finding
		if err := decodeStrict([]byte(line), &finding); err != nil {
			t.Fatalf("%q isn't a Common.Finding: %v", line, err)
		}
		findings = append(findings, finding)
	}
	return findings
}

// A refusal is exit 1 and one finding per cause, before any environment is built: each altered manifest is one
// the checker would otherwise build without an error.
func TestProfileRefusalsExitOneWithTheirCode(t *testing.T) {
	cases := map[string]struct {
		manifest   func(string) string
		descriptor func([]byte) []byte
		code       string
		pointer    string
	}{
		"altered descriptor set bytes": {
			// A trailing unknown field (15, varint 1) keeps the bytes a valid FileDescriptorSet.
			manifest:   unchanged,
			descriptor: func(set []byte) []byte { return append(append([]byte{}, set...), 0x78, 0x01) },
			code:       "cel.descriptor_set.mismatch",
		},
		"unknown extension version": {
			manifest: func(text string) string {
				return regexp.MustCompile(`("name": "sets",\s+"version": )0`).ReplaceAllString(text, "${1}1")
			},
			descriptor: unchangedBytes,
			code:       "cel.extension.unsupported",
			pointer:    "/extensions/3",
		},
		"unsupported option": {
			manifest: func(text string) string {
				return strings.Replace(text, "\"cross_type_numeric_comparisons\": false", "\"cross_type_numeric_comparisons\": true", 1)
			},
			descriptor: unchangedBytes,
			code:       "cel.option.unsupported",
			pointer:    "/options/cross_type_numeric_comparisons",
		},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			path := scopeCopy(t, c.manifest, c.descriptor)
			shipped := mustRead(t, filepath.Join(celPackageData, gateScope+".profile.json"))
			if (string(mustRead(t, path)) == string(shipped)) == (c.pointer != "") {
				t.Fatal("the case's manifest edit changed nothing, or changed what it should leave")
			}
			code, stdout, stderr := runTool("check", "--scope", path, "true")
			if code != 1 || stderr != "" {
				t.Fatalf("exit %d, stderr %q; want exit 1 and no stderr", code, stderr)
			}
			assertOneRefusal(t, findingLines(t, stdout), path, c.code, c.pointer)
		})
	}
}

func assertOneRefusal(t *testing.T, findings []contracts.Finding, path, code, pointer string) {
	t.Helper()
	if len(findings) != 1 || string(findings[0].Code) != code {
		t.Fatalf("findings %+v; want one %s", findings, code)
	}
	if findings[0].HostPath == nil || *findings[0].HostPath != path {
		t.Errorf("host_path %v, want %s", findings[0].HostPath, path)
	}
	if pointer != "" && !strings.HasSuffix(findings[0].Message, " (at "+pointer+")") {
		t.Errorf("message %q doesn't end naming %s", findings[0].Message, pointer)
	}
	if findings[0].Subject == nil || *findings[0].Subject != gateScope {
		t.Errorf("subject %v, want %s", findings[0].Subject, gateScope)
	}
}

func mustRead(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

// The same refusals stop compile and verify, which would otherwise exit 2 for being unbuilt.
func TestCompileAndVerifyRefuseABadProfileBeforeAnythingElse(t *testing.T) {
	path := scopeCopy(t, unchanged, func(set []byte) []byte { return append(append([]byte{}, set...), 0x78, 0x01) })
	for _, args := range [][]string{
		{"compile", "--scope", path, "--kind", "dispatch", "list.celpolicy"},
		{"verify", "--scope", path, "list.celpolicy"},
	} {
		code, stdout, _ := runTool(args...)
		if code != 1 || findingLines(t, stdout)[0].Code != "cel.descriptor_set.mismatch" {
			t.Errorf("%s: exit %d, stdout %q", args[0], code, stdout)
		}
	}
}

// verify isn't built, so a good profile gives exit 2 and no output: never a pass.
func TestVerifyOfAGoodProfileIsAnInfrastructureErrorUntilBuilt(t *testing.T) {
	path := scopeCopy(t, unchanged, unchangedBytes)
	code, stdout, stderr := runTool("verify", "--scope", path, "list.celpolicy")
	if code != 2 || stdout != "" || !strings.Contains(stderr, "verify isn't built yet") {
		t.Errorf("exit %d, stdout %q, stderr %q", code, stdout, stderr)
	}
}

const (
	refusalFixtures  = "../../tests/fixtures/cel/policy-refusals"
	explanationCases = "../../tests/fixtures/cel/explanations"
	yamlRefusals     = "../../tests/fixtures/cel/yaml-refusals"
)

type fixtureCase struct {
	File   string `yaml:"file"`
	Kind   string `yaml:"kind"`
	Code   string `yaml:"code"`
	Line   int    `yaml:"line"`
	Column int    `yaml:"column"`
	At     []struct {
		Line   int `yaml:"line"`
		Column int `yaml:"column"`
	} `yaml:"at"`
}

func fixtureCases(t *testing.T, dir string) []fixtureCase {
	t.Helper()
	var file struct {
		Cases []fixtureCase `yaml:"cases"`
	}
	if err := yaml.Unmarshal(mustRead(t, filepath.Join(dir, "cases.yaml")), &file); err != nil || len(file.Cases) == 0 {
		t.Fatalf("%s: %d cases, %v", dir, len(file.Cases), err)
	}
	return file.Cases
}

// Each refusal fixture exits 1 with its code and the file, line and column it refuses, and no bundle.
func TestCompileExitsOneForEachRefusalFixtureWithItsCodeFileLineAndColumn(t *testing.T) {
	for _, c := range fixtureCases(t, refusalFixtures) {
		t.Run(c.File, func(t *testing.T) {
			scope := filepath.Join(celPackageData, "rule_list."+c.Kind+".profile.json")
			list := filepath.Join(refusalFixtures, c.File+".celpolicy")
			code, stdout, stderr := runTool("compile", "--scope", scope, "--kind", c.Kind, list)
			if code != 1 || stderr != "" {
				t.Fatalf("exit %d, stderr %q; want exit 1", code, stderr)
			}
			findings := findingLines(t, stdout)
			if len(findings) != 1 || !namesFile(findings[0], c.Code, list) || !atPosition(findings[0], c.Line, c.Column) {
				t.Fatalf("findings %s; want one %s at %s:%d:%d", stdout, c.Code, list, c.Line, c.Column)
			}
		})
	}
}

// A list that isn't YAML exits 1 with one finding at the parser's line, or at no line when it names none, and
// never a column.
func TestCompileExitsOneForAListThatIsNotYAMLAtTheParsersLineOnly(t *testing.T) {
	for _, c := range fixtureCases(t, yamlRefusals) {
		t.Run(c.File, func(t *testing.T) {
			scope := filepath.Join(celPackageData, "rule_list."+c.Kind+".profile.json")
			list := filepath.Join(yamlRefusals, c.File+".celpolicy")
			code, stdout, stderr := runTool("compile", "--scope", scope, "--kind", c.Kind, list)
			if code != 1 || stderr != "" {
				t.Fatalf("exit %d, stderr %q; want exit 1", code, stderr)
			}
			findings := findingLines(t, stdout)
			if len(findings) != 1 || !namesFile(findings[0], c.Code, list) || findings[0].Column != nil {
				t.Fatalf("findings %s; want one %s at %s with no column", stdout, c.Code, list)
			}
			if line := findings[0].Line; (c.Line == 0) != (line == nil) || (line != nil && int(*line) != c.Line) {
				t.Fatalf("line %v, want %d (0 for none)", line, c.Line)
			}
		})
	}
}

func namesFile(finding contracts.Finding, code, path string) bool {
	return string(finding.Code) == code && finding.HostPath != nil && *finding.HostPath == path
}

func atPosition(finding contracts.Finding, line, column int) bool {
	return finding.Line != nil && int(*finding.Line) == line && finding.Column != nil && int(*finding.Column) == column
}

// A list with some explanations is refused with its code and one finding per unexplained choice.
func TestCompileExitsOneForAListWithSomeExplanations(t *testing.T) {
	scope := filepath.Join(celPackageData, "rule_list.dispatch.profile.json")
	list := filepath.Join(explanationCases, "dispatch-final-explained.celpolicy")
	code, stdout, _ := runTool("compile", "--scope", scope, "--kind", "dispatch", list)
	findings := findingLines(t, stdout)
	if code != 1 || len(findings) != 2 || findings[0].Code != "cel.policy.explanation" || findings[1].Code != "cel.policy.explanation" {
		t.Fatalf("exit %d, stdout %q", code, stdout)
	}
}

// An accepted list isn't written until the bundle writer exists: exit 2, no output, never a pass.
func TestCompileOfAnAcceptedListIsAnInfrastructureErrorUntilTheBundleWriterIsBuilt(t *testing.T) {
	scope := filepath.Join(celPackageData, "rule_list.dispatch.profile.json")
	list := filepath.Join(explanationCases, "dispatch-all-explained.celpolicy")
	code, stdout, stderr := runTool("compile", "--scope", scope, "--kind", "dispatch", list)
	if code != 2 || stdout != "" || !strings.Contains(stderr, "bundle writer isn't built yet") {
		t.Errorf("exit %d, stdout %q, stderr %q", code, stdout, stderr)
	}
}

// A kind other than the scope's slot, and a list that can't be read, are the caller's errors: exit 2.
func TestCompileWithTheWrongKindOrAMissingListIsAnInfrastructureError(t *testing.T) {
	scope := filepath.Join(celPackageData, "rule_list.dispatch.profile.json")
	list := filepath.Join(explanationCases, "dispatch-all-explained.celpolicy")
	for _, args := range [][]string{
		{"compile", "--scope", scope, "--kind", "fidelity", list},
		{"compile", "--scope", scope, list},
		{"compile", "--scope", scope, "--kind", "dispatch", filepath.Join(t.TempDir(), "absent.celpolicy")},
	} {
		if code, stdout, _ := runTool(args...); code != 2 || stdout != "" {
			t.Errorf("%v: exit %d, stdout %q; want exit 2 and no stdout", args, code, stdout)
		}
	}
}

func TestCheckAcceptsAnExpressionOfTheScope(t *testing.T) {
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	code, stdout, stderr := runTool("check", "--scope", path, "gate.stage == 'x' || optional.of(3).optFlatMap(x, optional.of(x + 1)).value() == 4")
	if code != 0 || stdout != "" || stderr != "" {
		t.Fatalf("exit %d, stdout %q, stderr %q; want a silent 0", code, stdout, stderr)
	}
}

func TestCheckRefusesAnUndeclaredNameAtItsPosition(t *testing.T) {
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	code, stdout, _ := runTool("check", "--scope", path, "true && nothing_here")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	findings := findingLines(t, stdout)
	want := "line 1, column 9: the checker refuses the expression here"
	if len(findings) != 1 || findings[0].Code != "cel.check.failed" || findings[0].Message != want {
		t.Fatalf("findings %s", stdout)
	}
	if findings[0].Subject == nil || *findings[0].Subject != gateScope || findings[0].Line != nil || findings[0].Path != nil {
		t.Fatalf("finding %+v names no subject or a location beside no path", findings[0])
	}
}

func TestMissingManifestAndUsageErrorsAreInfrastructureErrors(t *testing.T) {
	for _, args := range [][]string{
		{},
		{"nonsense"},
		{"check", "--scope", filepath.Join(t.TempDir(), "absent.profile.json"), "true"},
		{"check", "true"},
	} {
		if code, stdout, _ := runTool(args...); code != 2 || stdout != "" {
			t.Errorf("%v: exit %d, stdout %q; want exit 2 and no stdout", args, code, stdout)
		}
	}
}

// version prints the checker as Cel.Profile.Checker writes it: equal to the one in each generated manifest.
func TestVersionPrintsTheCheckerOfRecordOfEveryGeneratedManifest(t *testing.T) {
	code, stdout, stderr := runTool("version")
	if code != 0 || stderr != "" {
		t.Fatalf("exit %d, stderr %q", code, stderr)
	}
	if stdout != "{\"engine\":\"benchhand-celcheck\",\"version\":\"0.1.0\",\"cel_go\":\"v0.33.4\"}\n" {
		t.Fatalf("version printed %q", stdout)
	}
	var printed contracts.Checker
	if err := decodeStrict([]byte(stdout), &printed); err != nil {
		t.Fatal(err)
	}
	manifests, err := filepath.Glob(filepath.Join(celPackageData, "*.profile.json"))
	if err != nil || len(manifests) == 0 {
		t.Fatalf("no manifest: %v", err)
	}
	for _, path := range manifests {
		var profile contracts.EnvironmentProfile
		if err := decodeStrict(mustRead(t, path), &profile); err != nil {
			t.Fatal(err)
		}
		if !hasChecker(profile.CheckersOfRecord, printed) {
			t.Errorf("%s: checkers of record %v lack %v", filepath.Base(path), profile.CheckersOfRecord, printed)
		}
	}
}

func hasChecker(list []contracts.Checker, want contracts.Checker) bool {
	for _, item := range list {
		if item.Engine == want.Engine && item.Version == want.Version && sameVersion(item.CelGo, want.CelGo) {
			return true
		}
	}
	return false
}

func sameVersion(a, b *contracts.Version) bool {
	if a == nil || b == nil {
		return a == b
	}
	return *a == *b
}

// A profile the schema refuses is refused even when the inventory passes it: an omitted options object decodes
// to the two false values the inventory accepts, and an empty list of checkers of record has no member to fail.
func TestProfilesThatBreakTheSchemaAreRefusedWithProfileInvalid(t *testing.T) {
	cases := map[string]struct {
		edit    func(string) string
		pointer string
	}{
		"options omitted": {
			edit: func(text string) string {
				return regexp.MustCompile(`(?s)\s*"options": \{.*?\},`).ReplaceAllString(text, "")
			},
			pointer: "",
		},
		"checkers of record empty": {
			edit: func(text string) string {
				return regexp.MustCompile(`(?s)"checkers_of_record": \[.*?\n  \]`).ReplaceAllString(text, `"checkers_of_record": []`)
			},
			pointer: "/checkers_of_record",
		},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			path := scopeCopy(t, c.edit, unchangedBytes)
			if string(mustRead(t, path)) == string(mustRead(t, filepath.Join(celPackageData, gateScope+".profile.json"))) {
				t.Fatal("the edit changed nothing")
			}
			code, stdout, stderr := runTool("check", "--scope", path, "true")
			if code != 1 || stderr != "" {
				t.Fatalf("exit %d, stderr %q; want exit 1", code, stderr)
			}
			assertOneRefusal(t, findingLines(t, stdout), path, "cel.profile.invalid", c.pointer)
		})
	}
}

// An expression of another type than its slot's is refused, whatever the checker thinks of it: 1 is a valid CEL
// expression, and a gate requirement must be bool.
func TestCheckRefusesAnExpressionOfAnotherTypeThanItsSlot(t *testing.T) {
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	code, stdout, _ := runTool("check", "--scope", path, "1")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	findings := findingLines(t, stdout)
	want := "line 1, column 1: the expression gives int, not bool, the type of the scope's slot"
	if len(findings) != 1 || findings[0].Code != "cel.check.output_type" || findings[0].Message != want {
		t.Fatalf("findings %s", stdout)
	}
}

// Each kind of slot has its own output type: a list of strings, a string, and bool.
func TestCheckEnforcesTheOutputTypeOfEachKindOfSlot(t *testing.T) {
	cases := []struct {
		scope, expression string
		code              int
	}{
		{"rule_list.checks_by_iteration", "['a', 'b']", 0},
		{"rule_list.checks_by_iteration", "'a'", 1},
		{"rule_list.dispatch", "'a'", 0},
		{"rule_list.dispatch", "['a']", 1},
		{"flow.gate", "true", 0},
		{"flow.gate", "'true'", 1},
	}
	for _, c := range cases {
		path := filepath.Join(celPackageData, c.scope+".profile.json")
		if code, stdout, _ := runTool("check", "--scope", path, c.expression); code != c.code {
			t.Errorf("%s %s: exit %d, stdout %q; want %d", c.scope, c.expression, code, stdout, c.code)
		}
	}
}

// failingWriter fails every write, as a closed pipe does.
type failingWriter struct{}

func (failingWriter) Write([]byte) (int, error) { return 0, errors.New("broken pipe") }

// Output that can't be delivered is an infrastructure error: version can't exit 0 without printing its checker,
// nor a refusal exit 1 without its finding.
func TestAFailedWriteOfOutputIsAnInfrastructureError(t *testing.T) {
	var stderr bytes.Buffer
	if code := run([]string{"version"}, failingWriter{}, &stderr); code != 2 || !strings.Contains(stderr.String(), "broken pipe") {
		t.Errorf("version: exit %d, stderr %q; want exit 2 naming the write error", code, stderr.String())
	}
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	if code := run([]string{"check", "--scope", path, "nothing_here"}, failingWriter{}, &stderr); code != 2 {
		t.Errorf("a refusal: exit %d, want 2", code)
	}
}

// check needs a scope's manifest and descriptor set and nothing else beside them: the shipped gate scope, copied
// alone into a folder, still gets its slot's type.
func TestCheckNeedsOnlyTheManifestAndTheDescriptorSet(t *testing.T) {
	path := scopeCopy(t, unchanged, unchangedBytes)
	entries, err := os.ReadDir(filepath.Dir(path))
	if err != nil || len(entries) != 2 {
		t.Fatalf("the folder holds %d files, want the manifest and the descriptor set: %v", len(entries), err)
	}
	if code, stdout, stderr := runTool("check", "--scope", path, "true"); code != 0 || stdout != "" || stderr != "" {
		t.Errorf("true: exit %d, stdout %q, stderr %q", code, stdout, stderr)
	}
	code, stdout, _ := runTool("check", "--scope", path, "1")
	findings := findingLines(t, stdout)
	if code != 1 || len(findings) != 1 || findings[0].Code != "cel.check.output_type" {
		t.Errorf("1: exit %d, stdout %q; want exit 1 and cel.check.output_type", code, stdout)
	}
}
