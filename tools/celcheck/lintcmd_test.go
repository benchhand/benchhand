// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
)

const (
	listHeader = "name = 'dispatch'\n\n"
	selection  = "record.selection.current"
)

// compileDispatch writes a dispatch list of the choices (the text under match:) and compiles it.
func compileDispatch(t *testing.T, choices string) (code int, stdout, bundle string) {
	t.Helper()
	dir := t.TempDir()
	list := writeFile(t, filepath.Join(dir, "d.cel.toml"), []byte(listHeader+choices))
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
	if deref(found.Subject) != dispatchScope || filepath.Base(deref(found.HostPath)) != "d.cel.toml" {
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
	code, stdout, bundle := compileDispatch(t, "[[rule.match]]\ncondition = 'operation.kind == \"weld\"'\noutput = '\"weld-check\"'\n[[rule.match]]\noutput = '\"other\"'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.unguarded", 4, 14)
	if _, err := os.Stat(bundle); !os.IsNotExist(err) {
		t.Fatalf("the bundle exists (%v); a list the lint refuses must write none", err)
	}
}

// The lint reads the explanations too, which the bundle holds beside the outputs.
func TestCompileOfAnUnguardedReadInAnExplanationWritesNoBundle(t *testing.T) {
	code, stdout, bundle := compileDispatch(t, "[[rule.match]]\noutput = '\"other\"'\nexplanation = '\"kind \" + operation.kind'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.unguarded", 5, 26)
	if _, err := os.Stat(bundle); !os.IsNotExist(err) {
		t.Fatalf("the bundle exists (%v)", err)
	}
}

// A list with explanations holds its conditions in both the output and the explanation expression, and the lint
// refuses the one condition once: one finding per code, line and column.
func TestCompileOfARefusedConditionInAListWithExplanationsReportsItOnce(t *testing.T) {
	code, stdout, _ := compileDispatch(t, "[[rule.match]]\ncondition = 'operation.kind == \"weld\"'\noutput = '\"weld-check\"'\nexplanation = '\"welds\"'\n[[rule.match]]\noutput = '\"other\"'\nexplanation = '\"anything else\"'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.unguarded", 4, 14)
}

func TestCompileOfAHasOnARequiredFieldExitsOneWithHasOnRequired(t *testing.T) {
	code, stdout, bundle := compileDispatch(t, "[[rule.match]]\ncondition = 'has(obligation.id)'\noutput = '\"x\"'\n[[rule.match]]\noutput = '\"other\"'\n")
	if code != 1 {
		t.Fatalf("exit %d, want 1", code)
	}
	requirePresenceRefusal(t, stdout, "cel.presence.has_on_required", 4, 18)
	if _, err := os.Stat(bundle); !os.IsNotExist(err) {
		t.Fatalf("the bundle exists (%v)", err)
	}
}

// The same read, guarded in the list's own condition, compiles and gives a bundle: the refusal is the lint's, and
// the bundle writer is reached by a list it passes. A guard in an earlier choice's condition covers the choices
// after it, which the policy compiler nests in the else branch.
func TestCompileOfAGuardedOptionalReadWritesItsBundle(t *testing.T) {
	for name, choices := range map[string]string{
		"and guard":     "[[rule.match]]\ncondition = 'has(operation.kind) && operation.kind == \"weld\"'\noutput = '\"weld-check\"'\n[[rule.match]]\noutput = '\"other\"'\n",
		"earlier guard": "[[rule.match]]\ncondition = '!has(operation.kind)'\noutput = '\"none\"'\n[[rule.match]]\ncondition = 'operation.kind == \"weld\"'\noutput = '\"weld-check\"'\n[[rule.match]]\noutput = '\"other\"'\n",
		"orValue":       "[[rule.match]]\ncondition = 'operation.?kind.orValue(\"\") == \"weld\"'\noutput = '\"weld-check\"'\n[[rule.match]]\noutput = '\"other\"'\n",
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
	list := writeFile(t, filepath.Join(dir, "d.cel.toml"), []byte(listHeader+"[[rule.match]]\ncondition = 'operation.kind == \"weld\"'\noutput = '\"x\"'\n[[rule.match]]\noutput = '\"y\"'\n"))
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
	want := "line 1, column 2: a read of an optional field that no has() guard protects"
	if len(findings) != 1 || findings[0].Code != "cel.presence.unguarded" || findings[0].Message != want {
		t.Fatalf("findings %s", stdout)
	}
	assertExpressionFinding(t, findings[0])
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
