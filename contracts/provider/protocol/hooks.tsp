// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The collision, renderer, viewer, process-check, store and policy hooks' params and result. Part of provider/protocol: protocol.tsp imports it, in order.

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

namespace Provider.Protocol;

union CollisionCheckParams {
  HookParamsBase,
}

union CollisionCheckResult {
  HookResultBase,
}

union CollisionSweepParams {
  HookParamsBase,
}

union CollisionSweepResult {
  HookResultBase,
}

union RendererRenderParams {
  HookParamsBase,
}

union RendererRenderResult {
  HookResultBase,
}

union RendererSnapshotParams {
  HookParamsBase,
}

union RendererSnapshotResult {
  HookResultBase,
}

union ViewerShowParams {
  HookParamsBase,
}

union ViewerShowResult {
  HookResultBase,
}

union ViewerCompareParams {
  HookParamsBase,
}

union ViewerCompareResult {
  HookResultBase,
}

union ViewerCaptureParams {
  HookParamsBase,
}

union ViewerCaptureResult {
  HookResultBase,
}

union ProcessCheckCheckParams {
  HookParamsBase,
}

union ProcessCheckCheckResult {
  HookResultBase,
}

union StorePutParams {
  HookParamsBase,
}

union StorePutResult {
  HookResultBase,
}

union StoreGetParams {
  HookParamsBase,
}

union StoreGetResult {
  HookResultBase,
}

union StoreListParams {
  HookParamsBase,
}

union StoreListResult {
  HookResultBase,
}

union PolicyEvaluateParams {
  HookParamsBase,
}

union PolicyEvaluateResult {
  HookResultBase,
}
