// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"fmt"
	"io"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/lint"
	"github.com/benchhand/benchhand-next/tools/celcheck/internal/profile"
)

// checkExpression type-checks one standalone expression in the environment, for the cross-checker gate (FR-036).
// An accepted expression prints nothing and exits 0. A refused one prints a finding per issue and exits 1:
// cel.check.failed for each issue of the checker, cel.check.output_type when the expression doesn't compute its
// slot's type, or a cel.presence.* finding for each read the presence lint refuses (FR-031). The expression isn't a file, so a finding names its location in its message and the scope as
// its subject. The text is fixed: the checker's own message can quote the expression's literals (FR-049).
func checkExpression(verified *profile.Verified, built *cel.Env, scope string, want *cel.Type, expression string, stdout, stderr io.Writer) int {
	checked, issues := built.Compile(expression)
	if issues != nil && issues.Err() != nil {
		return refuse(stdout, stderr, checkFailures(scope, issues))
	}
	if !checked.OutputType().IsExactType(want) {
		message := fmt.Sprintf("line 1, column 1: the expression gives %s, not %s, the type of the scope's slot", checked.OutputType(), want)
		return refuse(stdout, stderr, []contracts.Finding{checkFinding("cel.check.output_type", scope, message)})
	}
	return presenceRefusals(verified, checked, scope, stdout, stderr)
}

// presenceRefusals runs the presence lint on the checked expression: exit 0 when no read is refused, exit 1 with a
// finding per refusal otherwise, and exit 2 for an error of the lint itself.
func presenceRefusals(verified *profile.Verified, checked *cel.Ast, scope string, stdout, stderr io.Writer) int {
	place := func(refusal lint.Refusal) contracts.Finding {
		message := fmt.Sprintf("line %d, column %d: %s", refusal.Line, refusal.Column, refusal.Message())
		return checkFinding(refusal.Code, scope, message)
	}
	findings, err := presenceLint(verified, place, checked)
	if err != nil {
		return infrastructure(stderr, err)
	}
	if len(findings) > 0 {
		return refuse(stdout, stderr, findings)
	}
	return 0
}

func checkFailures(scope string, issues *cel.Issues) []contracts.Finding {
	var findings []contracts.Finding
	for _, issue := range issues.Errors() {
		message := fmt.Sprintf("line %d, column %d: the checker refuses the expression here", issue.Location.Line(), issue.Location.Column()+1)
		findings = append(findings, checkFinding("cel.check.failed", scope, message))
	}
	return findings
}

func checkFinding(code, scope, message string) contracts.Finding {
	return contracts.Finding{
		Code:     contracts.FindingCode(code),
		Severity: contracts.FindingSeverityError,
		Message:  message,
		Subject:  &scope,
	}
}
