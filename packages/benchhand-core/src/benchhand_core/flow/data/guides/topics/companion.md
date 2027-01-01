<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Companion

Goal: Show the user a saved version in the viewer, and keep the page and the record in step.

## Show a version

- `serve.start` starts the viewer and returns the URL to give the user. `serve.status` says whether it runs and where, and `serve.stop` stops it: tell the user first that the URL is going away.
- The viewer reads saved versions, never the folder. Save a version with `version.save` before the user should see a change, and ask first, because a save publishes a tag that stays.
- Its Design page shows the record of a saved version, with each exploration round's concepts and sketches side by side. Use it at the concept stage to let the user compare the variants.
- Its 3D view shows a version that has a kept build. Build the saved version with `model.build` and follow the job to its end before you tell the user to look.

## After the user looks

What the user says about a version is an answer: record a choice with `record.write_decision` or `record.approve_decision`, as the stage guide asks. Never take a view of the page as the user's approval.
