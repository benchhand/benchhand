// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package policy

import (
	"errors"
	"path/filepath"
	"strings"
	"testing"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand/tools/celcheck/internal/profile"
)

func dispatchEnv(t *testing.T) *cel.Env {
	t.Helper()
	verified, err := profile.Load(filepath.Join(celPackageData, "rule_list.dispatch.profile.json"))
	if err != nil {
		t.Fatal(err)
	}
	built, err := profile.NewEnv(verified)
	if err != nil {
		t.Fatal(err)
	}
	return built
}

func compileTOML(t *testing.T, source string) (*Compiled, []contracts.Finding) {
	t.Helper()
	compiled, err := Compile(dispatchEnv(t), "rule_list.dispatch", "list.cel.toml", "list.cel.toml", []byte(source), contracts.RuleListKindDispatch)
	var refusal *profile.Refusal
	if errors.As(err, &refusal) {
		return nil, refusal.Findings
	}
	if err != nil {
		t.Fatal(err)
	}
	return compiled, nil
}

// A list written with inline tables and a dotted key is the same document as the one written with table headers.
func TestInlineTablesAndDottedKeysReadLikeTableHeaders(t *testing.T) {
	headers := "name = 'dispatch'\n\n[[rule.match]]\ncondition = 'obligation.family == \"process\"'\noutput = '\"p\"'\n\n[[rule.match]]\noutput = '\"u\"'\n"
	inline := "name = 'dispatch'\nrule.match = [\n  { condition = 'obligation.family == \"process\"', output = '\"p\"' },\n  { output = '\"u\"' },\n]\n"
	for name, source := range map[string]string{"headers": headers, "inline": inline} {
		if compiled, findings := compileTOML(t, source); compiled == nil || len(findings) > 0 {
			t.Errorf("%s: findings %+v; want a compiled list", name, findings)
		}
	}
}

// A finding in a condition written over several lines names the line of the TOML that holds the read, and a
// carriage return before each line break moves nothing.
func TestAFindingInAMultiLineConditionNamesItsOwnTOMLLine(t *testing.T) {
	source := "name = 'dispatch'\n\n[[rule.match]]\ncondition = '''\n  obligation.family == \"process\" &&\n  nothing_here == 1\n'''\noutput = '\"p\"'\n\n[[rule.match]]\noutput = '\"u\"'\n"
	for name, text := range map[string]string{"lf": source, "crlf": strings.ReplaceAll(source, "\n", "\r\n")} {
		_, findings := compileTOML(t, text)
		if len(findings) != 1 || findings[0].Line == nil || *findings[0].Line != 6 {
			t.Errorf("%s: findings %+v (line %v col %v); want one at line 6, where nothing_here is", name, findings, *findings[0].Line, *findings[0].Column)
		}
	}
}

// A field the restricted profile excludes is refused at its own line, with no finding of the policy compiler for the
// undeclared name in the same list: the compiler never ran.
func TestAnExcludedFieldIsRefusedBeforeThePolicyCompilerRuns(t *testing.T) {
	source := "name = 'dispatch'\n\n[[rule.match]]\ncondition = 'nothing_here == 1'\noutput = '\"p\"'\npriority = 1\n\n[[rule.match]]\noutput = '\"u\"'\n"
	_, findings := compileTOML(t, source)
	if len(findings) != 1 || string(findings[0].Code) != codeExcluded || *findings[0].Line != 6 || *findings[0].Column != 1 {
		t.Fatalf("findings %+v; want one %s at 6:1", findings, codeExcluded)
	}
}

// A TOML value that isn't text is not a string to compile.
func TestAValueThatIsNotTextIsNotCompiled(t *testing.T) {
	source := "name = 'dispatch'\n\n[[rule.match]]\ncondition = 'true'\noutput = 5\n\n[[rule.match]]\noutput = '\"u\"'\n"
	compiled, findings := compileTOML(t, source)
	if compiled != nil || len(findings) == 0 {
		t.Fatalf("compiled %v, findings %+v; want a refusal", compiled != nil, findings)
	}
}
