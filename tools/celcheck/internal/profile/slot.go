// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package profile

import (
	"fmt"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand/tools/celcheck/internal/contracts"
)

// slotOutputTypes is the type each slot's expression computes: bool for a standalone slot, and a rule-list kind's
// output type for the other four (Cel.Scope.ScopeSlot). It is the host's table
// (benchhand_core.cel.host.SLOT_OUTPUT_TYPES).
var slotOutputTypes = map[contracts.ScopeSlot]*cel.Type{
	contracts.ScopeSlotGateRequirement:       cel.BoolType,
	contracts.ScopeSlotEdgeGuard:             cel.BoolType,
	contracts.ScopeSlotVoidScope:             cel.BoolType,
	contracts.ScopeSlotStageCheck:            cel.BoolType,
	contracts.ScopeSlotApprovalScopeSelector: cel.BoolType,
	contracts.ScopeSlotDesignParameters:      cel.BoolType,
	contracts.ScopeSlotFlowCondition:         cel.BoolType,
	contracts.ScopeSlotChecksByIteration:     cel.ListType(cel.StringType),
	contracts.ScopeSlotRigor:                 cel.ListType(cel.StringType),
	contracts.ScopeSlotDispatch:              cel.StringType,
	contracts.ScopeSlotFidelity:              cel.StringType,
}

// SlotOutputType is the type an expression of the scope must compute. The scope's slot comes from the lookup the
// generator writes from contracts/cel/scopes.yaml into the binary (contracts.ScopeSlots), so the type needs no
// file beside the manifest and its descriptor set.
func SlotOutputType(v *Verified) (*cel.Type, error) {
	scope := string(v.Manifest.Name)
	r := reporter{path: v.Path, scope: scope}
	slot, found := contracts.ScopeSlots[scope]
	if !found {
		return nil, r.refuse("cel.profile.invalid", "/name", "the tool knows no slot of this scope")
	}
	output, found := slotOutputTypes[slot]
	if !found {
		return nil, r.refuse("cel.profile.invalid", "/name", fmt.Sprintf("the tool knows no output type of slot %s", slot))
	}
	return output, nil
}

// KindOutputType is the type every output of a rule list of the kind computes: its kind's slot type
// (FR-018). ok is false for a kind the tool doesn't know.
func KindOutputType(kind contracts.RuleListKind) (output *cel.Type, ok bool) {
	switch kind {
	case contracts.RuleListKindChecksByIteration, contracts.RuleListKindDispatch,
		contracts.RuleListKindFidelity, contracts.RuleListKindRigor:
		return slotOutputTypes[contracts.ScopeSlot(kind)], true
	}
	return nil, false
}
