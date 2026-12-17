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
// slot's type, or a cel.presence.* finding for each read the presence lint refuses (FR-031). The expression isn't a
// file, so a finding has no path, host_path, line or column to name it by: its message gives the position, and the
// scope is its subject. The text is fixed: the checker's own message can quote the expression's literals (FR-049).
func checkExpression(verified *profile.Verified, built *cel.Env, scope string, want *cel.Type, expression string, stdout, stderr io.Writer) int {
	checked, issues := built.Compile(expression)
	if issues != nil && issues.Err() != nil {
		return refuse(stdout, stderr, checkFailures(scope, issues))
	}
	if !checked.OutputType().IsExactType(want) {
		message := fmt.Sprintf("the expression gives %s, not %s, the type of the scope's slot", checked.OutputType(), want)
		return refuse(stdout, stderr, []contracts.Finding{expressionFinding("cel.check.output_type", scope, 1, 1, message)})
	}
	return presenceRefusals(verified, checked, scope, stdout, stderr)
}

// presenceRefusals runs the presence lint on the checked expression: exit 0 when no read is refused, exit 1 with a
// finding per refusal otherwise, and exit 2 for an error of the lint itself.
func presenceRefusals(verified *profile.Verified, checked *cel.Ast, scope string, stdout, stderr io.Writer) int {
	place := func(refusal lint.Refusal) contracts.Finding {
		return expressionFinding(refusal.Code, scope, refusal.Line, refusal.Column, refusal.Message())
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
		findings = append(findings, expressionFinding("cel.check.failed", scope, issue.Location.Line(), issue.Location.Column()+1, "the checker refuses the expression here"))
	}
	return findings
}

// expressionFinding is a finding at the 1-based line and column of the standalone expression. The expression has
// no file, so the position is in the message: no path or host_path could name what it is a position in.
func expressionFinding(code, scope string, line, column int, message string) contracts.Finding {
	return checkFinding(code, scope, fmt.Sprintf("line %d, column %d: %s", line, column, message))
}

func checkFinding(code, scope, message string) contracts.Finding {
	return contracts.Finding{
		Code:     contracts.FindingCode(code),
		Severity: contracts.FindingSeverityError,
		Message:  message,
		Subject:  &scope,
	}
}
