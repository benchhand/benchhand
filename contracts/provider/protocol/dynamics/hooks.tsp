// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The dynamics hook's params and result. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

union DynamicsHoldParams {
  HookParamsBase,
}

union DynamicsHoldResult {
  HookResultBase,
}
