// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The sheet painter. It paints sheet.json and nothing else: the view SVGs, then each primitive at its sheet
// position in millimetres. The layout and the checks happen before it runs (drawing_layer/render.py). The label
// <text-sizes> reports Typst's own measure of every text, which render.py compares with the boxes it checked.

#let sheet = json("sheet.json")
#let mm(v) = v * 1mm
#let pt(p) = (mm(p.at(0)), mm(p.at(1)))

#set document(
  title: sheet.title,
  date: datetime(year: sheet.date.at(0), month: sheet.date.at(1), day: sheet.date.at(2)),
)
#set page(width: mm(sheet.page.width), height: mm(sheet.page.height), margin: 0mm)
#set text(font: sheet.font, fallback: false, lang: "en", top-edge: "ascender", bottom-edge: "descender")
#pdf.attach(
  "sheet.json",
  relationship: "data",
  mime-type: "application/json",
  description: "The painted list and the title block fields of this sheet",
)

// ISO 128-2 line types at the narrow width: 02 dashed (12d dash, 3d gap) and 04 long-dashed dotted
#let dashes = (dashed: (3mm, 0.75mm), chain: (6mm, 0.75mm, 0.125mm, 0.75mm))
#let stroke(it) = (
  thickness: mm(it.w),
  cap: "butt",
  dash: if it.at("dash", default: none) == none { none } else { dashes.at(it.dash) },
)

#for view in sheet.images {
  place(dx: mm(view.x), dy: mm(view.y), image(view.path, width: mm(view.width), alt: view.alt))
}

#for it in sheet.items {
  if it.k == "line" {
    place(line(start: pt(it.a), end: pt(it.b), stroke: stroke(it)))
  } else if it.k == "poly" {
    place(polygon(
      fill: if it.fill { black } else { none },
      stroke: if it.fill { none } else { stroke(it) },
      ..it.pts.map(pt),
    ))
  } else if it.k == "circle" {
    place(dx: mm(it.c.at(0) - it.r), dy: mm(it.c.at(1) - it.r), circle(radius: mm(it.r), stroke: stroke(it)))
  } else if it.k == "rect" {
    place(dx: mm(it.x), dy: mm(it.y), rect(width: mm(it.wd), height: mm(it.ht), stroke: stroke(it)))
  } else if it.k == "text" {
    let body = text(size: mm(it.size), it.text)
    place(dx: mm(it.x), dy: mm(it.y), if it.rot { rotate(-90deg, reflow: true, body) } else { body })
  }
}

#context [#metadata(sheet.items.filter(it => it.k == "text").map(it => {
  let size = measure(text(size: mm(it.size), it.text))
  (size.width.mm(), size.height.mm())
})) <text-sizes>]
