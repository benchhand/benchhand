# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Results computed from a candidate's material profile (spec 013 FR-015; IR-069; RULE-34). A criterion on a
material property is judged against the profile's recorded values, under the route's material form, the use case's
operating temperature and, for a production or safety-critical service, a design allowable:

- a typical value never passes a stress criterion of a production service, and family guidance never passes any;
- when the use case's service class does not say whether a design allowable is needed (no class, or a refused
  service-class table), no value passes or fails a stress criterion, an allowable included: the result is unknown;
- a value tested at another temperature than the operating one is never used for it, and a property that depends
  on the operating temperature is unknown while the use case states none;
- a value passes a criterion only under the test conditions the criterion states (a conditioning, a test
  temperature, an elongation's gauge), and an elongation that states no gauge is unknown; a stated condition
  the code cannot match to the value makes the result unknown, and a stated test temperature is checked as well
  as the operating temperature, never in its place;
- every recorded variant (conditioning, orientation) of the property must resolve and pass for a pass; one
  resolved variant that fails fails the criterion whatever the others are, and otherwise one that does not
  resolve, whose value is unknown or that straddles the limit leaves the result unknown.

A property whose every recorded value is an explicit unknown is recorded: its result is unknown. Whatever the
profile does not state stays unknown. The bound itself is `bounds.verdict`."""

from __future__ import annotations

import re
from dataclasses import dataclass

from benchhand_contracts.models.common import quantity_schema
from benchhand_contracts.models.record import (
    common_schema,
    product_schema,
)
from benchhand_contracts.models.record import (
    manufacturing_materials_schema as materials_schema,
)

from benchhand_core.record.evidence.scope import shipped
from benchhand_core.record.selection.rules.bounds import verdict
from benchhand_core.record.selection.rules.constraints import shaping_kind
from benchhand_core.record.selection.rules.context import Context, MaterialProfile, PartView
from benchhand_core.record.selection.rules.identity import Quantity, covers, criterion_text, show
from benchhand_core.record.selection.rules.results import Outcome

# Material property name -> the dimensions its value may have (the prototype's MATERIAL_PROPERTIES, which the
# materials contract names as the list of property names).
MATERIAL_PROPERTIES: dict[str, tuple[str, ...]] = {
    "density": ("mass_density",),
    "youngs_modulus": ("stress",),
    "flexural_modulus": ("stress",),
    "shear_modulus": ("stress",),
    "creep_modulus": ("stress",),
    "poisson_ratio": ("ratio",),
    "fu_fy_ratio": ("ratio",),
    "yield_strength": ("stress",),
    "tensile_strength": ("stress",),
    "flexural_strength": ("stress",),
    "compressive_strength": ("stress",),
    "shear_strength": ("stress",),
    "interlayer_strength": ("stress",),
    "fatigue_strength": ("stress",),
    "elongation_at_yield": ("ratio",),
    "elongation_at_break": ("ratio",),
    "impact_strength_charpy_notched": ("energy_per_area",),
    "impact_strength_charpy_unnotched": ("energy_per_area",),
    "impact_strength_izod_notched": ("energy_per_area", "energy_per_length"),
    "hardness_shore_d": ("ratio",),
    "hardness_rockwell": ("ratio",),
    "hardness_brinell": ("ratio",),
    "coefficient_of_friction": ("ratio",),
    "thermal_expansion": ("thermal_expansion",),
    "thermal_conductivity": ("thermal_conductivity",),
    "heat_deflection_temperature": ("temperature",),
    "vicat_softening_temperature": ("temperature",),
    "glass_transition_temperature": ("temperature",),
    "melting_temperature": ("temperature",),
    "max_service_temperature": ("temperature",),
    "water_absorption": ("ratio",),
    "moisture_absorption_equilibrium": ("ratio",),
    "shrinkage": ("ratio",),
    "light_transmission": ("ratio",),
    "haze": ("ratio",),
    "refractive_index": ("ratio",),
}
# Mechanical properties change with temperature, so they resolve only at the operating temperature when it is
# known. Temperatures themselves (heat deflection, glass transition) do not. The fu/fy ratio and the elongations
# are tested at a temperature too (selection.py:81 at reference_commit 412b5d9).
TEMPERATURE_QUALIFIED = frozenset(
    name
    for name, dimensions in MATERIAL_PROPERTIES.items()
    if {"stress", "energy_per_area", "energy_per_length"} & set(dimensions)
) | {"fu_fy_ratio", "elongation_at_yield", "elongation_at_break"}
# The material form whose properties describe a part shaped by a route kind; other kinds take stock.
FORM_OF_KIND = {
    "fdm": materials_schema.Form.printed,
    "resin": materials_schema.Form.printed,
    "casting": materials_schema.Form.cast,
    "moulding": materials_schema.Form.moulded,
}
Property = materials_schema.Property
GAUGED_PROPERTY = "elongation_at_break"
# A test temperature, as a whole token of a criterion's test-conditions text: `23 deg_C` or `15..35 deg_C`.
TEMPERATURE_TOKEN = re.compile(r"(-?\d+(?:\.\d+)?)(?:\s*\.\.\s*(-?\d+(?:\.\d+)?))?\s*(?:deg_c|°c)")
# The tokens of that text that name a conditioning, and those that name an elongation gauge.
CONDITIONING_WORDS = {
    "dry": materials_schema.Conditioning.dry,
    "wet": materials_schema.Conditioning.conditioned,
    "conditioned": materials_schema.Conditioning.conditioned,
    "saturated": materials_schema.Conditioning.conditioned,
    "as_received": materials_schema.Conditioning.as_received,
    "as received": materials_schema.Conditioning.as_received,
}
GAUGE_WORDS = {g.value.casefold(): g for g in materials_schema.Gauge if g is not materials_schema.Gauge.other}


@dataclass(frozen=True)
class Terms:
    """What a property must be resolved under: the form the route gives the part; the operating temperature when
    the property depends on it, and whether the use case leaves it unknown; the test temperature the criterion
    states, which a value must cover as well, never instead; whether a design allowable is needed (None: the
    policy is unresolved, the use case's service class does not say); and the other test conditions the criterion
    states, with the words of them that cannot be matched."""

    form: materials_schema.Form | None
    operating: Quantity | None
    temperature_unknown: bool
    tested: Quantity | None
    allowable: bool | None
    conditioning: frozenset[materials_schema.Conditioning] = frozenset()
    gauges: frozenset[materials_schema.Gauge] = frozenset()
    gauge_required: bool = False
    unmatched: tuple[str, ...] = ()


@dataclass(frozen=True)
class Stated:
    """The test conditions a criterion's text states: conditioning, elongation gauge, test temperature, and the
    tokens that name none of them."""

    conditioning: frozenset[materials_schema.Conditioning]
    gauges: frozenset[materials_schema.Gauge]
    temperature: Quantity | None
    unmatched: tuple[str, ...]


@dataclass(frozen=True)
class Resolved:
    """The values a property resolves to under `Terms`, one per relevant variant; the reasons the others are not
    used; and whether every relevant variant resolved."""

    found: list[Property]
    reasons: list[str]
    complete: bool = False


@dataclass(frozen=True)
class Computed:
    """One criterion's result from the profile: its outcome and reasons, and the value it rests on."""

    outcome: Outcome
    reason: str
    value: Quantity | None = None
    uncertainty: str | None = None
    source: common_schema.Source | None = None


def needs_allowable(use_case: product_schema.UseCase) -> bool | None:
    """Whether a release of the use case's service class needs design allowables for stress properties: the
    service-class table (spec 007, FR-033) gives a class that resolves every obligation and permits no unvalidated
    trial. None when that is not known: the use case states no class, or the table gives no policy for it (a
    refused table)."""
    service = use_case.service_class
    if isinstance(service, common_schema.FactUnknown):
        return None
    policy = shipped().policy(service.value.value)
    if policy is None:
        return None
    return policy.families == "all" and not policy.trial


def _temperature(token: str) -> Quantity | None:
    """The test temperature a whole token states, or None when the token is not one (an interval that runs
    backwards included)."""
    match = TEMPERATURE_TOKEN.fullmatch(token)
    if match is None:
        return None
    lower, upper = match.group(1), match.group(2)
    unit = quantity_schema.Units.deg_c
    if upper is None:
        return quantity_schema.Quantity(value=float(lower), units=unit)
    if float(upper) < float(lower):
        return None
    return quantity_schema.Quantity4(lower=float(lower), upper=float(upper), units=unit)


def _sentence_end(token: str) -> str:
    """The token without one sentence-ending full stop, when something is left: `wet.` is `wet`, while `.` and
    `...` stay as they are and so match nothing."""
    if token.endswith(".") and len(token) > 1 and not token.endswith(".."):
        return token[:-1]
    return token


def _temperatures(tokens: list[str]) -> tuple[list[tuple[str, Quantity]], list[str]]:
    """The tokens that state a test temperature, each with it, and the tokens that name nothing the criterion
    states. A second temperature is no more one the code can credit than a token that names none."""
    temperatures = [(token, _temperature(token)) for token in tokens]
    stated = [(token, found) for token, found in temperatures if found is not None]
    unmatched = [
        token
        for token, found in temperatures
        if found is None and token not in CONDITIONING_WORDS and token not in GAUGE_WORDS
    ]
    if len(stated) > 1:
        unmatched += [token for token, _ in stated]
    return stated, unmatched


def _vocabulary[T](tokens: list[str], words: dict[str, T]) -> tuple[frozenset[T], list[str]]:
    """What the tokens that are words of ``words`` name, and those tokens."""
    named = [token for token in tokens if token in words]
    return frozenset(words[token] for token in named), named


def stated_conditions(criterion: common_schema.Criterion) -> Stated:
    """The conditioning, the test temperature and the elongation gauge the criterion's test-conditions text
    names, such as `wet, 23 deg_C, A50mm`. The text splits into comma- or semicolon-separated tokens (case and
    spacing normalised, one sentence-ending full stop dropped), each matched whole. A nonblank token that names
    none of them, a second test temperature, or a second distinct conditioning or gauge is kept in `unmatched`: a
    condition the code cannot match is one it cannot credit."""
    text = (criterion.conditions or "").casefold()
    tokens = [_sentence_end(" ".join(t.split())) for t in re.split(r"[,;]", text)]
    tokens = [token for token in tokens if token]
    stated, unmatched = _temperatures(tokens)
    conditioning, conditioning_tokens = _vocabulary(tokens, CONDITIONING_WORDS)
    gauges, gauge_tokens = _vocabulary(tokens, GAUGE_WORDS)
    if len(conditioning) > 1:
        unmatched += conditioning_tokens
    if len(gauges) > 1:
        unmatched += gauge_tokens
    return Stated(
        conditioning=conditioning,
        gauges=gauges,
        temperature=stated[0][1] if len(stated) == 1 else None,
        unmatched=tuple(unmatched),
    )


def terms(ctx: Context, view: PartView, criterion: common_schema.Criterion) -> Terms:
    """The conditions the criterion's property of the candidate part resolves under."""
    name = criterion.property
    use_case = ctx.record.product.use_case
    stated = use_case.environment.temperature
    operating = stated.value if isinstance(stated, common_schema.QuantityFact2) else None
    qualified = name in TEMPERATURE_QUALIFIED
    conditions = stated_conditions(criterion)
    return Terms(
        form=FORM_OF_KIND.get(shaping_kind(view) or ""),
        operating=operating if qualified else None,
        temperature_unknown=qualified and operating is None,
        tested=conditions.temperature,
        allowable=needs_allowable(use_case) if "stress" in MATERIAL_PROPERTIES[name] else False,
        conditioning=conditions.conditioning,
        gauges=conditions.gauges,
        gauge_required=name == GAUGED_PROPERTY,
        unmatched=conditions.unmatched,
    )


def _orientation(prop: Property) -> str | None:
    stated = prop.conditions.orientation
    return (
        " ".join(str(stated.value).split()).casefold()
        if isinstance(stated, common_schema.TextFact2)
        else None
    )


def _temperature_gap(prop: Property, wanted: Terms) -> str | None:
    """Why the value's test temperature covers neither the operating temperature nor the criterion's stated one:
    it must cover each that is known."""
    tested = prop.conditions.temperature
    was = show(tested.value) if isinstance(tested, common_schema.QuantityFact2) else "an unstated temperature"
    for asked in (wanted.operating, wanted.tested):
        if asked is None:
            continue
        if not isinstance(tested, common_schema.QuantityFact2) or not covers(tested.value, asked):
            return f"tested at {was}, {show(asked)} requested"
    return None


def _conditions_gap(prop: Property, wanted: Terms) -> str | None:
    """Why the value's test conditions are not those the criterion states: conditioning, a named gauge, which the
    value must record whatever the property, and for an elongation a gauge, which a value must always state."""
    conditions = prop.conditions
    if wanted.conditioning and conditions.conditioning not in wanted.conditioning:
        asked = " or ".join(sorted(c.value for c in wanted.conditioning))
        return f"tested {conditions.conditioning.value}, {asked} requested"
    gauge = conditions.gauge
    if wanted.gauges and gauge not in wanted.gauges:
        asked = " or ".join(sorted(g.value for g in wanted.gauges))
        was = f"gauge {gauge.value} is" if gauge else "no gauge is"
        return f"{was} recorded, {asked} requested"
    if wanted.gauge_required and gauge is None:
        return "no gauge is recorded, so the elongation cannot be compared with a threshold"
    return None


def _mismatch(prop: Property, wanted: Terms, *, allowable: bool) -> str | None:
    """Why a recorded value is not the one that is asked for, or None when it is."""
    if not isinstance(prop.value, common_schema.QuantityFact2):
        return "the recorded value is not known"
    gaps = [_temperature_gap(prop, wanted), _conditions_gap(prop, wanted)]
    if allowable and prop.value.basis is not common_schema.Basis.allowable:
        gaps.append("a typical or estimated value, an allowable requested")
    return "; ".join(gap for gap in gaps if gap) or None


def _variants(profile: MaterialProfile, name: str) -> list[list[Property]]:
    """The values of `name`, grouped by the conditioning, orientation and gauge they were tested in."""
    groups: dict[tuple[str, str | None, str | None], list[Property]] = {}
    for prop in profile.properties:
        if prop.name == name:
            gauge = prop.conditions.gauge
            key = (prop.conditions.conditioning.value, _orientation(prop), gauge.value if gauge else None)
            groups.setdefault(key, []).append(prop)
    return list(groups.values())


def _relevant(variant: list[Property], wanted: Terms) -> bool:
    """Whether the variant can be the one the criterion asks for. A variant tested in another stated conditioning
    or on another stated gauge is not; one that states neither is, and must then resolve."""
    conditions = variant[0].conditions
    other_conditioning = (
        bool(wanted.conditioning)
        and conditions.conditioning is not materials_schema.Conditioning.unknown
        and conditions.conditioning not in wanted.conditioning
    )
    other_gauge = (
        bool(wanted.gauges) and conditions.gauge is not None and conditions.gauge not in wanted.gauges
    )
    return not (other_conditioning or other_gauge)


def _pick(variant: list[Property], wanted: Terms, *, allowable: bool) -> tuple[Property | None, str | None]:
    """The one value of a variant that matches `wanted`; none, with the reasons, when none matches or matching
    values differ."""
    reasons = [_mismatch(prop, wanted, allowable=allowable) for prop in variant]
    matching = [prop for prop, reason in zip(variant, reasons, strict=True) if reason is None]
    if not matching:
        return None, "; ".join(reason for reason in reasons if reason)
    if any(prop.value != matching[0].value for prop in matching):
        return None, f"{len(matching)} {matching[0].name} values match with different values"
    return matching[0], None


def _resolve(profile: MaterialProfile, name: str, wanted: Terms, *, allowable: bool) -> Resolved:
    """Each relevant variant's value under `wanted`, and why the others are not used. A profile of another form,
    and for an allowable a family or typical-only profile, resolves nothing."""
    if wanted.form is not None and profile.form is not wanted.form:
        return Resolved(
            [],
            [f"{profile.id} is {profile.form.value} material; {wanted.form.value} properties were requested"],
        )
    if allowable and (profile.level is materials_schema.Level.family or profile.typical_not_allowable):
        guidance = (
            "family guidance" if profile.level is materials_schema.Level.family else "typical_not_allowable"
        )
        return Resolved([], [f"{profile.id} is {guidance}: it holds no design allowables"])
    recorded = _variants(profile, name)
    if not recorded:
        return Resolved([], [f"{profile.id} records no known {name}"])
    variants = [variant for variant in recorded if _relevant(variant, wanted)]
    if not variants:
        return Resolved(
            [], [f"{profile.id} records no {name} tested under the criterion's stated conditions"]
        )
    found: list[Property] = []
    reasons: list[str] = []
    for variant in variants:
        prop, why = _pick(variant, wanted, allowable=allowable)
        if prop is not None:
            found.append(prop)
        elif why:
            reasons.append(why)
    return Resolved(found, reasons, complete=not reasons)


PropertyJudgement = tuple[Outcome, list[Property], list[str]]


def _aggregate(resolved: Resolved, criterion: common_schema.Criterion) -> PropertyJudgement:
    """The one rule over a property's variants: any resolved variant that fails fails the criterion, and the
    failing values are its evidence; a pass needs every variant resolved and passing; anything else is unknown,
    with the bound's own reasons and those of the variants that did not resolve."""
    judged = [
        (prop, *verdict(prop.value.value, criterion))
        for prop in resolved.found
        if isinstance(prop.value, common_schema.QuantityFact2)
    ]
    failing = [(prop, text) for prop, outcome, text in judged if outcome is Outcome.fail]
    if failing:
        return Outcome.fail, [prop for prop, _ in failing], [text for _, text in failing]
    texts = [text for _, _, text in judged]
    if judged and resolved.complete and all(outcome is Outcome.pass_ for _, outcome, _ in judged):
        return Outcome.pass_, resolved.found, texts
    return Outcome.unknown, resolved.found, [*texts, *resolved.reasons]


def _typical(
    profile: MaterialProfile, criterion: common_schema.Criterion, wanted: Terms, why: list[str]
) -> PropertyJudgement:
    """A design allowable is needed and the profile has none: its typical values, under the same rule as any
    variants, can only fail it."""
    outcome, found, texts = _aggregate(
        _resolve(profile, criterion.property, wanted, allowable=False), criterion
    )
    if outcome is Outcome.fail:
        return (
            outcome,
            found,
            [*texts, "even the typical value fails, so no allowable of this profile can pass it"],
        )
    note = "this service class needs a justified design allowable; a typical value cannot pass it"
    return Outcome.unknown, found, [*why, *texts, note]


def _judge_variants(
    profile: MaterialProfile, criterion: common_schema.Criterion, wanted: Terms
) -> PropertyJudgement:
    """The outcome of a material-property criterion on `profile` under `_aggregate`, the values it rests on and
    why: on the design allowables when the service class needs them, else on any value. Family guidance never
    passes."""
    strict = wanted.allowable is True
    resolved = _resolve(profile, criterion.property, wanted, allowable=strict)
    if not resolved.found and strict:
        return _typical(profile, criterion, wanted, resolved.reasons)
    outcome, found, texts = _aggregate(resolved, criterion)
    if outcome is Outcome.pass_ and profile.level is materials_schema.Level.family:
        note = f"{profile.id} is family guidance: only a grade profile with sourced evidence can pass a requirement"
        return Outcome.unknown, found, [*texts, note]
    return outcome, found, texts


def _judge(profile: MaterialProfile, criterion: common_schema.Criterion, wanted: Terms) -> PropertyJudgement:
    """`_judge_variants`, but unknown before any value is judged when the criterion states a condition that cannot
    be matched to a value, or when the service class leaves the allowable policy unresolved; and unknown when the
    property depends on the operating temperature and the use case states none (no tested temperature can then be
    matched to it)."""
    if wanted.unmatched:
        note = f"the criterion states conditions that cannot be matched to a value: {', '.join(wanted.unmatched)}"
        return Outcome.unknown, [], [note]
    if wanted.allowable is None:
        note = (
            "the use case's service class does not say whether a design allowable is needed, "
            "so no value can pass or fail a stress criterion"
        )
        return Outcome.unknown, [], [note]
    outcome, found, reasons = _judge_variants(profile, criterion, wanted)
    if wanted.temperature_unknown and outcome is not Outcome.unknown:
        note = "the operating temperature is unknown, so no tested temperature can be matched to it"
        return Outcome.unknown, found, [*reasons, note]
    return outcome, found, reasons


def _uncertainty(profile: MaterialProfile, basis: common_schema.Basis, name: str, wanted: Terms) -> str:
    notes = [f"{basis.value} value from a {profile.level.value} profile"]
    if profile.typical_not_allowable:
        notes.append("typical, not a design allowable")
    if wanted.operating is None and name in TEMPERATURE_QUALIFIED:
        notes.append("the operating temperature is unknown, so the tested temperature governs")
    return "; ".join(notes)


def _recorded(profile: MaterialProfile, name: str) -> bool:
    """Whether the profile records `name` at all, a value that is an explicit unknown included."""
    return any(prop.name == name for prop in profile.properties)


def computed(ctx: Context, view: PartView, criterion: common_schema.Criterion) -> Computed | None:
    """The result of `criterion` from the candidate part's material profile, or None when the criterion is not on
    a material property, the part names no declared profile, or the profile records no value of it (one recorded
    as unknown is a record, and computes unknown): another result then states it."""
    name = criterion.property
    material = view.cpart.material_profile
    profile = ctx.materials.get(material) if isinstance(material, str) else None
    if name not in MATERIAL_PROPERTIES or profile is None or not _recorded(profile, name):
        return None
    wanted = terms(ctx, view, criterion)
    outcome, found, reasons = _judge(profile, criterion, wanted)
    first = found[0] if found else None
    if first is None or not isinstance(first.value, common_schema.QuantityFact2):
        return Computed(outcome, "; ".join(reasons) or f"{name} is not resolved")
    return Computed(
        outcome,
        "; ".join(reasons) or criterion_text(criterion),
        first.value.value,
        _uncertainty(profile, first.value.basis, name, wanted),
        first.value.sources[0],
    )
