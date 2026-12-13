// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

// The extension proofs on cel-go (spec 002, FR-042, SC-011): every enabled extension's functions check and
// evaluate through the tool's own checker, or the run fails with cel.conformance.extension_failed naming the
// extension, its version and the engine. The cases are shared with the host's half,
// packages/benchhand-core/tests/cel/test_extensions.py, and `just cel-extensions` runs both.

const (
	extensionFailed = "cel.conformance.extension_failed"
	ownerAction     = "Tell the owner. The extension leaves the profile only by the owner's decision (FR-042): don't drop the extension or the case."
)

var extensionCases = filepath.Join("..", "..", "tests", "fixtures", "cel", "extensions")

type extensionCase struct {
	Function   string `json:"function"`
	Expression string `json:"expression"`
}

type extensionFile struct {
	Extension string          `json:"extension"`
	Functions []string        `json:"functions"`
	Cases     []extensionCase `json:"cases"`
}

func loadExtensionFiles(t *testing.T) map[string]extensionFile {
	t.Helper()
	paths, err := filepath.Glob(filepath.Join(extensionCases, "*.json"))
	if err != nil || len(paths) == 0 {
		t.Fatalf("no extension case file under %s: %v", extensionCases, err)
	}
	files := map[string]extensionFile{}
	for _, path := range paths {
		var file extensionFile
		if err := json.Unmarshal(mustRead(t, path), &file); err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		files[file.Extension] = file
	}
	return files
}

// caseFailure says why a case fails in the environment: it doesn't check through the tool's own check, or it
// doesn't evaluate to true. It is empty for a case that does both.
func caseFailure(verified *profile.Verified, built *cel.Env, c extensionCase) string {
	want, err := profile.SlotOutputType(verified)
	if err != nil {
		return "has no slot type"
	}
	var stdout, stderr bytes.Buffer
	if checkExpression(built, string(verified.Manifest.Name), want, c.Expression, &stdout, &stderr) != 0 {
		return "doesn't check"
	}
	if got, err := evaluate(built, c.Expression); err != nil || got != true {
		return "doesn't evaluate to true"
	}
	return ""
}

func extensionFinding(engine contracts.Checker, extension contracts.Extension, failures []string) contracts.Finding {
	subject := string(extension.Name)
	action := ownerAction
	return contracts.Finding{
		Code:     extensionFailed,
		Severity: contracts.FindingSeverityError,
		Message:  fmt.Sprintf("%s version %d fails on %s: %s", extension.Name, extension.Version, engine.Engine, strings.Join(failures, ", ")),
		Subject:  &subject,
		Action:   &action,
	}
}

// extensionFindings gives one finding for each extension the manifest of verified enables that fails a case in
// built. An enabled extension without cases is a failure of the run, never a pass.
func extensionFindings(t *testing.T, verified *profile.Verified, built *cel.Env, cases map[string][]extensionCase) []contracts.Finding {
	t.Helper()
	engine, err := checker()
	if err != nil {
		t.Fatal(err)
	}
	var findings []contracts.Finding
	for _, extension := range verified.Manifest.Extensions {
		list, found := cases[string(extension.Name)]
		if !found {
			t.Fatalf("the manifest enables %s, which has no cases", extension.Name)
		}
		var failures []string
		for _, c := range list {
			if reason := caseFailure(verified, built, c); reason != "" && !slices.Contains(failures, c.Function+" "+reason) {
				failures = append(failures, c.Function+" "+reason)
			}
		}
		if len(failures) > 0 {
			findings = append(findings, extensionFinding(engine, extension, failures))
		}
	}
	return findings
}

func caseLists(files map[string]extensionFile) map[string][]extensionCase {
	cases := map[string][]extensionCase{}
	for name, file := range files {
		cases[name] = file.Cases
	}
	return cases
}

func gateEnvironment(t *testing.T) (*profile.Verified, *cel.Env) {
	t.Helper()
	var stdout, stderr bytes.Buffer
	verified, built, code := loadEnv(filepath.Join(celPackageData, gateScope+".profile.json"), &stdout, &stderr)
	if built == nil {
		t.Fatalf("the gate scope's environment didn't build: exit %d, %s%s", code, stdout.String(), stderr.String())
	}
	return verified, built
}

func reportFindings(findings []contracts.Finding) string {
	var lines []string
	for _, finding := range findings {
		lines = append(lines, string(finding.Code)+": "+finding.Message)
	}
	return strings.Join(lines, "\n")
}

func TestExtensionsEachFunctionOfTheFourHasACase(t *testing.T) {
	counts := map[string]int{"math": 18, "optional": 15, "lists": 7, "sets": 3}
	files := loadExtensionFiles(t)
	if len(files) != len(counts) {
		t.Fatalf("%d case files, want %d", len(files), len(counts))
	}
	for name, want := range counts {
		file := files[name]
		if len(file.Functions) != want {
			t.Errorf("%s: %d functions, want %d", name, len(file.Functions), want)
		}
		for _, function := range file.Functions {
			if !slices.ContainsFunc(file.Cases, func(c extensionCase) bool { return c.Function == function }) {
				t.Errorf("%s: %s has no case", name, function)
			}
		}
		for _, c := range file.Cases {
			if !slices.Contains(file.Functions, c.Function) {
				t.Errorf("%s: a case names %s, which the file doesn't list", name, c.Function)
			}
		}
	}
}

func TestExtensionsEachEnabledOneChecksAndEvaluatesItsFunctionsOnCelGo(t *testing.T) {
	verified, built := gateEnvironment(t)
	findings := extensionFindings(t, verified, built, caseLists(loadExtensionFiles(t)))
	if len(findings) != 0 {
		t.Fatalf("%s", reportFindings(findings))
	}
}

func TestExtensionsAnEngineWithoutOneFailsWithTheNamedFinding(t *testing.T) {
	verified, _ := gateEnvironment(t)
	reduced := *verified
	reduced.Manifest.Extensions = slices.DeleteFunc(slices.Clone(verified.Manifest.Extensions), func(e contracts.Extension) bool {
		return e.Name == contracts.ExtensionNameSets
	})
	built, err := profile.NewEnv(&reduced)
	if err != nil {
		t.Fatal(err)
	}
	findings := extensionFindings(t, verified, built, caseLists(loadExtensionFiles(t)))
	want := "sets version 0 fails on benchhand-celcheck: sets.contains doesn't check, sets.equivalent doesn't check, sets.intersects doesn't check"
	if len(findings) != 1 || findings[0].Code != extensionFailed || findings[0].Message != want {
		t.Fatalf("findings %s; want one %s: %s", reportFindings(findings), extensionFailed, want)
	}
	if findings[0].Subject == nil || *findings[0].Subject != "sets" || findings[0].Action == nil || *findings[0].Action != ownerAction {
		t.Errorf("finding %+v names no subject sets or no owner action", findings[0])
	}
}

func TestExtensionsACaseThatEvaluatesToFalseIsAFailureNotAPass(t *testing.T) {
	verified, built := gateEnvironment(t)
	cases := caseLists(loadExtensionFiles(t))
	cases["math"] = []extensionCase{{Function: "math.abs", Expression: "math.abs(-3) == 4"}}
	findings := extensionFindings(t, verified, built, cases)
	want := "math version 2 fails on benchhand-celcheck: math.abs doesn't evaluate to true"
	if len(findings) != 1 || findings[0].Message != want {
		t.Fatalf("findings %s; want %s", reportFindings(findings), want)
	}
}
