// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package main

import (
	"fmt"
	"io"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

// checkExpression type-checks one standalone expression in the environment, for the cross-checker gate (FR-036).
// An accepted expression prints nothing and exits 0. A refused one prints a finding per issue and exits 1:
// cel.check.failed for each issue of the checker, or cel.check.output_type when the expression doesn't compute
// its slot's type. The expression isn't a file, so a finding names its location in its message and the scope as
// its subject. The text is fixed: the checker's own message can quote the expression's literals (FR-049).
func checkExpression(built *cel.Env, scope string, want *cel.Type, expression string, stdout, stderr io.Writer) int {
	checked, issues := built.Compile(expression)
	if issues != nil && issues.Err() != nil {
		return refuse(stdout, stderr, checkFailures(scope, issues))
	}
	if !checked.OutputType().IsExactType(want) {
		message := fmt.Sprintf("line 1, column 1: the expression gives %s, not %s, the type of the scope's slot", checked.OutputType(), want)
		return refuse(stdout, stderr, []contracts.Finding{checkFinding("cel.check.output_type", scope, message)})
	}
	// STUB(bhn-rzqg): the presence lint over the checked AST goes here, so that has() on a required field and an
	// unguarded select of an optional one are refused as the host's lint refuses them (cel.presence.*). Until it
	// lands, an expression the checker accepts and the slot's type allows passes.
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
