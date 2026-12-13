// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"io"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

// checkExpression type-checks one standalone expression in the environment, for the cross-checker gate (FR-036).
// An accepted expression prints nothing and exits 0. A refused one prints a cel.check.failed finding per issue,
// at its line and column, and exits 1. The finding's text is fixed: the checker's own message can quote the
// expression's literals (FR-049).
func checkExpression(built *cel.Env, expression string, stdout, stderr io.Writer) int {
	_, issues := built.Compile(expression)
	if issues == nil || issues.Err() == nil {
		return 0
	}
	var findings []contracts.Finding
	for _, issue := range issues.Errors() {
		line, column := int64(issue.Location.Line()), int64(issue.Location.Column()+1)
		findings = append(findings, contracts.Finding{
			Code:     "cel.check.failed",
			Severity: contracts.FindingSeverityError,
			Line:     &line,
			Column:   &column,
			Message:  "the checker refuses the expression here",
		})
	}
	return refuse(stdout, stderr, findings)
}
