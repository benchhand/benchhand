<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Requirements

Goal: Write each requirement so that a check can judge it, and bind every requirement a check measures to that check, so the release credits it without a waiver.

## Bind a requirement to a check

A requirement in `requirements.toml` is measured only when it names what is measured and which check measures it:

- `quantity`: what a check measures, such as `mass`.
- `limit`: the bound, with `min`, `max` or both, and a unit of the quantity's dimension.
- `verified_by`: the `{ check, subject }` pairs that measure it. The subject is the thing the check ran on, in the form the check takes.

These checks measure a quantity, on the subject shown, within the scope given:

{{checks}}

Bind a requirement only to a check that covers what it is about and its criterion: the assembled product's mass is no part's `mass_target`, and fitting a plate is no `fdm.fits_build_volume`. A requirement that no check covers is measured by no check. At the release its `requirements_met` pair needs the user's waiver, so tell the user when you write one.

## What the save says

The save's reply holds the note `requirement.unbound`, an `info` finding, when a requirement has no `verified_by` but its `quantity` or its text names a quantity that a check above measures. It names the candidate checks, each with its subject and scope. Bind it only when its scope covers the requirement, else tell the user why no check does, or propose a measure, which benchhand can't add yet. Never change `quantity` only to quiet the note, which changes no check's status.

The save's `references` check judges each binding:

- `requirement.check_mismatch` fails when a check in `verified_by` doesn't measure the requirement's `quantity`.
- `requirement.no_limit` warns when a scalar quantity has no `limit`, and `requirement.unit_mismatch` fails when the limit's unit has another dimension.

No check measures some requirements, such as a shelf's thickness or a drop from 50 cm. Tell the user that such a requirement stays unmeasured, and never bind it to a check that measures something else.

## Example

```toml https://benchhand.dev/contracts/project/requirements.schema.json
```
