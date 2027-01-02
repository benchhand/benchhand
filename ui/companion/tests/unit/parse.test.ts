// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { describe, expect, it } from "vitest";
import {
  checksBody,
  compareBody,
  eventBody,
  filesBody,
  flowBody,
  type Parser,
  partBody,
  partsIndexBody,
  projectBody,
  ShapeError,
  versionsBody,
} from "../../src/adapter/parse";
import { fixture } from "./fixtures";

const BODIES: [string, string, Parser<unknown>][] = [
  ["project", "project", projectBody],
  ["versions", "versions", versionsBody],
  ["flow", "flow", flowBody],
  ["parts/index", "parts/index", partsIndexBody],
  ["files/0.6.0", "files/0.6.0", filesBody],
  ["checks/0.6.0", "checks/0.6.0", checksBody],
  ["diff/0.4.0-0.6.0", "diff/0.4.0-0.6.0", compareBody],
];

describe("the parsers", () => {
  it.each(BODIES)("accept the fixture body of %s unchanged", (_name, file, parse) => {
    const body = fixture(file);
    expect(parse(body, file)).toEqual(body);
  });

  it("refuse a missing field, naming its path", () => {
    const body = fixture("versions") as { versions: Record<string, unknown>[] };
    delete body.versions[2]?.message;
    expect(() => versionsBody(body, "api/versions")).toThrow(
      "api/versions: /versions/2 must have required property 'message'",
    );
  });

  it("refuse an explicit null where the contract has none", () => {
    const body = fixture("parts/index") as { parts: Record<string, unknown>[] };
    body.parts[0] = { ...body.parts[0], title: null };
    expect(() => partsIndexBody(body, "api/parts/index")).toThrow(ShapeError);
  });

  it("refuse a count that is not a whole number of zero or more", () => {
    for (const bad of [-1, 1.5, Number.NaN, "3", null]) {
      const body = fixture("versions") as { versions: { build: { counts: Record<string, unknown> } | null }[] };
      const build = body.versions[1]?.build;
      if (!build) throw new Error("the fixture's 0.2.0 has a build");
      build.counts.pass = bad;
      expect(() => versionsBody(body, "api/versions")).toThrow(ShapeError);
    }
  });

  it("refuse a status or a supply the contract does not name", () => {
    const checks = fixture("checks/0.6.0") as { checks: { checks: Record<string, unknown>[] } };
    checks.checks.checks[0] = { ...checks.checks.checks[0], status: "passed" };
    expect(() => checksBody(checks, "api/checks/0.6.0")).toThrow(
      "api/checks/0.6.0: /checks/checks/0/status must be equal to one of the allowed values",
    );
    const parts = fixture("parts/index") as { parts: Record<string, unknown>[] };
    parts.parts[0] = { ...parts.parts[0], supply: "borrow" };
    expect(() => partsIndexBody(parts, "api/parts/index")).toThrow(ShapeError);
  });

  it("refuse a status no serve check result has: not_assessed and waived are not among the contract's", () => {
    for (const bad of ["not_assessed", "waived", "PASS", "", null]) {
      const checks = fixture("checks/0.6.0") as { checks: { checks: Record<string, unknown>[] } };
      checks.checks.checks[1] = { ...checks.checks.checks[1], status: bad };
      expect(() => checksBody(checks, "api/checks/0.6.0")).toThrow(
        "/checks/checks/1/status must be equal to one of the allowed values",
      );
    }
  });

  it("read a check's basis and reason when it has them, and refuse a basis the contract does not name", () => {
    const checks = fixture("checks/0.2.0", "lamp") as never;
    expect(() => checksBody(checks, "api/checks/0.2.0")).not.toThrow();
    const body = fixture("checks/0.2.0", "lamp") as { checks: { checks: Record<string, unknown>[] } };
    body.checks.checks[0] = { ...body.checks.checks[0], basis: "guess" };
    expect(() => checksBody(body, "api/checks/0.2.0")).toThrow(
      "/checks/checks/0/basis must be equal to one of the allowed values",
    );
  });

  it("refuse a compare with no entity diff, or an entity change with no kind, key or op", () => {
    const compare = fixture("diff/0.1.0-0.2.0", "lamp") as { entities?: unknown };
    expect(compareBody(compare, "api/diff/0.1.0-0.2.0")).toEqual(compare);
    delete compare.entities;
    expect(() => compareBody(compare, "api/diff/0.1.0-0.2.0")).toThrow("must have required property 'entities'");
    const bad = fixture("diff/0.1.0-0.2.0", "lamp") as { entities: { changes: Record<string, unknown>[] } };
    bad.entities.changes[0] = { ...bad.entities.changes[0], op: "replaced" };
    expect(() => compareBody(bad, "api/diff/0.1.0-0.2.0")).toThrow(
      "/entities/changes/0/op must be equal to one of the allowed values",
    );
  });

  it("read a part's number, its title and its supply, and refuse a supply the contract does not name", () => {
    const part = fixture("parts/LMP-0004@0.2.0", "lamp") as { part: Record<string, unknown> };
    expect(partBody(part, "api/parts/LMP-0004")).toEqual(part);
    part.part = { ...part.part, supply: "borrow" };
    expect(() => partBody(part, "api/parts/LMP-0004")).toThrow(ShapeError);
  });

  it("read a part with no parameters, and refuse parameters that are null or not a map", () => {
    const part = fixture("parts/LMP-0004@0.2.0", "lamp") as { part: Record<string, unknown> };
    const { parameters: _held, ...without } = part.part;
    expect(() => partBody({ ...part, part: without }, "api/parts/LMP-0004")).not.toThrow();
    for (const bad of [null, [], "none", 3]) {
      expect(() => partBody({ ...part, part: { ...part.part, parameters: bad } }, "api/parts/LMP-0004")).toThrow(
        "api/parts/LMP-0004: /part/parameters must be object",
      );
    }
  });

  it("refuse a part that makes without a process, whether or not it holds parameters", () => {
    const part = fixture("parts/LMP-0004@0.2.0", "lamp") as { part: Record<string, unknown> };
    expect(part.part.supply).toBe("make");
    const { process: _process, parameters: _parameters, ...bare } = part.part;
    expect(() => partBody({ ...part, part: bare }, "api/parts/LMP-0004")).toThrow(
      "api/parts/LMP-0004: /part must have required property 'process'",
    );
    const { process: _held, ...withParameters } = part.part;
    expect(() => partBody({ ...part, part: withParameters }, "api/parts/LMP-0004")).toThrow(ShapeError);
  });

  it("refuse a part number the contract does not accept, in the index and in a part", () => {
    const index = fixture("parts/index") as { parts: Record<string, unknown>[] };
    const first = index.parts[0] as { pn: string };
    index.parts[0] = { ...first, pn: first.pn.toLowerCase() };
    expect(() => partsIndexBody(index, "api/parts/index")).toThrow("/parts/0/pn must match pattern");
    const part = fixture("parts/LMP-0004@0.2.0", "lamp") as { pn: string };
    expect(() => partBody({ ...part, pn: "lmp-0004" }, "api/parts/LMP-0004")).toThrow("/pn must match pattern");
  });

  it("refuse a compare with no machine changes list", () => {
    const compare = fixture("diff/0.1.0-0.2.0", "lamp") as { entities: Record<string, unknown> };
    delete compare.entities.machines;
    expect(() => compareBody(compare, "api/diff/0.1.0-0.2.0")).toThrow(
      "api/diff/0.1.0-0.2.0: /entities must have required property 'machines'",
    );
  });

  it("refuse a body that is not an object", () => {
    for (const parse of [projectBody, versionsBody, flowBody, filesBody, checksBody, compareBody, partBody]) {
      expect(() => parse([], "api/x")).toThrow(ShapeError);
      expect(() => parse(null, "api/x")).toThrow(ShapeError);
    }
  });
});

