// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Package policy compiles a rule list, a cel-policy document in TOML, in the restricted profile of ADR-0020 and
// nothing else: it refuses an excluded feature before the policy compiler runs (FR-017), a result type other than
// the list's kind's (FR-018), and a list with explanations on only some of its choices (FR-019). cel-go's policy
// parser reads YAML only, so the list's TOML becomes the YAML node tree it reads (toml.go), and every finding names
// the line and column of the list's TOML.
package policy

import (
	"errors"
	"fmt"

	"cel.dev/cel-go/cel"
	celpolicy "cel.dev/cel-go/policy"
	"go.yaml.in/yaml/v3"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand/tools/celcheck/internal/profile"
)

const (
	codeSlotType = "cel.policy.slot_type"
	codeFailed   = "cel.compile.failed"
	codeCheck    = "cel.check.failed"
)

// location is a 1-based line and column of the list.
type location struct{ line, column int }

// Compiled is a rule list compiled: the checked expression of its outputs and, when every choice has an
// explanation, the checked expression of the explanations, of type string.
type Compiled struct {
	Output      *cel.Ast
	Explanation *cel.Ast
	places      places
}

// At is the line and column of the list's TOML for a position in the checked expressions, which carry the
// positions of the YAML text the policy compiler read.
func (c *Compiled) At(line, column int) (int, int) { return c.places.at(line, column) }

// reporter builds the findings about one list. A finding names the list's path as the caller gave it, in
// host_path, with the line and column, and the scope as its subject.
type reporter struct {
	path  string
	scope string
	// places maps a position of the YAML text that the policy compiler read to the list's TOML; nil before the list
	// is read.
	places places
	// choices is the place of each choice of the match block in the list's TOML, in order: its first key.
	choices []location
}

// finding is a finding at a TOML line and column of the list.

func (r reporter) finding(code string, line, column int, message string) contracts.Finding {
	finding := r.unplaced(code, message)
	line64, column64 := int64(line), int64(column)
	finding.Line, finding.Column = &line64, &column64
	return finding
}

// unplaced is a finding about the list with no line or column, for a refusal whose position isn't known.
func (r reporter) unplaced(code, message string) contracts.Finding {
	return contracts.Finding{
		Code:     contracts.FindingCode(code),
		Severity: contracts.FindingSeverityError,
		HostPath: &r.path,
		Message:  message,
		Subject:  &r.scope,
	}
}

// notTOML refuses a list the TOML parser can't read, at the parser's line when it names one. The parser's own
// message can quote the list, so the text is fixed (FR-049).
func (r reporter) notTOML(refusal *tomlRefusal) contracts.Finding {
	if refusal.line > 0 {
		return r.finding(codeFailed, refusal.line, max(refusal.column, 1), "the list isn't valid TOML")
	}
	return r.unplaced(codeFailed, "the list isn't valid TOML")
}

// yamlFinding is a finding at a line and column of the YAML text that the policy compiler read.
func (r reporter) yamlFinding(code string, line, column int, message string) contracts.Finding {
	line, column = r.places.at(line, column)
	return r.finding(code, line, column, message)
}

func (r reporter) refuse(findings ...contracts.Finding) *profile.Refusal {
	return &profile.Refusal{Findings: findings}
}

// Compile compiles the list's bytes in env, the environment of the list's scope, for a list of the kind. path is
// the list's path as the caller gave it, for the findings. name is the list's name in the checked expressions,
// whose source information records it: the list's path relative to its origin's root, so that one list gives the
// same expressions wherever it was compiled. A list the tool refuses gives a *profile.Refusal; any other error is
// the tool's own, and no caller may take it for a pass.
func Compile(env *cel.Env, scope, path, name string, source []byte, kind contracts.RuleListKind) (*Compiled, error) {
	want, known := profile.KindOutputType(kind)
	if !known {
		return nil, fmt.Errorf("the tool knows no rule-list kind %q", kind)
	}
	r := reporter{path: path, scope: scope}
	list, err := readList(r, source)
	if err != nil {
		return nil, err
	}
	r.places, r.choices = list.places, list.choices()
	if findings := check(r, list.doc); len(findings) > 0 {
		return nil, r.refuse(findings...)
	}
	parsed, err := parse(r, name, list)
	if err != nil {
		return nil, err
	}
	return compile(env, r, parsed, want, ruleLocation(list.doc))
}

// readList reads the list's TOML. A text that isn't TOML gives a *profile.Refusal.
func readList(r reporter, source []byte) (*tomlList, error) {
	list, err := parseTOML(source)
	var refusal *tomlRefusal
	if errors.As(err, &refusal) {
		return nil, r.refuse(r.notTOML(refusal))
	}
	return list, err
}

