// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Package lint is the presence lint of spec 002 (FR-031, research R10) over a checked expression. A typed read of
// an absent optional scalar gives its zero, so `!record.selection.current` would pass while the fact is absent
// (ADR-0020, "Presence semantics"). Check gives the place and code of each refusal:
//
//   - cel.presence.unguarded: a read of an optional or nullable field that no has() of the same path decides;
//   - cel.presence.has_on_required: a has() on a required scalar, which is true whenever the value isn't its zero
//     and so says nothing about presence;
//   - cel.presence.dynamic_receiver: a select on a value that isn't a message of the scope or a map, such as
//     dyn(part).model_frame, whose field kind can't be told (fail closed).
//
// The kinds of field come from the scope's descriptor set. A read is guarded only where FR-031 says: in the right
// operand of && after has(p), in the right operand of || after !has(p), in the first branch of has(p) ? x : y and
// in the second branch of !has(p) ? x : y. A guard protects only its own path, so every optional or nullable field
// of a read's path needs its own guard. A read through the optional syntax (a.?b) isn't a select, so it isn't
// refused. A comprehension's own variables shadow a guard on a path they root.
//
// The host's lint (packages/benchhand-core/src/benchhand_core/cel/presence.py) walks the same rule, and both run
// tests/fixtures/cel/presence/cases.yaml.
package lint

import (
	"slices"
	"strings"

	"cel.dev/cel-go/common/ast"
	"cel.dev/cel-go/common/types"
)

// The codes of the lint's refusals.
const (
	CodeUnguarded       = "cel.presence.unguarded"
	CodeHasOnRequired   = "cel.presence.has_on_required"
	CodeDynamicReceiver = "cel.presence.dynamic_receiver"
)

// The fixed text of each refusal, which names no part of the expression (FR-049).
const (
	MessageUnguarded       = "a read of an optional field that no has() guard protects"
	MessageHasOnRequired   = "a has() of a required field, which says nothing about presence"
	MessageDynamicReceiver = "a field read on a value that isn't a message of the scope or a map, so its presence is unknown"
)

// Refusal is one refusal: its code and the 1-based line and column of the read's first identifier.
type Refusal struct {
	Code   string
	Line   int
	Column int
}

// Message is the refusal's fixed text.
func (r Refusal) Message() string {
	switch r.Code {
	case CodeHasOnRequired:
		return MessageHasOnRequired
	case CodeDynamicReceiver:
		return MessageDynamicReceiver
	}
	return MessageUnguarded
}

// guards is a set of paths whose presence a guard has decided, keyed by path.
type guards map[string]bool

type node struct {
	expr   ast.Expr
	guards guards
}

// Check lints a checked AST against the fields of its scope and returns the refusals in source order. An error
// is the lint's own: a message or field of the AST that the descriptor set doesn't hold, or an AST that isn't
// checked. No caller may take it for a pass.
func Check(checked *ast.AST, fields *Fields) ([]Refusal, error) {
	if checked == nil || !checked.IsChecked() {
		return nil, errNotChecked
	}
	var refused []Refusal
	pending := []node{{checked.Expr(), guards{}}}
	for len(pending) > 0 {
		current := pending[len(pending)-1]
		pending = pending[:len(pending)-1]
		code, err := refusalCode(checked, fields, current)
		if err != nil {
			return nil, err
		}
		if code != "" {
			refused = append(refused, at(checked, current.expr, code))
		}
		pending = append(pending, children(current)...)
	}
	slices.SortStableFunc(refused, func(a, b Refusal) int {
		if a.Line != b.Line {
			return a.Line - b.Line
		}
		return a.Column - b.Column
	})
	return refused, nil
}

// at is the refusal of code for the read expr: its place is the read's first identifier, or the read itself when
// it has none.
func at(checked *ast.AST, expr ast.Expr, code string) Refusal {
	for expr.Kind() == ast.SelectKind {
		expr = expr.AsSelect().Operand()
	}
	line, column := 1, 1
	if location := checked.SourceInfo().GetStartLocation(expr.ID()); location.Line() > 0 {
		line, column = location.Line(), location.Column()+1
	}
	return Refusal{code, line, column}
}

// refusalCode is the code that refuses current's expression, or "": a select on a receiver that is neither a
// message nor a map, a select of an optional field no guard decides, or a has() of a required scalar.
func refusalCode(checked *ast.AST, fields *Fields, current node) (string, error) {
	if current.expr.Kind() != ast.SelectKind {
		return "", nil
	}
	selected := current.expr.AsSelect()
	receiver := checked.GetType(selected.Operand().ID())
	switch {
	case receiver != nil && receiver.Kind() == types.MapKind:
		return "", nil
	case receiver == nil || receiver.Kind() != types.StructKind:
		return CodeDynamicReceiver, nil
	}
	kind, err := fields.kind(receiver.TypeName(), selected.FieldName())
	if err != nil {
		return "", err
	}
	return fieldCode(selected.IsTestOnly(), kind, current.guards.has(current.expr)), nil
}

// fieldCode is the code of a read of a field of kind: has_on_required for a has() of a required scalar, unguarded
// for a select of an optional field that no guard decides.
func fieldCode(testOnly bool, kind fieldKind, guarded bool) string {
	switch {
	case testOnly && kind == kindRequired:
		return CodeHasOnRequired
	case !testOnly && kind == kindOptional && !guarded:
		return CodeUnguarded
	}
	return ""
}

