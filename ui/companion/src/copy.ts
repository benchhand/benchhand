// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Every fixed label, template, empty state and tooltip on the companion page. Components hold no string
// literals of their own: they take one from here and fill it with record fields. A template is a function
// of record values; it adds no claim the record does not hold.

import type { ServeCheckCounts } from "./adapter/contract";

export const copy = {
  product: "benchhand",
  /** The document title of the workbench, as index.html has it. */
  docTitle: "benchhand · companion",
  skip: "Skip to the model",
  theme: { label: "Dark theme" },

  band: {
    stage: "Stage",
    stageTip: "Where the flow stands. It is advice: no stage blocks the next.",
  },

  phases: {
    label: "Where the design stands",
    titles: {
      brief: "Brief",
      design: "Design",
      develop: "Develop and verify",
      issue: "Issue a revision",
      make: "Make and test",
    },
    current: "Current stage",
    noStage: "No stage",
    openTip: (title: string) => `Open the ${title.toLowerCase()} page`,
    flow: "Flow",
    flowTip: "Open the flow: its stages, its transitions and what is unmet",
  },

  unmet: {
    /** The count of conditions out of the current stage that are unmet. Conditions are advice, so the words never
     * say the next stage is closed. */
    status: (n: number) => `${n} ${n === 1 ? "condition" : "conditions"} unmet`,
    title: (stage: string) => `Unmet on the way out of ${stage}`,
    note: "Advice only: the flow can move on with these unmet.",
    to: (stage: string) => `To ${stage}`,
    next: "Next",
    result: { fail: "Not met", unknown: "Not known" },
  },

  page: {
    back: "Workbench",
    backTip: "Back to the workbench (Escape)",
    docTitle: (title: string) => `${title} · benchhand`,
    of: (v: string) => `As saved in ${v}`,
    noVersion: "The record holds no saved version yet.",
  },

  brief: {
    spec: "spec.md",
    noSpec: (v: string) => `${v} holds no spec.md`,
    requirements: (n: number) => `Requirements · ${n}`,
    none: (v: string) => `${v} holds no requirement`,
    cols: { id: "Requirement", text: "Text", priority: "Priority", credit: "Credit" },
    priority: { must: "Must", should: "Should", may: "May" },
    credit: {
      credited: "Credited",
      not_credited: "Not credited",
      unknown: "Not verified",
      waived: "Waived",
    },
    noBuild: (v: string) => `${v} has no kept build, so no requirement is credited.`,
  },

  design: {
    decisions: (n: number) => `Decisions · ${n}`,
    none: (v: string) => `${v} holds no decision`,
    cols: { id: "Decision", title: "Title", status: "Status", approval: "Approval", date: "Date" },
    status: { proposed: "Proposed", accepted: "Accepted", rejected: "Rejected" },
    approved: (status: string, by: string, at: string) => `${status} by ${by} on ${at}`,
    noApproval: "No approval",
    approvalNote: "An approval is what the decision file states; the record's checks decide whether it holds.",
  },

  develop: {
    heading: (n: number) => `Versions · ${n}`,
    caption: "Each saved version, newest first, with the tally of its kept build's checks",
    version: "Version",
    cols: {
      pass: "Passed",
      fail: "Failed",
      warn: "Warning",
      unknown: "Not verified",
      not_applicable: "Not applicable",
    },
    noBuild: "No kept build",
    open: (v: string) => `Show ${v} in the workbench`,
  },

  flow: {
    title: "Flow",
    stages: (n: number) => `Stages · ${n}`,
    transitions: (n: number) => `Transitions · ${n}`,
    current: "Current",
    edge: (from: string, to: string) => `${from} → ${to}`,
    conditions: (n: number) => `${n} ${n === 1 ? "condition" : "conditions"}`,
    unmet: (n: number) => `Unmet · ${n}`,
    noneUnmet: (stage: string) => `No condition out of ${stage} is unmet.`,
    met: "Met",
  },

  live: {
    label: "Live updates",
    open: "Live",
    closed: "Not connected",
    degraded: "Live updates unavailable",
    degradedTip:
      "The server can't read the project's versions and builds right now, so the page may miss a save or a build. It reads the record again once the server can.",
    announceDegraded:
      "Live updates are unavailable, so the record was read again. A build may not show here until they return.",
    stale: "Record out of date",
    staleTip: "The last read of the record failed, so what the page shows may be old. The next change reads it again.",
    closedTip: "The live stream isn't connected. Reload the page to reconnect.",
    connecting: "Connecting",
    follow: "Follow latest",
    followTip: "Show each new version as soon as the server attaches its build.",
    building: (v: string) => `Building ${v}`,
    announceBuild: (v: string) => `Building ${v}`,
    failed: (v: string, reason: string) => `The build of ${v} failed: ${reason}`,
    saved: (v: string) => `${v} saved`,
    ready: (v: string) => `${v} ready`,
    released: (v: string) => `${v} is ready`,
    announceRelease: (v: string) => `${v} built. The model now shows ${v}.`,
    stage: (title: string) => `The flow moved to ${title}`,
    resync: "The live stream missed some changes, so the record was read again.",
  },

  viewer: {
    region: "Model",
    canvas: (v: string) => `3D model of ${v}`,
    title: (v: string) => v,
    comparedWith: (base: string) => `compared with ${base}`,
    nearestModel: (v: string) => `model ${v}`,
    modes: { label: "Compare", single: "Single", overlay: "Overlay", side: "Side by side" },
    base: "Compare with",
    noModel: (v: string) => `No 3D model for ${v}`,
    noModelNext: (v: string) => `Show ${v}`,
    noModelHint: (v: string) => `${v} is the nearest version with a model.`,
    paintError: (v: string) => `What paints ${v} (its compare and checks) didn't load`,
    loading: (v: string) => `Loading ${v}`,
    error: (v: string) => `The ${v} model didn't load`,
    retry: "Try again",
    fit: "Fit model to view",
    labels: "Part labels",
    labelsShort: "Labels",
    labelsTip: "Part labels on the model, on or off (L)",
    selectShort: "Highlight",
    full: "Full screen",
    fullOn: "Full screen (F)",
    fullOff: "Leave full screen (F or Esc)",
    selectColour: "Selection color",
    selectColourTip: "Highlight selected parts on the model. Off, they keep their own paint.",
    hiddenCount: (n: number) => `${n} hidden`,
    showAll: "Show all",
    showAllTip: "Show every hidden part again",
    more: (n: number) => `+${n} more`,
    less: "Show less",
    moreLabel: (pn: string, n: number) => `Show ${n} more changes on ${pn}`,
    lessLabel: (pn: string) => `Show fewer changes on ${pn}`,
    noCompare: "No comparison",
    camera: "Move camera",
    orbit: { left: "Turn left", right: "Turn right", up: "Tilt up", down: "Tilt down" },
    pan: { left: "Pan left", right: "Pan right", up: "Pan up", down: "Pan down" },
    padRows: { turn: "Turn", pan: "Pan", zoom: "Zoom" },
    zoomIn: "Zoom in",
    zoomOut: "Zoom out",
    keys: ". Arrow keys turn, Shift and arrows pan, plus and minus zoom, 0 fits. Shift-click adds a part to the selection. Escape clears it.",
    legend: "Colors on the model",
    paint: {
      changed: "Changed",
      added: "Added",
      removed: "Removed",
      fail: "Failed",
      warn: "Not verified",
      select: "Selected",
    },
    change: { added: "added", removed: "removed" },
    volume: (kind: "added" | "removed", mm3: string) => `${kind === "added" ? "Added" : "Removed"} ${mm3}`,
  },

  timeline: {
    label: "Versions",
    stepName: (v: string, parts: string[]) => `${v}, ${parts.join(", ")}`,
    model: "3D model",
    noModel: "no 3D model",
    building: (v: string) => `${v}, building`,
    base: "compared",
    noResult: "no kept build",
    /** A version whose kept build the page can no longer vouch for: its tally is not shown. */
    unconfirmed: "result not confirmed",
    /** What a version's kept build recorded: a tally of its checks. It is not a verdict on the version. */
    tally: (c: ServeCheckCounts) =>
      [
        `${c.pass} ${c.pass === 1 ? "check" : "checks"} passed`,
        `${c.fail} failed`,
        ...(c.warn ? [`${c.warn} warning`] : []),
        ...(c.unknown ? [`${c.unknown} not verified`] : []),
        ...(c.not_applicable ? [`${c.not_applicable} not applicable`] : []),
      ].join(", "),
  },

  tabs: { label: "Record of the shown version", changes: "Changes", checks: "Checks", parts: "Parts", files: "Files" },

  changes: {
    heading: (from: string, to: string) => `${from} → ${to}`,
    parts: "Parts",
    noChange: (from: string, to: string) => `No part changed between ${from} and ${to}`,
    noBase: (v: string) => `No version before ${v}`,
    off: (v: string) => `${v} on its own. Choose a version in Compare with to see what changed.`,
    change: { changed: "Changed", added: "Added", removed: "Removed" },
    uncompared: "Not compared",
    uncomparedNote: "The compare could not judge these parts. They are not shown as unchanged.",
    incomplete: "The compare is not complete: some parts have no answer.",
    mm3: (n: number) => `${Number(n.toFixed(1))} mm³`,
    record: "Record",
    recordNote: "Changes of the record that no part above holds.",
    recordOp: { added: "added", removed: "removed", changed: "changed" },
    paramOp: { added: "added", removed: "removed" },
    arrow: "→",
    from: (v: string) => `in ${v}`,
  },

  checks: {
    heading: (v: string) => `Checks on ${v}`,
    notBuilt: (v: string) => `${v} has no kept build, so no check has a result.`,
    counts: (c: { pass: number; fail: number; warn: number; unknown: number; not_applicable: number }) =>
      [
        `${c.pass} passed`,
        `${c.fail} failed`,
        `${c.warn} warning`,
        `${c.unknown} not verified`,
        `${c.not_applicable} not applicable`,
      ].join(" · "),
    none: (v: string) => `No check ran on ${v}`,
    milestone: { save: "Save", build: "Build", release: "Release" },
    measured: (quantity: string, value: number, unit: string) =>
      `Measured ${quantity} ${Number(value.toFixed(4))} ${unit}`,
    basis: {
      machine: "Limit from the machine",
      calibrated: "Limit from its calibration",
      generic: "Limit from a generic rule",
    },
    reason: (code: string) => `Reason ${code}`,
  },

  status: {
    fail: "Failed",
    caution: "Warning",
    warn: "Not verified",
    pass: "Passed",
    nodata: "No result",
    na: "Not applicable",
    waived: "Waived",
  },

  parts: {
    heading: (v: string, n: number) => `Parts on ${v} · ${n}`,
    made: "Made",
    bought: "Bought",
    existing: "Existing",
    showAll: "Show all parts",
    showAllTip: "Show every part",
    hideAllTip: "Hide every part",
    hiddenOf: (n: number, total: number) => `${n} of ${total} hidden`,
    show: (pn: string) => `Show ${pn} on the model`,
    showTip: (pn: string) => `Show ${pn}`,
    hideTip: (pn: string) => `Hide ${pn}`,
    selectTip: (title: string) => `${title}. Shift-click or Shift and an arrow key adds to the selection.`,
    selectedCount: (n: number) => `${n} selected`,
    expand: (pn: string) => `Show the parameters of ${pn}`,
    collapse: (pn: string) => `Hide the parameters of ${pn}`,
    parameters: (v: string) => `Parameters · values on ${v}`,
    noParameters: "This part has no parameters.",
    notHeld: (v: string) => `not in ${v}`,
    parameter: "Parameter",
    couldNot: (pn: string, why: string) => `The parameters of ${pn} didn't load: ${why}`,
  },

  files: {
    heading: (v: string) => `Files of ${v}`,
    download: (name: string, size: string) => `Download ${name}, ${size}`,
    none: (v: string) => `No files recorded for ${v}`,
    all: "Download all",
    allTip: (n: number, v: string, size: string) => `${n} files of ${v} in one zip, ${size} before packing`,
    allName: (project: string, v: string) => `${project}-${v}.zip`,
    fetching: (done: number, total: number) => `Fetching ${done} of ${total}`,
    packing: "Packing the zip",
    saved: (name: string) => `${name} saved`,
    failed: (name: string) => `${name} didn't download.`,
    notDownloaded: (name: string, why: string) => `${name} didn't download: ${why}.`,
  },

  pick: {
    hint: (n: number, total: number, pn: string) => `${n} of ${total} · ${pn}`,
    menu: (n: number) => `${n} parts here`,
    equipment: "Customer equipment",
  },

  layout: {
    handle: "Record column width",
    handleTip: "Drag, or use the arrow keys, to resize. Double-click resets.",
  },

  load: {
    record: "The record",
    error: (what: string) => `${what} didn't load`,
    retry: "Try again",
  },
  units: { kb: (n: string | number) => `${n} kB`, mb: (n: string | number) => `${n} MB` },
};
