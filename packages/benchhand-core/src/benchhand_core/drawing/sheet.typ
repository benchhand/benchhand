// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A part sheet's PDF, set from sheet.json (design-v8.7 §10 Part sheets, Paint). The sheet's text is the one input,
// sys.inputs.sheet. This paints it and nothing else: each view's SVG, then each item at its sheet position in
// millimetres, from the sheet's top-left corner with y down. The layout and the checks happened before, in the kernel
// provider. It imports no package and reads no file, so the compile touches nothing outside this text and its input.
// The label <text-sizes> reports Typst's own measure of every text, in the order of the items, for the cross-check.
// The label <image-sizes> does the same for each view's image. A drawing of several sheets (sheet.sheets) paints each
// further sheet on a page of its own, after sheet 1, and the labels measure every sheet's, in that order.

#let sheet = json(bytes(sys.inputs.sheet))
#let mm(v) = v * 1mm
#let pt(p) = (mm(p.at(0)), mm(p.at(1)))
#let field(key) = sheet.fields.find(f => f.key == key)
#let issued = if field("date_of_issue") == none { "" } else { field("date_of_issue").value }
#let title = if field("title") == none { sheet.pn } else { sheet.pn + " " + field("title").value }

#set document(
  title: title,
  author: "benchhand",
  date: if issued.matches(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}$")).len() == 1 {
    let parts = issued.split("-").map(int)
    datetime(year: parts.at(0), month: parts.at(1), day: parts.at(2))
  } else { none },
)
#set page(width: mm(sheet.page.width_mm), height: mm(sheet.page.height_mm), margin: 0mm)
#set text(font: sheet.font, fallback: false, lang: "en", top-edge: "ascender", bottom-edge: "descender")
#pdf.attach(
  "sheet.json",
  bytes(sys.inputs.sheet),
  relationship: "data",
  mime-type: "application/json",
  description: "The painted list and the title block fields of this sheet",
)

// ISO 128-2 line types at the narrow width: 02 dashed (12d dash, 3d gap) and 04 long-dashed dotted
#let dashes = (dashed: (3mm, 0.75mm), chain: (6mm, 0.75mm, 0.125mm, 0.75mm))
#let stroke(it) = (
  thickness: mm(it.width_mm),
  cap: "butt",
  dash: if it.at("dash", default: none) == none { none } else { dashes.at(it.dash) },
)
#let view-image(view) = image(
  bytes(view.svg),
  format: "svg",
  width: mm(view.box.x1 - view.box.x0),
  alt: view.id + " view of " + sheet.pn,
)
#let text-body(it) = text(size: mm(it.size_mm), it.text)
#let pages = (sheet,) + sheet.at("sheets", default: ())

#let paint-item(it) = {
  if it.kind == "line" {
    place(line(start: pt(it.a), end: pt(it.b), stroke: stroke(it)))
  } else if it.kind == "polygon" {
    place(polygon(
      fill: if it.filled { black } else { none },
      stroke: if it.filled { none } else { stroke(it) },
      ..it.points.map(pt),
    ))
  } else if it.kind == "circle" {
    place(dx: mm(it.centre.at(0) - it.radius_mm), dy: mm(it.centre.at(1) - it.radius_mm), circle(
      radius: mm(it.radius_mm),
      stroke: stroke(it),
    ))
  } else if it.kind == "rect" {
    place(dx: mm(it.box.x0), dy: mm(it.box.y0), rect(
      width: mm(it.box.x1 - it.box.x0),
      height: mm(it.box.y1 - it.box.y0),
      stroke: stroke(it),
    ))
  } else if it.kind == "text" {
    let body = text-body(it)
    place(dx: mm(it.box.x0), dy: mm(it.box.y0), if it.rotated { rotate(-90deg, reflow: true, body) } else { body })
  }
}

#for (index, one) in pages.enumerate() {
  if index > 0 { pagebreak() }
  for view in one.views {
    place(dx: mm(view.box.x0), dy: mm(view.box.y0), view-image(view))
  }
  for it in one.items { paint-item(it) }
}

#context [#metadata(pages.map(one => one.items).flatten().filter(it => it.kind == "text").map(it => {
  let size = measure(text-body(it))
  (size.width.mm(), size.height.mm())
})) <text-sizes>]

#context [#metadata(pages.map(one => one.views).flatten().map(view => {
  let size = measure(view-image(view))
  (size.width.mm(), size.height.mm())
})) <image-sizes>]