func (g guards) has(read ast.Expr) bool {
	path, ok := selectPath(read)
	return ok && g[key(path)]
}

func key(path []string) string { return strings.Join(path, "\x00") }

// selectPath is the names of a chain of selects on one identifier, such as record, selection, current; false for
// any other expression, or for a chain through has().
func selectPath(expr ast.Expr) ([]string, bool) {
	var names []string
	for expr.Kind() == ast.SelectKind && !expr.AsSelect().IsTestOnly() {
		names = append(names, expr.AsSelect().FieldName())
		expr = expr.AsSelect().Operand()
	}
	if expr.Kind() != ast.IdentKind {
		return nil, false
	}
	names = append(names, expr.AsIdent())
	slices.Reverse(names)
	return names, true
}

// globalCall is a global call's function and arguments; false for a member call or another kind.
func globalCall(expr ast.Expr) (string, []ast.Expr, bool) {
	if expr.Kind() != ast.CallKind || expr.AsCall().IsMemberFunction() {
		return "", nil, false
	}
	return expr.AsCall().FunctionName(), expr.AsCall().Args(), true
}

// holds is each path whose presence expr giving truth proves: has(p) true, !has(p) false, both operands of a
// true && and both of a false ||.
func holds(expr ast.Expr, truth bool) guards {
	if expr.Kind() == ast.SelectKind && expr.AsSelect().IsTestOnly() {
		return presentPath(expr.AsSelect(), truth)
	}
	function, args, ok := globalCall(expr)
	if !ok {
		return guards{}
	}
	return callHolds(function, args, truth)
}

func callHolds(function string, args []ast.Expr, truth bool) guards {
	switch {
	case function == "!_" && len(args) == 1:
		return holds(args[0], !truth)
	case len(args) == 2 && (function == "_&&_" && truth || function == "_||_" && !truth):
		return union(holds(args[0], truth), holds(args[1], truth))
	}
	return guards{}
}

// presentPath is the path a true has() proves present; a false has() proves nothing.
func presentPath(test ast.SelectExpr, truth bool) guards {
	operand, ok := selectPath(test.Operand())
	if !truth || !ok {
		return guards{}
	}
	return guards{key(append(operand, test.FieldName())): true}
}

func union(sets ...guards) guards {
	merged := guards{}
	for _, set := range sets {
		for path := range set {
			merged[path] = true
		}
	}
	return merged
}

// logicalOperands is each operand of a logical operator with the paths guarded in it; false when expr isn't one.
func logicalOperands(current node) ([]node, bool) {
	function, args, ok := globalCall(current.expr)
	if !ok {
		return nil, false
	}
	switch {
	case function == "_&&_" && len(args) == 2:
		return []node{{args[0], current.guards}, {args[1], union(current.guards, holds(args[0], true))}}, true
	case function == "_||_" && len(args) == 2:
		return []node{{args[0], current.guards}, {args[1], union(current.guards, holds(args[0], false))}}, true
	case function == "_?_:_" && len(args) == 3:
		return []node{
			{args[0], current.guards},
			{args[1], union(current.guards, holds(args[0], true))},
			{args[2], union(current.guards, holds(args[0], false))},
		}, true
	}
	return nil, false
}

// children is each subexpression of the node's expression with the paths guarded in it.
func children(current node) []node {
	if operands, ok := logicalOperands(current); ok {
		return operands
	}
	expr := current.expr
	if expr.Kind() == ast.ComprehensionKind {
		return comprehensionChildren(expr.AsComprehension(), current.guards)
	}
	var parts []ast.Expr
	switch expr.Kind() {
	case ast.SelectKind:
		parts = []ast.Expr{expr.AsSelect().Operand()}
	case ast.CallKind:
		if expr.AsCall().IsMemberFunction() {
			parts = append(parts, expr.AsCall().Target())
		}
		parts = append(parts, expr.AsCall().Args()...)
	case ast.ListKind:
		parts = expr.AsList().Elements()
	case ast.MapKind:
		parts = entryParts(expr.AsMap().Entries())
	case ast.StructKind:
		parts = entryParts(expr.AsStruct().Fields())
	}
	nodes := make([]node, len(parts))
	for i, part := range parts {
		nodes[i] = node{part, current.guards}
	}
	return nodes
}

func entryParts(entries []ast.EntryExpr) []ast.Expr {
	var parts []ast.Expr
	for _, entry := range entries {
		if entry.Kind() == ast.MapEntryKind {
			parts = append(parts, entry.AsMapEntry().Key(), entry.AsMapEntry().Value())
		} else {
			parts = append(parts, entry.AsStructField().Value())
		}
	}
	return parts
}

// comprehensionChildren: a comprehension's range and initial value see the guards; its condition, step and
// result see them without the paths its own variables shadow.
func comprehensionChildren(c ast.ComprehensionExpr, outer guards) []node {
	shadowed := []string{c.IterVar(), c.IterVar2(), c.AccuVar()}
	inner := guards{}
	for path := range outer {
		if root, _, _ := strings.Cut(path, "\x00"); !slices.Contains(shadowed, root) {
			inner[path] = true
		}
	}
	return []node{
		{c.IterRange(), outer}, {c.AccuInit(), outer},
		{c.LoopCondition(), inner}, {c.LoopStep(), inner}, {c.Result(), inner},
	}
}