describe("eventBody", () => {
  it("reads each event of the contract with the fields the page reads", () => {
    const events = [
      { type: "version.saved", version: "0.7.0", tag: "v0.7.0", version_commit: "a".repeat(40) },
      { type: "build.queued", job: "j", version: "0.7.0" },
      { type: "build.started", job: "j", version: "0.7.0" },
      { type: "build.finished", job: "j", version: "0.7.0" },
      { type: "build.attached", version: "0.7.0", build_commit: "b".repeat(40) },
      { type: "build.failed", job: "j", version: "0.7.0", reason: "build.stopped" },
      { type: "build.cancelled", job: "j", version: "0.7.0" },
      { type: "release.composed", version: "0.7.0", tag: "release/v0.7.0" },
      { type: "flow.stage_changed", from: null, to: "develop" },
      { type: "resync" },
      { type: "feed.degraded" },
    ];
    for (const e of events) expect(eventBody(e, "api/events")).toEqual(e);
  });

  it("refuses a type the contract does not have and an event missing what the page reads of it", () => {
    expect(() => eventBody({ type: "gate.opened" }, "api/events")).toThrow(ShapeError);
    expect(() => eventBody({ type: "build.attached", version: "0.7.0" }, "api/events")).toThrow(ShapeError);
    expect(() => eventBody({ type: "flow.stage_changed", to: "develop" }, "api/events")).toThrow(ShapeError);
    expect(() => eventBody("resync", "api/events")).toThrow(ShapeError);
  });
});
