// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package policy

import (
	"fmt"
	"regexp"

	"go.yaml.in/yaml/v3"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

// Codes of the profile refusals (data-model.md, "Finding codes").
const (
	codeExcluded    = "cel.policy.excluded_feature"
	codeExplanation = "cel.policy.explanation"
)

var identifier = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]*$`)

// walker checks a list's YAML against the restricted profile before the policy compiler sees it (FR-017,
// FR-019): a name and a rule with one first-match block, every choice with an output, every choice but the
// last with a condition and the last with none, and an explanation on every choice or on none. It reports every
// violation it finds, each at the position of the field or choice, and never quotes a value of the list (FR-049).
type walker struct {
	findings []contracts.Finding
	reporter reporter
}

// field is one entry of a mapping.
type field struct{ key, value *yaml.Node }

func (w *walker) report(code string, node *yaml.Node, message string) {
	w.findings = append(w.findings, w.reporter.finding(code, node.Line, node.Column, message))
}

// check walks the parsed document and returns the profile's refusals.
func check(r reporter, doc *yaml.Node) []contracts.Finding {
	w := &walker{reporter: r}
	if doc.Kind != yaml.DocumentNode || len(doc.Content) == 0 {
		w.findings = append(w.findings, r.finding(codeExcluded, 1, 1, "the list holds no cel-policy document"))
		return w.findings
	}
	w.policy(doc.Content[0])
	return w.findings
}

func (w *walker) policy(node *yaml.Node) {
	fields, ok := w.mapping(node, "the list", "name", "rule")
	if !ok {
		return
	}
	w.requireScalar(fields, "name", node, "the list has no name")
	rule, found := fields["rule"]
	if !found {
		w.report(codeExcluded, node, "the list has no rule")
		return
	}
	w.rule(rule.value)
}

func (w *walker) rule(node *yaml.Node) {
	before := len(w.findings)
	fields, ok := w.mapping(node, "the rule", "match")
	if !ok || len(w.findings) > before {
		return
	}
	match, found := fields["match"]
	if !found {
		w.report(codeExcluded, node, "the rule has no match block")
		return
	}
	w.match(match.value)
}

func (w *walker) match(node *yaml.Node) {
	if node.Kind != yaml.SequenceNode || len(node.Content) == 0 {
		w.report(codeExcluded, node, "the match block isn't a list of choices")
		return
	}
	var unexplained []*yaml.Node
	explained := 0
	for i, choice := range node.Content {
		switch w.choice(choice, i == len(node.Content)-1) {
		case withExplanation:
			explained++
		case withoutExplanation:
			unexplained = append(unexplained, choice)
		}
	}
	if explained == 0 {
		return
	}
	for _, choice := range unexplained {
		w.report(codeExplanation, choice, "the list has explanations, and this choice has none")
	}
}

type explanation int

const (
	malformed explanation = iota
	withExplanation
	withoutExplanation
)

// choice checks one choice of the match block and says whether it has an explanation.
func (w *walker) choice(node *yaml.Node, final bool) explanation {
	before := len(w.findings)
	fields, ok := w.mapping(node, "the choice", "condition", "output", "explanation")
	if !ok || len(w.findings) > before {
		return malformed
	}
	w.requireScalar(fields, "output", node, "the choice has no output")
	w.scalarIfPresent(fields, "condition")
	w.scalarIfPresent(fields, "explanation")
	condition, conditional := fields["condition"]
	switch {
	case final && conditional:
		w.report(codeExcluded, condition.key, "the final choice has a condition, and it must have none")
	case !final && !conditional:
		w.report(codeExcluded, node, "a choice but the final one has no condition")
	}
	if _, found := fields["explanation"]; found {
		return withExplanation
	}
	return withoutExplanation
}

// mapping reads node as a mapping and refuses each key outside allowed and each repeated key. ok is false when
// node isn't a mapping.
func (w *walker) mapping(node *yaml.Node, what string, allowed ...string) (fields map[string]field, ok bool) {
	if node.Kind != yaml.MappingNode {
		w.report(codeExcluded, node, what+" isn't a mapping")
		return nil, false
	}
	fields = map[string]field{}
	for i := 0; i+1 < len(node.Content); i += 2 {
		key, value := node.Content[i], node.Content[i+1]
		w.entry(fields, key, value, allowed)
	}
	return fields, true
}

func (w *walker) entry(fields map[string]field, key, value *yaml.Node, allowed []string) {
	if key.Kind != yaml.ScalarNode || !contains(allowed, key.Value) {
		w.report(codeExcluded, key, excludedMessage(key))
		return
	}
	if _, repeated := fields[key.Value]; repeated {
		w.report(codeExcluded, key, "a field of the restricted profile is repeated")
		return
	}
	fields[key.Value] = field{key: key, value: value}
}

func excludedMessage(key *yaml.Node) string {
	switch key.Value {
	case "rule", "match", "aggregate":
		return "a nested rule or an aggregate is outside the restricted profile of cel-policy"
	}
	if key.Kind == yaml.ScalarNode && identifier.MatchString(key.Value) {
		return fmt.Sprintf("the cel-policy field %s is outside the restricted profile", key.Value)
	}
	return "a cel-policy field is outside the restricted profile"
}

func contains(list []string, item string) bool {
	for _, candidate := range list {
		if candidate == item {
			return true
		}
	}
	return false
}

func (w *walker) requireScalar(fields map[string]field, name string, parent *yaml.Node, missing string) {
	if _, found := fields[name]; !found {
		w.report(codeExcluded, parent, missing)
		return
	}
	w.scalarIfPresent(fields, name)
}

func (w *walker) scalarIfPresent(fields map[string]field, name string) {
	if f, found := fields[name]; found && f.value.Kind != yaml.ScalarNode {
		w.report(codeExcluded, f.key, fmt.Sprintf("the value of %s isn't text", name))
	}
}
