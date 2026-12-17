// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package profile

import (
	"fmt"
	"regexp"
	"strings"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

// Refusal is a manifest or environment the tool refuses, with one finding per refusal found at the step that
// refused. The caller exits 1 for it and writes its findings as JSON lines (research R11).
type Refusal struct {
	Findings []contracts.Finding
}

func (r *Refusal) Error() string {
	messages := make([]string, len(r.Findings))
	for i, finding := range r.Findings {
		messages[i] = finding.Message
	}
	return strings.Join(messages, "; ")
}

// reporter builds the findings about one manifest. A finding names the manifest's path as the caller gave it, in
// host_path, and the scope as its subject, and never quotes a value of the manifest (FR-049). The manifest isn't a
// project file, so a finding can't carry a pointer (Common.Finding allows one only beside path); the message
// names the pointer instead.
type reporter struct {
	path  string
	scope string
}

func (r reporter) finding(code, pointer, message string) contracts.Finding {
	if pointer != "" {
		message += " (at " + pointer + ")"
	}
	return contracts.Finding{
		Code:     contracts.FindingCode(code),
		Severity: contracts.FindingSeverityError,
		HostPath: &r.path,
		Message:  message,
		Subject:  &r.scope,
	}
}

func (r reporter) refuse(code, pointer, message string) *Refusal {
	return &Refusal{Findings: []contracts.Finding{r.finding(code, pointer, message)}}
}

var identifier = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]*$`)

// shown is name when it reads as an identifier, and what otherwise, so a finding never repeats arbitrary text.
func shown(name, what string) string {
	if identifier.MatchString(name) {
		return name
	}
	return what
}

// extensionInventory holds the extension versions, in cel-go's numbering, that both engines implement
// (research R5). It is the host's table (benchhand_core.cel.profile.EXTENSION_INVENTORY): cel-expr-python builds
// an environment for a version it lacks without an error, so the tool refuses any version outside the table
// instead of trusting the engine to.
var extensionInventory = map[contracts.ExtensionName][]int64{
	contracts.ExtensionNameMath:     {0, 1, 2},
	contracts.ExtensionNameOptional: {0, 1, 2},
	contracts.ExtensionNameLists:    {0, 1, 2},
	contracts.ExtensionNameSets:     {0},
	contracts.ExtensionNameStrings:  {0, 1, 2, 3, 4},
	contracts.ExtensionNameEncoders: {0},
}

// inventory refuses each extension version outside the table and each checker option the tool can't set: both
// options take only false, which is what the checker does without them (FR-016, FR-038).
func (r reporter) inventory(manifest *contracts.EnvironmentProfile) error {
	var findings []contracts.Finding
	for i, extension := range manifest.Extensions {
		if !inList(extensionInventory[extension.Name], extension.Version) {
			message := fmt.Sprintf("extension %s at version %d isn't in the tool's inventory, so the tool can't build the environment the manifest names",
				shown(string(extension.Name), "an extension"), extension.Version)
			findings = append(findings, r.finding("cel.extension.unsupported", fmt.Sprintf("/extensions/%d", i), message))
		}
	}
	options := map[string]bool{
		"cross_type_numeric_comparisons": manifest.Options.CrossTypeNumericComparisons,
		"homogeneous_aggregate_literals": manifest.Options.HomogeneousAggregateLiterals,
	}
	for _, name := range []string{"cross_type_numeric_comparisons", "homogeneous_aggregate_literals"} {
		if options[name] {
			message := fmt.Sprintf("checker option %s can't be set to true by the tool", name)
			findings = append(findings, r.finding("cel.option.unsupported", "/options/"+name, message))
		}
	}
	if len(findings) > 0 {
		return &Refusal{Findings: findings}
	}
	return nil
}

func inList(list []int64, value int64) bool {
	for _, item := range list {
		if item == value {
			return true
		}
	}
	return false
}
