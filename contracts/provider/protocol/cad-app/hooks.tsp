// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The cad-app hooks with no bodies of their own: drawing, assembly and fem. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

union CadAppDrawingParams {
  HookParamsBase,
}

union CadAppDrawingResult {
  HookResultBase,
}

union CadAppAssemblyParams {
  HookParamsBase,
}

union CadAppAssemblyResult {
  HookResultBase,
}

union CadAppFemParams {
  HookParamsBase,
}

union CadAppFemResult {
  HookResultBase,
}
