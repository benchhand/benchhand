// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"maps"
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

// caseLabels renames the functions of the environment that the case files list under another name: the
// operators of the optional syntax and the helpers behind the math and lists macros. Every other function is
// listed under its own name. The inventory itself comes from the environment, never from this table.
var caseLabels = map[string]string{
	"_?._":                  "select ?.",
	"_[?_]":                 "index [?]",
	"_[_]":                  "index [?]",
	"math.@max":             "math.greatest",
	"math.@min":             "math.least",
	"@sortByAssociatedKeys": "sortBy",
}

// overloadIDs gives the overload ids of each function of built.
func overloadIDs(built *cel.Env) map[string]map[string]bool {
	ids := map[string]map[string]bool{}
	for name, function := range built.Functions() {
		ids[name] = map[string]bool{}
		for _, overload := range function.OverloadDecls() {
			ids[name][overload.ID()] = true
		}
	}
	return ids
}

// extensionInventory gives, for each enabled extension, the functions that the gate environment has because
// of it: those with an overload that the environment loses when only that extension is left out.
func extensionInventory(t *testing.T, verified *profile.Verified, built *cel.Env) map[string][]string {
	t.Helper()
	full := overloadIDs(built)
	inventory := map[string][]string{}
	for _, extension := range verified.Manifest.Extensions {
		reduced := *verified
		reduced.Manifest.Extensions = slices.DeleteFunc(slices.Clone(verified.Manifest.Extensions), func(e contracts.Extension) bool {
			return e.Name == extension.Name
		})
		without, err := profile.NewEnv(&reduced)
		if err != nil {
			t.Fatalf("the environment without %s didn't build: %v", extension.Name, err)
		}
		left := overloadIDs(without)
		for name, ids := range full {
			if slices.ContainsFunc(slices.Collect(maps.Keys(ids)), func(id string) bool { return !left[name][id] }) {
				label := name
				if renamed, ok := caseLabels[name]; ok {
					label = renamed
				}
				inventory[string(extension.Name)] = append(inventory[string(extension.Name)], label)
			}
		}
		slices.Sort(inventory[string(extension.Name)])
		inventory[string(extension.Name)] = slices.Compact(inventory[string(extension.Name)])
	}
	return inventory
}

// STUB(owner FR-042): optional.unwrap and unwrapOpt, enabled at optional version 2 (cel-go v0.33.4,
// cel/library.go:652-696), have no case. cel-expr-python refuses both: "the scope declares no variable or
// function optional" for optional.unwrap([optional.of(1), optional.none()]) == [1], and "the scope declares no
// variable or function unwrapOpt" for [optional.of(1), optional.none()].unwrapOpt() == [1]. The case file is
// shared with the host's half, so a case would break it. This test stays red on the two until the owner decides.
func TestExtensionsEachFunctionTheEnvironmentExposesHasACase(t *testing.T) {
	verified, built := gateEnvironment(t)
	files := loadExtensionFiles(t)
	inventory := extensionInventory(t, verified, built)
	if len(inventory) != len(verified.Manifest.Extensions) {
		t.Fatalf("inventory for %d extensions, the manifest enables %d", len(inventory), len(verified.Manifest.Extensions))
	}
	for name, functions := range inventory {
		t.Logf("%s: %d functions %v, %d cases", name, len(functions), functions, len(files[name].Cases))
		if len(functions) == 0 {
			t.Errorf("%s: the environment exposes no function because of it", name)
		}
		for _, function := range functions {
			if !slices.ContainsFunc(files[name].Cases, func(c extensionCase) bool { return c.Function == function }) {
				t.Errorf("%s: the environment exposes %s, which has no case", name, function)
			}
		}
	}
}

func TestExtensionsEveryCaseNamesAListedFunction(t *testing.T) {
	for name, file := range loadExtensionFiles(t) {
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
