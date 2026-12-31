---
title: A prototype project
description: benchhand 0.3.0 doesn't open a project in the prototype's layout. Start a new project instead.
sidebar:
  order: 1
---

benchhand 0.3.0 opens a project folder that holds `benchhand.toml`.
The prototype kept its record under `design/` and its versions under `.benchhand/sealed/`.
benchhand refuses a folder that holds either, with the finding `project.old_layout`.
It writes nothing in that folder, so the prototype's files stay as they were.

No importer ships.
To go on with a prototype design, start a new project in another folder and describe the design again.
Keep the prototype folder for as long as you need it, and open it with the release that wrote it.
