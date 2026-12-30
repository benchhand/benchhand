// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// What the Design page shows of an exploration (bead bhn-bn3w.9.30, M6.10d), worked out from the bodies of
// serve/explorations and serve/exploration, and nothing the server doesn't say. A round's file gives the concepts, and
// serve gives each one's fate, total and sketch, in the same order: the two are joined here by position and checked by
// id, since a pair that disagrees is a body the page can't read, never a guess. A concept's fate is shown only when the
// round's `fate_shown` says so: while the decision is proposed, the round's own status for a concept (a recommendation,
// a drop) is not the user's, so no word of it, its reason included, reaches the page.

import { ShapeError } from "./adapter/parse";
import type { ServeConcept, ServeExploration, ServeRound } from "./adapter/contract";

/** How a round left a concept, as shown: a file's status, or a `recommended` choice the user's decision turned down. */
export type Fate = "open" | "carried" | "dropped" | "merged" | "chosen" | "recommended";

/** A concept's score: its weighted total, or the criteria it lacks a score for, or none when the round has no criteria. */
export type Score =
  { kind: "total"; percent: number } | { kind: "incomplete"; scored: number; of: number } | { kind: "none" };

export interface Mark {
  id: string;
  label: string;
  weight: number;
  /** The concept's score, or null when it has none for this criterion: never read as 0. */
  score: number | null;
}

export interface ConceptView {
  id: string;
  label: string;
  summary: string | null;
  /** The sketch's URL on the record server, as serve gave it; null when serve serves no such file. */
  sketch: string | null;
  /** Null while the round's fates are not shown. */
  fate: Fate | null;
  /** Why the concept ended as it did: only with a fate that is shown. */
  reason: string | null;
  /** The label of the concept this one merged into, with a fate of `merged`. */
  into: string | null;
  score: Score;
  marks: Mark[];
}

export interface RoundView {
  number: number;
  title: string;
  date: string;
  summary: string | null;
  /** The decision the round feeds, with the status it reads as; the status is null when it names none the tree holds. */
  decision: { id: string; status: "proposed" | "accepted" | "rejected" | null } | null;
  fateShown: boolean;
  concepts: ConceptView[];
}

export interface ExplorationView {
  id: string;
  title: string;
  question: string | null;
  scale: number;
  rounds: RoundView[];
}

function fateOf(round: ServeRound, file: string, served: ServeConcept): Fate | null {
  // The fates are the user's only while the decision is accepted or rejected, and a choice only while it is accepted.
  // A body that says otherwise can't be read as either, so it is an error and never a fate shown.
  const decided = round.decision_status === "accepted" || round.decision_status === "rejected";
  if (round.fate_shown !== decided)
    throw new ShapeError(
      `${round.path}: fates ${round.fate_shown ? "shown" : "hidden"} under a ${round.decision_status} decision`,
    );
  if (served.fate === "chosen" && round.decision_status !== "accepted")
    throw new ShapeError(`${round.path}: ${served.id} is chosen under a ${round.decision_status} decision`);
  if (!round.fate_shown) return null;
  if (served.fate !== null) return served.fate;
  // Shown, yet none: the round file says chosen and the decision was rejected, a recommendation and no choice.
  return file === "chosen" ? "recommended" : null;
}

function scoreOf(served: ServeConcept): Score {
  const { percent, scored, of } = served.total;
  if (percent !== null) return { kind: "total", percent };
  return of > 0 ? { kind: "incomplete", scored, of } : { kind: "none" };
}

function conceptView(round: ServeRound, at: number): ConceptView {
  const file = round.round.concepts[at];
  const served = round.concepts[at];
  if (!file || !served || file.id !== served.id)
    throw new ShapeError(`${round.path}: concept ${at + 1} is ${file?.id} in the file and ${served?.id} in the body`);
  const fate = fateOf(round, file.status, served);
  const labelOf = (id: string): string => round.round.concepts.find((c) => c.id === id)?.label ?? id;
  return {
    id: file.id,
    label: file.label,
    summary: file.summary ?? null,
    sketch: served.sketch?.url ?? null,
    fate,
    reason: fate === null ? null : (file.reason ?? null),
    into: fate === "merged" && file.into ? labelOf(file.into) : null,
    score: scoreOf(served),
    marks: (round.round.criteria ?? []).map((c) => ({
      id: c.id,
      label: c.label,
      weight: c.weight,
      // An own key only: `constructor` is a valid criterion id, and an object's inherited one is no score.
      score: file.scores && Object.hasOwn(file.scores, c.id) ? (file.scores[c.id] ?? null) : null,
    })),
  };
}

function roundView(round: ServeRound): RoundView {
  if (round.concepts.length !== round.round.concepts.length)
    throw new ShapeError(`${round.path}: ${round.concepts.length} concepts served for ${round.round.concepts.length}`);
  const id = round.round.decision;
  return {
    number: round.round.round,
    title: round.round.title,
    date: round.round.date,
    summary: round.round.summary ?? null,
    decision: id ? { id, status: round.decision_status } : null,
    fateShown: round.fate_shown,
    concepts: round.concepts.map((_, at) => conceptView(round, at)),
  };
}

/** The exploration as the page shows it, its rounds in the order they were held. A body whose rounds don't number
 * 1 upward, or whose count disagrees with the entry's, is an error. */
export function explorationView(body: ServeExploration): ExplorationView {
  const { exploration, rounds } = body;
  if (exploration.rounds !== rounds.length)
    throw new ShapeError(`${exploration.id}: ${exploration.rounds} rounds counted, ${rounds.length} served`);
  rounds.forEach((r, at) => {
    if (r.round.round !== at + 1)
      throw new ShapeError(`${exploration.id}: round ${at + 1} is numbered ${r.round.round}`);
    // The file's name carries a number too, and the two must agree: a file renamed and not edited is no round of that number.
    const named = /\/round-(\d+)\.toml$/.exec(r.path)?.[1];
    if (named === undefined || Number(named) !== r.round.round)
      throw new ShapeError(`${exploration.id}: ${r.path} declares round ${r.round.round}`);
  });
  return {
    id: exploration.id,
    title: exploration.file.title,
    question: exploration.file.question ?? null,
    scale: exploration.file.scale ?? 5,
    rounds: rounds.map(roundView),
  };
}
