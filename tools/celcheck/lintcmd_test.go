// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

const (
	listHeader = "name: dispatch\nrule:\n  match:\n"
	selection  = "record.selection.current"
)

// compileDispatch writes a dispatch list of the choices (the text under match:) and compiles it.
func compileDispatch(t *testing.T, choices string) (code int, stdout, bundle string) {
	t.Helper()
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), []byte(listHeader+choices))
	code, stdout, _ = runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch", list)
	return code, stdout, filepath.Join(dir, "d.celbundle.json")
}

func requirePresenceRefusal(t *testing.T, stdout, code string, line, column int64) {
	t.Helper()
	findings := findingLines(t, stdout)
	if len(findings) != 1 {
		t.Fatalf("findings %s; want one", stdout)
	}
	found := findings[0]
	got := [3]any{string(found.Code), deref(found.Line), deref(found.Column)}
	if got != [3]any{code, line, column} {
		t.Fatalf("finding %s; want %s at line %d, column %d", stdout, code, line, column)
	}
	if deref(found.Subject) != dispatchScope || filepath.Base(deref(found.HostPath)) != "d.celpolicy" {
		t.Fatalf("finding %+v names the list's scope and path", found)
	}
	if found.Severity != contracts.FindingSeverityError {
		t.Fatalf("severity %q", found.Severity)
	}
}

func deref[T any](value *T) T {
	var zero T
	if value == nil {
		return zero
	}
	return *value
}

// A compile of a list with an unguarded optional read exits 1 with cel.presence.unguarded at the read, and writes
// no bundle (FR-031, FR-041).
func TestCompileOfAnUnguardedOptionalReadExitsOneAndWritesNoBundle(t *testing.T) {
	code, stdout, bundle := compileDispatch(t, "    - condition: operation.kind == \"weld\"\n      output: '\"weld-check\"'\n    - output: '\"other\"'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.unguarded", 4, 18)
	if _, err := os.Stat(bundle); !os.IsNotExist(err) {
		t.Fatalf("the bundle exists (%v); a list the lint refuses must write none", err)
	}
}

// The lint reads the explanations too, which the bundle holds beside the outputs.
func TestCompileOfAnUnguardedReadInAnExplanationWritesNoBundle(t *testing.T) {
	code, stdout, bundle := compileDispatch(t, "    - output: '\"other\"'\n      explanation: '\"kind \" + operation.kind'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.unguarded", 5, 31)
	if _, err := os.Stat(bundle); !os.IsNotExist(err) {
		t.Fatalf("the bundle exists (%v)", err)
	}
}

// A list with explanations holds its conditions in both the output and the explanation expression, and the lint
// refuses the one condition once: one finding per code, line and column.
func TestCompileOfARefusedConditionInAListWithExplanationsReportsItOnce(t *testing.T) {
	code, stdout, _ := compileDispatch(t, "    - condition: operation.kind == \"weld\"\n      output: '\"weld-check\"'\n      explanation: '\"welds\"'\n    - output: '\"other\"'\n      explanation: '\"anything else\"'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.unguarded", 4, 18)
}

func TestCompileOfAHasOnARequiredFieldExitsOneWithHasOnRequired(t *testing.T) {
	code, stdout, bundle := compileDispatch(t, "    - condition: has(obligation.id)\n      output: '\"x\"'\n    - output: '\"other\"'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.has_on_required", 4, 22)
	if _, err := os.Stat(bundle); !os.IsNotExist(err) {
		t.Fatalf("the bundle exists (%v)", err)
	}
}

// The same read, guarded in the list's own condition, compiles and gives a bundle: the refusal is the lint's, and
// the bundle writer is reached by a list it passes. A guard in an earlier choice's condition covers the choices
// after it, which the policy compiler nests in the else branch.
func TestCompileOfAGuardedOptionalReadWritesItsBundle(t *testing.T) {
	for name, choices := range map[string]string{
		"and guard":     "    - condition: has(operation.kind) && operation.kind == \"weld\"\n      output: '\"weld-check\"'\n    - output: '\"other\"'\n",
		"earlier guard": "    - condition: '!has(operation.kind)'\n      output: '\"none\"'\n    - condition: operation.kind == \"weld\"\n      output: '\"weld-check\"'\n    - output: '\"other\"'\n",
		"orValue":       "    - condition: operation.?kind.orValue(\"\") == \"weld\"\n      output: '\"weld-check\"'\n    - output: '\"other\"'\n",
	} {
		t.Run(name, func(t *testing.T) {
			code, stdout, bundle := compileDispatch(t, choices)
			if code != 0 || stdout != "" {
				t.Fatalf("exit %d, stdout %q; want a silent 0", code, stdout)
			}
			if _, err := os.Stat(bundle); err != nil {
				t.Fatalf("no bundle: %v", err)
			}
		})
	}
}

// A list the lint refuses leaves the old bundle as it was.
func TestAListTheLintRefusesLeavesTheOldBundle(t *testing.T) {
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.celpolicy"), []byte(listHeader+"    - condition: operation.kind == \"weld\"\n      output: '\"x\"'\n    - output: '\"y\"'\n"))
	old := writeFile(t, filepath.Join(dir, "d.celbundle.json"), []byte("old"))
	if code, _, _ := runTool("compile", "--scope", dispatchManifest(), "--kind", "dispatch", list); code != 1 || string(mustRead(t, old)) != "old" {
		t.Fatalf("exit %d, bundle %q; want exit 1 and the old bundle", code, mustRead(t, old))
	}
}

// check runs the lint on a standalone expression, so that both checkers of record refuse what the host refuses
// (FR-036): a finding per refusal, its place in the message, the scope as its subject.
func TestCheckRefusesAnUnguardedReadAtItsPosition(t *testing.T) {
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	code, stdout, _ := runTool("check", "--scope", path, "!"+selection)
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	findings := findingLines(t, stdout)
	want := "a read of an optional field that no has() guard protects"
	if len(findings) != 1 || findings[0].Code != "cel.presence.unguarded" || findings[0].Message != want {
		t.Fatalf("findings %s", stdout)
	}
	if deref(findings[0].Line) != 1 || deref(findings[0].Column) != 2 || deref(findings[0].HostPath) != "-" {
		t.Fatalf("finding %+v; want line 1, column 2 in host_path -", findings[0])
	}
	if findings[0].Subject == nil || *findings[0].Subject != gateScope {
		t.Fatalf("finding %+v names no scope", findings[0])
	}
}

func TestCheckRefusesAHasOnARequiredFieldAndAcceptsAGuardedRead(t *testing.T) {
	path := filepath.Join(celPackageData, gateScope+".profile.json")
	code, stdout, _ := runTool("check", "--scope", path, "has(record.use_case.present)")
	if code != 1 || findingLines(t, stdout)[0].Code != "cel.presence.has_on_required" {
		t.Fatalf("exit %d, stdout %s; want has_on_required", code, stdout)
	}
	code, stdout, stderr := runTool("check", "--scope", path, "has("+selection+") && !"+selection)
	if code != 0 || stdout != "" || stderr != "" {
		t.Fatalf("exit %d, stdout %q, stderr %q; want a silent 0", code, stdout, stderr)
	}
}
