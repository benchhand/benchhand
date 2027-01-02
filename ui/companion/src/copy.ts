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
    noStage: "None set",
    noStageTip: "The flow doesn't say which stage the project is at, so no stage is marked as current.",
    stageIs: (title: string, phase: string) => `The project is at ${title}, in ${phase}.`,
    writes: (outputs: readonly string[]) =>
      outputs.length ? `The flow declares these outputs for this stage: ${outputs.join(", ")}.` : "",
    needs: (n: number) => `${n} ${n === 1 ? "condition" : "conditions"} for moving on ${n === 1 ? "is" : "are"} unmet.`,
    needsNone: "Every condition for moving on is met.",
    needsUnknown: "Which conditions are unmet isn't known: the server didn't check every one.",
    advice: "Conditions are advice. An unmet one never blocks the next stage.",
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
    /** The short names the band's strip shows on a phone, where five full ones don't fit across. */
    short: { brief: "Brief", design: "Design", develop: "Develop", issue: "Issue", make: "Make" },
    current: "Current stage",
    openTip: (title: string) => `Open the ${title.toLowerCase()} page`,
  },

  unmet: {
    /** The count of conditions out of the current stage that are unmet. Conditions are advice, so the words never
     * say the next stage is closed. */
    status: (n: number) => `${n} ${n === 1 ? "condition" : "conditions"} unmet`,
    title: (stage: string) => `Unmet conditions for leaving ${stage}`,
    note: "Advice only. The project can move on with these unmet.",
    to: (stage: string) => `Leads to ${stage}`,
    next: "Next step",
    result: { fail: "Not met", unknown: "Not known" },
    /** The band's words when the flow's read didn't evaluate every condition out of the current stage: what is unmet
     * isn't known, so the band never shows a count, or none. */
    notEvaluated: "Conditions not known",
    notEvaluatedTip:
      "The server didn't check every condition for leaving the current stage, so which are unmet isn't known.",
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
    /** The versions list and the requirements disagree on whether the version has a kept build: neither is trusted. */
    buildDisagree: (v: string) =>
      `The versions list and the requirements disagree on whether ${v} has a kept build, so no credit is shown. It shows once the two agree.`,
    unconfirmed: "Not confirmed",
    /** The requirements' evidence is of another build than the version's kept build, as the record reads it. */
    otherBuild: (v: string) =>
      `The requirements' evidence is of another build than ${v}'s kept build, so no credit is shown. It shows once the two agree.`,
    /** The live updates are unavailable: a credit may be of a build the server can't confirm. */
    degraded: "Live updates are unavailable, so no credit is shown until the record is read again.",
  },

  design: {
    decisions: (n: number) => `Decisions · ${n}`,
    none: (v: string) => `${v} holds no decision`,
    cols: { id: "Decision", title: "Title", status: "Status", approval: "Approval", date: "Date" },
    status: { proposed: "Proposed", accepted: "Accepted", rejected: "Rejected" },
    approved: (status: string, by: string, at: string) => `${status} by ${by} on ${at}`,
    noApproval: "No approval",
    /** An approval block the file carries that doesn't bind this file: it names nobody as having approved it, and the
     * decision reads as proposed. */
    stale: "Approval does not match this decision, so it reads as proposed",
    missing: (status: string) => `The file says ${status.toLowerCase()}, with no approval, so it reads as proposed`,
    approvalNote: "A decision reads as accepted or rejected only while the user's approval names its current file.",
    explorations: (n: number) => `Explorations · ${n}`,
    noExplorations: (v: string) => `${v} holds no exploration`,
    /** Only some explorations are read: each is a request of its own. */
    explorationsCut: (shown: number, all: number) => `Showing ${shown} of ${all} explorations.`,
    noRounds: "Holds no round",
    rounds: (title: string, n: number) => `Rounds of ${title} · ${n}`,
    round: (n: number) => `Round ${n}`,
    roundOf: (n: number, title: string) => `Round ${n} · ${title}`,
    decisionOf: (id: string, status: string | null) => (status ? `Feeds ${id} · ${status}` : `Feeds ${id}`),
    noDecision: "Feeds no decision",
    /** The decision hasn't been accepted or rejected by the user, so what the round says of each concept is not a fate. */
    fatesHidden: (id: string | null) =>
      id
        ? `No concept has a fate yet: ${id} is not accepted or rejected.`
        : "No concept has a fate yet: the round feeds no decision that is accepted or rejected.",
    fate: {
      open: "Open",
      carried: "Carried to the next round",
      dropped: "Dropped",
      merged: "Merged",
      chosen: "Chosen",
      recommended: "Recommended, not chosen: the decision was rejected",
    },
    mergedInto: (label: string) => `Merged into ${label}`,
    noFate: "No fate shown",
    score: (percent: number) => `Score ${percent}`,
    incomplete: (scored: number, of: number) => `Not scored: ${scored} of ${of} criteria`,
    unscored: "Not scored",
    breakdown: (n: number) => `Score breakdown, ${n} ${n === 1 ? "criterion" : "criteria"}`,
    weight: (w: number) => `weight ${w}`,
    markOf: (score: number, scale: number) => `${score} of ${scale}`,
    sketchOf: (label: string) => `Sketch of ${label}`,
    noSketch: "No sketch",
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
    unconfirmed: "Tally not confirmed: live updates are unavailable",
    open: (v: string) => `Show ${v} in the workbench`,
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
    pageFailedTip: "The last read of this page failed, so it shows nothing current. Retry on the page.",
    closedTip: "The live stream isn't connected. Reload the page to reconnect.",
    connecting: "Connecting",
    follow: "Follow latest",
    followTip: "Show each new version as soon as the server attaches its build.",
    building: (v: string) => `Building ${v}`,
    announceBuild: (v: string) => `Building ${v}`,
    failed: (v: string, reason: string) => `The build of ${v} failed: ${reason}`,
    cancelled: (v: string) => `The build of ${v} stopped: it was cancelled`,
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
    noModelHint: (v: string) => `${v} is the closest version that has one.`,
    paintError: (v: string) => `The colors for ${v} (its comparison and checks) didn't load`,
    loading: (v: string) => `Loading ${v}`,
    error: (v: string) => `The ${v} model didn't load`,
    retry: "Try again",
    fit: "Fit model to view",
    labels: "Part labels",
    labelsShort: "Labels",
    labelsTip: "Part labels on the model, on or off (L)",
    selectShort: "Highlight",
    shade: {
      label: "Shade by",
      off: "Off",
      status: "Status",
      change: "Change",
      kind: "Kind",
      tip: "Color the parts by the worst result of their checks (Status), their change against the compared version (Change) or whether they are made, bought or a stand-in (Kind). Off keeps each part's material. Your choice lasts until you close the tab.",
      surfaces: "Surface",
      none: "No check",
      unavailable: "Result not shown",
      names: {
        added: "Added",
        changed: "Changed",
        removed: "Removed",
        same: "Unchanged",
        made: "Made",
        bought: "Bought",
        standIn: "Stand-in",
      } as Record<string, string>,
      needsCompare: "Pick a version to compare with to shade by change.",
    },
    previewShort: "Fast preview",
    previewTip:
      "Fast preview: a quicker, plainer model for a slow computer, without materials, outlines or shadow. Off, the detailed render draws each part in its material, smooth, with outlines and a ground shadow. Your choice lasts until you close the tab.",
    full: "Full screen",
    fullOn: "Full screen (F)",
    fullOff: "Leave full screen (F or Esc)",
    xray: "X-ray",
    xrayTip:
      "See through every part, so inner parts and the fit between parts show. Off, parts are drawn at their usual opacity.",
    selectColour: "Selection color",
    selectColourTip: "Highlight selected parts on the model. Off, they keep their own paint.",
    hiddenCount: (n: number) => `${n} hidden`,
    hiddenFailed: (n: number) => `${n} of them ${n === 1 ? "fails" : "fail"} a check`,
    showAll: "Show all",
    showAllTip: "Show every hidden part again",
    more: (n: number) => `+${n} more`,
    less: "Show less",
    moreLabel: (pn: string, n: number) => `Show ${n} more changes on ${pn}`,
    lessLabel: (pn: string) => `Show fewer changes on ${pn}`,
    /** A label's button: what it selects and frames, with the part's title and its note when the label shows neither. */
    labelPick: (pn: string, about: readonly string[] = []) => `Select ${[pn, ...about].join(", ")} and frame it`,
    noCompare: "No comparison",
    camera: "Move camera",
    orbit: { left: "Turn left", right: "Turn right", up: "Tilt up", down: "Tilt down" },
    pan: { left: "Pan left", right: "Pan right", up: "Pan up", down: "Pan down" },
    padRows: { turn: "Turn", pan: "Pan", zoom: "Zoom" },
    zoomIn: "Zoom in",
    zoomOut: "Zoom out",
    keys: ". Left-drag turns, right-drag pans, the wheel zooms. Arrow keys turn, Shift and arrows pan, plus and minus zoom, 0 fits. Click selects a part; Shift-click adds it. Escape clears it.",
    legend: "Colors on the model",
    paint: {
      changed: "Changed",
      added: "Added",
      removed: "Removed",
      same: "Unchanged",
      uncompared: "Not compared",
      standIn: "Stand-in",
      fail: "Failed",
      unknown: "Not verified",
      warn: "Warning",
      pass: "All checks passed",
      select: "Selected",
      outlines: "Outline",
      withheld: "Check colors are hidden because the record couldn't be refreshed, so its checks may be out of date.",
      unplaced: (n: number) =>
        `No part is marked passed: ${n} ${n === 1 ? "check" : "checks"} that didn't pass can't be placed on a part of the model. See the Checks tab.`,
      noBaseChecks: "The checks of the compared build didn't load, so its pane has no check colors.",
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
    heading: (from: string, to: string) => `Changes from ${from} to ${to}`,
    /** What changed and where, in one line: the parts, then the changes that belong to no part. */
    summary: (parts: number, other: number, uncompared: number) =>
      [
        `${parts} ${parts === 1 ? "part" : "parts"} changed`,
        `${other} other ${other === 1 ? "change" : "changes"}`,
        ...(uncompared ? [`${uncompared} ${uncompared === 1 ? "part" : "parts"} not compared`] : []),
      ].join(" · "),
    parts: "Parts that changed",
    noChange: (from: string, to: string) => `Nothing changed between ${from} and ${to}.`,
    noBase: (v: string) => `No earlier version has a 3D model, so ${v} has nothing to compare with.`,
    off: (v: string) => `Showing ${v} on its own. Pick a version under Compare with to see what changed.`,
    change: { changed: "Changed", added: "Added", removed: "Removed" },
    uncompared: "Not compared",
    uncomparedNote: "These parts couldn't be compared, so they aren't counted as unchanged.",
    incomplete: "The comparison is incomplete: some parts weren't compared.",
    mm3: (n: number) => `${Number(n.toFixed(1))} mm³`,
    record: "Other changes",
    recordNote:
      "Changes that belong to no single part above, such as requirements, decisions and machine settings. Each line names what changed and in which field.",
    /** What a change of the record is about, for the entity kinds the record has; any other kind is shown as it is. */
    kind: {
      parameter: "Parameter",
      requirement: "Requirement",
      decision: "Decision",
      machine: "Machine",
    } as Record<string, string>,
    inField: (field: string) => `in ${field}`,
    recordOp: { added: "added", removed: "removed", changed: "changed" },
    paramOp: { added: "added", removed: "removed" },
    arrow: "→",
    from: (v: string) => `in ${v}`,
  },

  checks: {
    heading: (v: string) => `Checks on ${v}`,
    notBuilt: (v: string) => `${v} has no kept build, so the record holds no check results for it.`,
    counts: (c: { pass: number; fail: number; warn: number; unknown: number; not_applicable: number }) =>
      [
        `${c.pass} passed`,
        `${c.fail} failed`,
        `${c.warn} warning`,
        `${c.unknown} not verified`,
        `${c.not_applicable} not applicable`,
      ].join(" · "),
    none: (v: string) => `The kept build of ${v} records no check results.`,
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
    statusStale: "Check results are hidden because the record couldn't be refreshed, so no part has a status.",
    statusUnavailable: (why: string) => `The checks didn't load, so no part has a status: ${why}`,
    noBuild: (v: string) => `${v} has no kept build, so no part has a status.`,
  },

  /** The Group by and Sort by choices of the Checks and Parts lists, and the eye of each group. */
  arrange: {
    label: "Arrange the list",
    group: "Group by",
    sort: "Sort by",
    checksGroup: { status: "Status", check: "Check", part: "Part", none: "No grouping" },
    checksSort: { check: "Check", part: "Part", status: "Status" },
    partsGroup: { kind: "Kind", status: "Check status", change: "Change", none: "No grouping" },
    partsSort: { number: "Part number", title: "Title", status: "Check status", change: "Change" },
    results: (n: number) => `${n} ${n === 1 ? "result" : "results"}`,
    parts: (n: number) => `${n} ${n === 1 ? "part" : "parts"}`,
    noPart: "Not about one part",
    noPartTip: "These checks are about a joint, the project or a pair the model can't place.",
    pairNote:
      "A check of a pair of parts is listed under each of the two, so the groups' counts add up to more results than there are.",
    noChange: "No comparison",
    eye: (group: string) => `Show ${group} on the model`,
    hideTip: (group: string, n: number) => `Hide ${n} ${n === 1 ? "part" : "parts"}: ${group}`,
    showTip: (group: string, n: number) => `Show ${n} ${n === 1 ? "part" : "parts"}: ${group}`,
  },

  files: {
    heading: (v: string) => `Files of ${v}`,
    download: (name: string, size: string) => `Download ${name}, ${size}`,
    none: (v: string) => `No files for ${v}.`,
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
    equipment: "Customer equipment",
  },

  /** The parts foldout on the model (partsfold.ts). */
  fold: {
    toggle: "Parts",
    toggleTip: "List every part: select, show or hide each one",
    heading: (n: number) => `Parts · ${n}`,
    close: "Close the parts list",
    bulk: "All parts",
    selectAll: "Select all",
    clear: "Clear selection",
    showAll: "Show all",
    hideAll: "Hide all",
    pickTip: (pn: string) => `Select ${pn}. Shift-click adds it to the selection.`,
    standIn: "Stand-in",
    noGeometry: "Not in the 3D model",
    none: "This version has no parts.",
  },

  layout: {
    /** On a phone the record column is a sheet under the model; this toggle gives it the height of the screen. */
    sheet: "Record at full height",
    sheetTip: "Show the record over the whole screen; press again to bring the model back",
    handle: "Record column width",
    handleTip: "Drag, or use the arrow keys, to resize. Double-click resets.",
  },

  load: {
    record: "The record",
    project: "The project's name",
    flow: "The flow",
    /** A body that failed its contract blanks only the part of the page that reads it. */
    restShown: "The rest of the record still shows.",
    error: (what: string) => `${what} didn't load`,
    retry: "Try again",
  },
  units: { kb: (n: string | number) => `${n} kB`, mb: (n: string | number) => `${n} MB` },
};
