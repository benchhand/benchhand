// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

package profile

import (
	"encoding/json"
	"fmt"
	"path/filepath"
	"strings"

	"cel.dev/cel-go/cel"

	"github.com/benchhand/benchhand-next/tools/celcheck/internal/contracts"
)

const declarationSuffix = ".declaration.json"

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
	contracts.ScopeSlotChecksByIteration:     cel.ListType(cel.StringType),
	contracts.ScopeSlotRigor:                 cel.ListType(cel.StringType),
	contracts.ScopeSlotDispatch:              cel.StringType,
	contracts.ScopeSlotFidelity:              cel.StringType,
}

// SlotOutputType is the type an expression of the scope must compute. It reads the scope's declaration, the
// <scope>.declaration.json beside the manifest, and refuses a declaration that breaks its contract or names
// another scope.
func SlotOutputType(v *Verified) (*cel.Type, error) {
	scope := strings.TrimSuffix(filepath.Base(v.Path), manifestSuffix)
	r := reporter{path: filepath.Join(filepath.Dir(v.Path), scope+declarationSuffix), scope: scope}
	data, err := r.read(r.path)
	if err != nil {
		return nil, err
	}
	if err := r.schema(data, declarationSchema, "the declaration breaks its contract Cel.Scope.ScopeDeclaration"); err != nil {
		return nil, err
	}
	declaration := contracts.ScopeDeclaration{}
	if err := json.Unmarshal(data, &declaration); err != nil {
		return nil, r.refuse("cel.profile.invalid", "", "the declaration breaks its contract Cel.Scope.ScopeDeclaration: "+err.Error())
	}
	if string(declaration.Name) != scope {
		return nil, r.refuse("cel.profile.invalid", "/name", "the declaration names another scope")
	}
	output, found := slotOutputTypes[declaration.Slot]
	if !found {
		return nil, r.refuse("cel.profile.invalid", "/slot", fmt.Sprintf("the tool knows no output type of slot %s", declaration.Slot))
	}
	return output, nil
}