// HasExplanations reports whether the list's choices have explanations, reading the source as the compiler does.
// name is the list's name; a source the tool refuses gives a *profile.Refusal.
func HasExplanations(name string, source []byte) (bool, error) {
	r := reporter{path: name}
	list, err := readList(r, source)
	if err != nil {
		return false, err
	}
	r.places = list.places
	parsed, err := parse(r, name, list)
	if err != nil {
		return false, err
	}
	return hasExplanations(parsed), nil
}

// parse reads the YAML text of the list with the policy parser.
func parse(r reporter, name string, list *tomlList) (*celpolicy.Policy, error) {
	parser, err := celpolicy.NewParser()
	if err != nil {
		return nil, err
	}
	parsed, issues := parser.Parse(celpolicy.ByteSource(list.text, name))
	if issues != nil && issues.Err() != nil {
		return nil, r.refuse(issueFindings(r, codeFailed, issues)...)
	}
	return parsed, nil
}

func compile(env *cel.Env, r reporter, parsed *celpolicy.Policy, want *cel.Type, at location) (*Compiled, error) {
	output, err := compileOne(env, r, parsed)
	if err != nil {
		return nil, err
	}
	if !output.OutputType().IsExactType(want) {
		message := fmt.Sprintf("the list gives %s, not %s, the type of its kind's slot", output.OutputType(), want)
		return nil, r.refuse(r.finding(codeSlotType, at.line, at.column, message))
	}
	compiled := &Compiled{Output: output, places: r.places}
	if !hasExplanations(parsed) {
		return compiled, nil
	}
	explanation, err := compileOne(env, r, parsed.GetExplanationOutputPolicy())
	if err != nil {
		return nil, err
	}
	if !explanation.OutputType().IsExactType(cel.StringType) {
		message := fmt.Sprintf("the explanations give %s, not string", explanation.OutputType())
		return nil, r.refuse(r.finding(codeExplanation, at.line, at.column, message))
	}
	compiled.Explanation = explanation
	return compiled, nil
}

// compileOne compiles the policy into one checked expression. The policy compiler type-checks each condition
// and output, but only the composed expression's check says a condition isn't bool, and it has no position: so
// the conditions are judged between the two steps.
func compileOne(env *cel.Env, r reporter, parsed *celpolicy.Policy) (*cel.Ast, error) {
	rule, issues := celpolicy.CompileRule(env, parsed)
	if issues != nil && issues.Err() != nil {
		return nil, r.refuse(issueFindings(r, codeCheck, issues)...)
	}
	if findings := conditionTypes(r, parsed, rule); len(findings) > 0 {
		return nil, r.refuse(findings...)
	}
	composer, err := celpolicy.NewRuleComposer(env)
	if err != nil {
		return nil, err
	}
	checked, issues := composer.Compose(rule)
	if issues != nil && issues.Err() != nil {
		return nil, r.refuse(issueFindings(r, codeCheck, issues)...)
	}
	if checked == nil || !checked.IsChecked() {
		return nil, errors.New("the policy compiler gave an expression that isn't checked")
	}
	return checked, nil
}

// conditionTypes refuses each condition whose type isn't bool, at its choice.
func conditionTypes(r reporter, parsed *celpolicy.Policy, rule *celpolicy.CompiledRule) []contracts.Finding {
	var findings []contracts.Finding
	for i, match := range rule.Matches() {
		condition := match.Condition()
		if condition == nil || condition.OutputType().IsExactType(cel.BoolType) || i >= len(r.choices) {
			continue
		}
		findings = append(findings, r.finding(codeCheck, r.choices[i].line, r.choices[i].column, "the condition of this choice isn't bool"))
	}
	return findings
}

// hasExplanations reports whether the list's choices have explanations. The walker has refused a list where only
// some have, so the first choice speaks for all.
func hasExplanations(parsed *celpolicy.Policy) bool {
	matches := parsed.Rule().Matches()
	return len(matches) > 0 && matches[0].HasExplanation()
}

// ruleLocation is the 1-based line and column of the list's rule table in the TOML (its header), where the type refusals point.
// The walker has checked that the document has one.
func ruleLocation(doc *yaml.Node) location {
	top := doc.Content[0].Content
	for i := 0; i+1 < len(top); i += 2 {
		if top[i].Value == "rule" {
			return location{top[i+1].Line, top[i+1].Column}
		}
	}
	return location{1, 1}
}

// issueFindings gives one finding per issue, at the issue's position. The compiler's own message can quote the
// list's literals, so the text is fixed (FR-049).
func issueFindings(r reporter, code string, issues *cel.Issues) []contracts.Finding {
	var findings []contracts.Finding
	for _, issue := range issues.Errors() {
		findings = append(findings, r.yamlFinding(code, issue.Location.Line(), issue.Location.Column()+1, "the compiler refuses the list here"))
	}
	return findings
}
