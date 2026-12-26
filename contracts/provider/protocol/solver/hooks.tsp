// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The solver hooks' params and result. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

union SolverSolveParams {
  HookParamsBase,
}

union SolverSolveResult {
  HookResultBase,
}

union SolverMeshParams {
  HookParamsBase,
}

union SolverMeshResult {
  HookResultBase,
}

union SolverDensityParams {
  HookParamsBase,
}

union SolverDensityResult {
  HookResultBase,
}

union SolverRenderParams {
  HookParamsBase,
}

union SolverRenderResult {
  HookResultBase,
}
