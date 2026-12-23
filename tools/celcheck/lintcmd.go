// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"fmt"

	"cel.dev/cel-go/cel"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/descriptorpb"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand/tools/celcheck/internal/lint"
	"github.com/benchhand/benchhand/tools/celcheck/internal/policy"
	"github.com/benchhand/benchhand/tools/celcheck/internal/profile"
)

// presenceLint runs the presence lint (FR-031) over each checked expression against the descriptor set of the
// verified profile, and gives a finding per refusal, in the order of the expressions and then of the source.
// place builds the finding of one refusal. An error is the lint's own, and no caller may take it for a pass.
func presenceLint(verified *profile.Verified, place func(lint.Refusal) contracts.Finding, checked ...*cel.Ast) ([]contracts.Finding, error) {
	set := &descriptorpb.FileDescriptorSet{}
	if err := proto.Unmarshal(verified.DescriptorSet, set); err != nil {
		return nil, fmt.Errorf("the scope's descriptor set can't be read for the presence lint: %w", err)
	}
	fields := lint.NewFields(set)
	var findings []contracts.Finding
	// seen holds the refusals given so far: the output and explanation expressions of one list share their
	// conditions, so the one refusal at one place is given once.
	seen := map[lint.Refusal]bool{}
	for _, expression := range checked {
		refused, err := lint.Check(expression.NativeRep(), fields)
		if err != nil {
			return nil, err
		}
		for _, refusal := range refused {
			if seen[refusal] {
				continue
			}
			seen[refusal] = true
			findings = append(findings, place(refusal))
		}
	}
	return findings, nil
}

// compileList compiles the list in the restricted profile and then runs the presence lint on its compiled
// expressions, the outputs and then the explanations, so that a list whose lint refuses doesn't compile (FR-031,
// FR-041). A list either step refuses gives a *profile.Refusal: for the lint, a finding per refusal at its line
// and column of the list. Any other error is the tool's own.
func compileList(verified *profile.Verified, built *cel.Env, found *list, path string, kind contracts.RuleListKind) (*policy.Compiled, error) {
	scope := string(verified.Manifest.Name)
	compiled, err := policy.Compile(built, scope, path, found.file, found.source, kind)
	if err != nil {
		return nil, err
	}
	place := func(refusal lint.Refusal) contracts.Finding {
		finding := checkFinding(refusal.Code, scope, refusal.Message())
		at, in := compiled.At(refusal.Line, refusal.Column)
		line, column := int64(at), int64(in)
		finding.HostPath, finding.Line, finding.Column = &path, &line, &column
		return finding
	}
	expressions := []*cel.Ast{compiled.Output}
	if compiled.Explanation != nil {
		expressions = append(expressions, compiled.Explanation)
	}
	findings, err := presenceLint(verified, place, expressions...)
	if err != nil {
		return nil, err
	}
	if len(findings) > 0 {
		return nil, &profile.Refusal{Findings: findings}
	}
	return compiled, nil
}
