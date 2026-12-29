// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// report/report.pdf of a build, set from the report.json bytes that sys.inputs.report holds (design-v8.7 §10 PDF).
// It imports no package and reads no file, so the compile touches nothing outside this text and its input. Every
// string from the report is set as text, never as markup.

#let report = json(bytes(sys.inputs.report))
#let identity = report.identity
#let unknown = "unknown"

#set document(title: "Build report " + report.version, author: "benchhand", date: none)
#set page(paper: "a4", margin: 18mm, numbering: "1 / 1")
#set text(font: "Libertinus Serif", size: 10pt, lang: "en")
#set table(stroke: 0.4pt, inset: 4pt)
#show table.cell.where(y: 0): set text(weight: "bold")

#let value(entry, key) = entry.at(key, default: "")
#let known(key) = identity.at(key, default: unknown)

= Build report

#table(
  columns: (auto, 1fr),
  [Field], [Value],
  [Product], [#known("title")],
  [Version], [#report.version],
  [Maker], [#known("maker")],
  [Contact], [#known("contact")],
  [Licensor], [#known("licensor")],
)

== Safety

#block[benchhand v1 records no hazards, and no release waits on a safety assessment, so this report reads:
#report.safety.] <safety>

== Bill of materials

// Eleven columns: the authored purchasing fields stand apart from the derived order identity and sourcing.
#[
#set text(size: 7pt)
#table(
  columns: (auto, auto, 1fr, auto, auto, 1fr, auto, auto, auto, 1fr, auto),
  [PN], [Rev], [Title], [Qty], [Supply], [Designation], [Manufacturer], [MPN], [Supplier], [Order identity], [Sourcing],
  ..report.bom
    .map(row => (
      row.pn,
      row.revision,
      row.title,
      str(row.quantity),
      row.supply,
      value(row, "designation"),
      value(row, "manufacturer"),
      value(row, "mpn"),
      value(row, "supplier"),
      value(row, "order_identity"),
      row.sourcing,
    ))
    .flatten(),
)
]

== Customer-furnished equipment (not supplied)

These parts are the customer's. Their ranges are authored and unchecked: every result is as modelled, and no check
runs at either end of a range.

#if report.furnished.len() == 0 [
  None.
] else {
  table(
    columns: (auto, 1fr, auto, auto, auto, auto, 1fr),
    [PN], [Title], [Dimension], [Min], [Max], [Unit], [Basis],
    ..report
      .furnished
      .map(part => if part.ranges.len() == 0 {
        ((part.pn, part.title, "no ranges stated", "", "", "", ""),)
      } else {
        part.ranges.map(r => (part.pn, part.title, r.dimension, str(r.min), str(r.max), r.unit, r.basis))
      })
      .flatten(),
  )
}

== Static analysis

#let solve(s) = {
  if s == none [
    #block[Solve: not assessed: no solver report exists for this load case.] <fea-solve>
  ] else {
    let code = if "code" in s { " " + s.code } else { "" }
    [#block[Solve: #s.status#code] <fea-solve>]
    if "displacement_mm" in s [
      #block[Displacement: #str(s.displacement_mm) mm (#s.label)] <fea-value>
    ]
    if "regional_safety_factor" in s [
      #block[Regional safety factor, outside the zones only, not for the whole part: #str(s.regional_safety_factor) (#s.label)] <fea-value>
    ]
    figure(
      table(
        columns: 5,
        [Level], [Size (mm)], [Nodes], [Max displacement (mm)], [Max von Mises (MPa)],
        ..s
          .levels
          .map(l => (
            str(l.level),
            str(l.size_mm),
            str(l.nodes),
            str(l.max_displacement_mm),
            str(l.max_von_mises_mpa),
          ))
          .flatten(),
      ),
      caption: [Values per mesh level: #s.label],
    )
  }
}

#let check(c) = {
  let reason = if "reason" in c { " (" + c.reason + ")" } else { "" }
  [#block[Check #c.check: #c.status#reason. #c.message] <fea-check>]
}

#if report.analyses.len() == 0 [
  #block[Not assessed: no made part has a load case.] <fea-none>
] else {
  for a in report.analyses {
    heading(level: 3, a.part + " " + a.load_case)
    solve(a.at("solve", default: none))
    if "image" in a [
      #block[Picture: #a.image.path (#a.image.caption.join("; ")). For a person; no check reads it. The file is in the build and in report/index.html, not in this PDF.] <fea-image>
    ]
    check(a.strength)
    check(a.stiffness)
  }
}

== Infill suggestions

#if report.infill.len() == 0 [
  #block[Not assessed: no FDM part has a converged load case that a requirement's limit judges.] <infill-none>
] else {
  for i in report.infill {
    let s = i.suggestion
    [#block[#s.message] <infill-suggestion>]
    for c in s.cases {
      let pct = if "infill_pct" in c { str(c.infill_pct) + " %" } else { "none" }
      [#block[Load case #c.load_case, #c.requirement: solid safety factor #str(c.solid_safety_factor), limit at least #str(c.limit_min), lowest infill #pct (#s.label)] <infill-case>]
    }
  }
}

== Sheet parts

#let mm(v) = if v == none { "undefined" } else { str(v) }

#if report.sheet.len() == 0 [
  #block[None: no made part is sheet metal.] <sheet-none>
] else {
  for p in report.sheet {
    heading(level: 3, p.part)
    if "flat" in p {
      let f = p.flat
      let size = str(f.flat_size_mm.x) + " x " + str(f.flat_size_mm.y) + " mm"
      let files = "cut/" + p.part + ".dxf and cut/" + p.part + ".bends.json"
      [#block[Flat pattern: #size, #str(f.flat_area_mm2) mm², from #str(f.thickness_mm) mm sheet, as #files hold it.] <sheet-flat>]
      [#figure(
        table(
          columns: 8,
          [Bend], [Kind], [Direction], [Angle (deg)], [Inner radius (mm)], [K], [Allowance (mm)], [Deduction (mm)],
          ..f
            .bends
            .map(b => (
              str(b.at("id", default: "")),
              b.kind,
              b.direction,
              str(b.angle),
              str(b.innerRadius),
              str(b.kFactor),
              str(b.bendAllowance),
              mm(b.at("bendDeduction", default: none)),
            ))
            .flatten(),
        ),
        caption: [The bend table of #p.part, as #("cut/" + p.part + ".bends.json") holds it],
      ) <sheet-bends>]
    } else [
      #block[Flat pattern: none, because sheet.unfold is not a pass.] <sheet-flat>
    ]
    if "k" in p [
      #block[K: #p.k.k, convention #p.k.convention, source #p.k.source. Row: #p.k.row.] <sheet-k>
    ]
    if "order" in p {
      let o = p.order
      let order = o.order.map(str).join(", ")
      let unchecked = if o.unchecked.len() == 0 { "none" } else { o.unchecked.map(str).join(", ") }
      [#block[Proposed bend order: #order (#str(o.nodes) nodes), bends left unchecked: #unchecked. It is a proposal, never a pass: the model flatmat searches with leaves out #o.leaves_out.join(", ").] <sheet-order>]
    }
    for c in p.checks {
      let r = c.result
      let reason = if "reason" in r { " (" + r.reason + ")" } else { "" }
      [#block[Check #r.check: #r.status#reason. #r.message Release: #c.release.] <sheet-check>]
    }
  }
}

== Motion sweeps

#if report.sweeps.len() == 0 [
  #block[Not assessed: the record has no joint to sweep.] <sweep-none>
] else {
  for w in report.sweeps {
    let c = w.result
    let reason = if "reason" in c { " (" + c.reason + ")" } else { "" }
    let travel = if "measured" in c { " Travel: " + str(c.measured.value) + " " + c.measured.unit + "." } else { "" }
    [#block[Sweep #c.subject: #c.status#reason. #c.message#travel] <sweep-check>]
  }
}

== FreeCAD document

#if "document" in report {
  let c = report.document
  let reason = if "reason" in c { " (" + c.reason + ")" } else { "" }
  [#block[Document #c.subject: #c.status#reason. #c.message] <document-check>]
} else [
  #block[Not assessed: this build made no FreeCAD document.] <document-none>
]

== Assembly steps

#if report.steps.len() == 0 [
  #block[None: the project has no assembly operations.] <steps-none>
] else {
  let vec(v) = "[" + v.map(str).join(", ") + "]"
  let number = 0
  for s in report.steps {
    number += 1
    let into = if "into" in s { " into " + s.into } else { "" }
    let face = if "interface" in s { " at " + s.interface } else { "" }
    let way = if "direction" in s { " along " + vec(s.direction) } else { "" }
    let sub = if "sub_build" in s { " (sub-build " + s.sub_build + ")" } else { "" }
    [#block[Step #str(number), #s.id: #s.kind #s.part#into#face#way#sub.] <step>]
    if "tool_reach" in s {
      let why = if "reason" in s.tool_reach { " (" + s.tool_reach.reason + ")" } else { "" }
      [#block(inset: (left: 1em))[Tool reach: #s.tool_reach.status#why] <step-reach>]
    }
    for line in s.at("instructions", default: ()) {
      [#block(inset: (left: 1em))[#line] <step-instruction>]
    }
  }
}
