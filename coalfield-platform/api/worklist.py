"""
One ranked list of everything that needs attention.

WHY THIS EXISTS. The platform could run seventeen analyses and had no opinion
about which mattered. An officer landed on a map of 140 polygons, scrolled past
two screens of layer-opacity sliders to reach the first button that did
anything, and then got 38 encroachments, 16 forest violations and 6 boundary
breaches in three separate lists with no way to compare them. Every detector
answered its own question well and nothing answered the only question the user
actually has, which is: what do I do first?

So this is not a new detector. It consumes what the existing ones produce and
does the one thing they cannot do individually -- put them in an order.

HOW SEVERITY IS DECIDED, AND WHY IT IS NOT A SCORE.

Bands, not numbers. A regulator has to act on this and defend the action, and
"7.4" is not something anyone can act on or argue with. Each band has an
explicit trigger, and every row carries the trigger that fired in words
alongside the measurement that fired it. That is the same rule the rest of the
platform follows: no bare scores.

Ordering across different kinds of finding is a judgement, and it is written
down here rather than buried. Working outside a sanctioned boundary outranks
proximity to a protected area at the same hectarage, because one is an act and
the other is a position. Volumetric shortfall outranks both when it is large,
because it is the only finding that converts directly into money owed. Imagery
without ground confirmation never reaches the top band, however large, because
a change of surface condition is not proof that mining occurred.
"""

# --------------------------------------------------------------------------
# What each kind of finding is, and how seriously to take a given size of it.
#
# `bands` are read in order; the first whose threshold the measure meets wins.
# Thresholds are in the unit named by `measure_unit`.
# --------------------------------------------------------------------------
KINDS = {
    "pit_beyond": {
        "label": "Pit beyond sanctioned boundary",
        "measure": "beyond_ha", "measure_unit": "ha",
        "why": "excavation outside the granted lease is an act, not a position",
        "bands": [("Critical", 20.0), ("High", 5.0), ("Medium", 0.5),
                  ("Low", 0.0)],
        "ground": "pit_beyond",
    },
    "volumetric": {
        "label": "Extraction beyond what returns account for",
        "measure": "unaccounted_mcum", "measure_unit": "million cum",
        "why": "the only finding that converts directly into royalty owed",
        "bands": [("Critical", 5.0), ("High", 1.0), ("Medium", 0.2),
                  ("Low", 0.0)],
        "ground": "volumetric",
    },
    "forest": {
        "label": "Forest worked without diversion",
        "measure": "undiverted_ha", "measure_unit": "ha",
        "why": "working forest land without a Stage-II order is a separate "
               "statutory breach, not a degree of the mining one",
        "bands": [("Critical", 10.0), ("High", 2.0), ("Medium", 0.25),
                  ("Low", 0.0)],
        "ground": "forest_violation",
    },
    "dump_outside": {
        "label": "Overburden dumped outside the lease",
        "measure": "outside_ha", "measure_unit": "ha",
        "why": "material placed on land that was never granted",
        "bands": [("High", 10.0), ("Medium", 1.0), ("Low", 0.0)],
        "ground": "dump_outside",
    },
    "subsidence": {
        "label": "Subsidence over inhabited land",
        "measure": "population", "measure_unit": "people",
        "why": "the only finding where the exposure is to people rather than "
               "to revenue or to land",
        "bands": [("Critical", 2000), ("High", 500), ("Medium", 1),
                  ("Low", 0)],
        "ground": None,          # no statutory ground mapped; inspection first
    },
    "encroachment": {
        "label": "Working inside a protected area",
        "measure": "encroach_ha", "measure_unit": "ha",
        "why": "a position rather than an act, so it ranks below a boundary "
               "breach of the same size",
        "bands": [("High", 25.0), ("Medium", 2.0), ("Low", 0.0)],
        "ground": "encroachment",
    },
    "change": {
        "label": "Surface change outside the boundary, from imagery",
        "measure": "outside_boundary_ha", "measure_unit": "ha",
        "why": "imagery indicates a change of surface condition; it does not "
               "establish that mining occurred",
        # Deliberately capped below Critical. Ground verification comes first,
        # and a band that outranked a surveyed breach on satellite evidence
        # alone would invite exactly the over-reach this platform avoids.
        "bands": [("High", 20.0), ("Medium", 2.0), ("Low", 0.0)],
        "ground": "change_detection",
        "inspection_first": True,
    },
}

# Used only to break ties between rows that landed in the same band.
BAND_RANK = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
KIND_RANK = ["pit_beyond", "volumetric", "forest", "subsidence",
             "dump_outside", "encroachment", "change"]


def _band(kind, value):
    spec = KINDS[kind]
    for name, threshold in spec["bands"]:
        if value is not None and float(value) >= threshold:
            return name, threshold
    return "Low", 0.0


def assess(kind, row, *, mine):
    """
    One finding, banded, with the arithmetic that put it there.

    `row` is whatever the detector produced. Nothing is recomputed -- a
    worklist that restates a number in its own way invites an argument about
    which version is right, and this list exists to end arguments about what
    to look at first.
    """
    spec = KINDS.get(kind)
    if not spec:
        return None
    value = row.get(spec["measure"])
    if value is None:
        return None
    band, threshold = _band(kind, value)

    unit = spec["measure_unit"]
    reason = (f"{_num(value)} {unit} — {band.lower()} because it is at or "
              f"above the {_num(threshold)} {unit} threshold for this finding"
              if threshold else f"{_num(value)} {unit}")

    return {
        "kind": kind,
        "label": spec["label"],
        "band": band,
        "measure": spec["measure"],
        "measure_value": value,
        "measure_unit": unit,
        "threshold": threshold,
        "reason": reason,
        "ranking_note": spec["why"],
        "inspection_first": bool(spec.get("inspection_first")),
        "ground": spec.get("ground"),
        "mine_id": row.get("mine_id"),
        "mine_code": mine.get("mine_code"),
        "mine_name": mine.get("mine_name"),
        "operator": mine.get("company"),
        "district": mine.get("district"),
        "state": mine.get("state"),
        "mineral": mine.get("mineral"),
        "detail": _detail(kind, row),
    }


def _num(v):
    if v is None:
        return "—"
    f = float(v)
    return str(int(f)) if f == int(f) else f"{f:,.2f}".rstrip("0").rstrip(".")


def _detail(kind, row):
    """A second line: the finding in its own terms, not the ranking's."""
    if kind == "pit_beyond":
        return (f"pit {_num(row.get('pit_ha'))} ha, "
                f"{_num(row.get('pct_beyond'))}% of it outside the line")
    if kind == "volumetric":
        return (f"surveyed {_num(row.get('surveyed_mcum'))} against "
                f"{_num(row.get('accounted_mcum'))} accounted "
                f"(ratio {_num(row.get('ratio_surveyed_to_accounted'))})")
    if kind == "forest":
        return ("no Stage-II order on record"
                if row.get("no_diversion_on_record")
                else f"{_num(row.get('diverted_ha'))} ha diverted, "
                     f"{_num(row.get('undiverted_ha'))} ha not")
    if kind == "dump_outside":
        return f"{row.get('dump_name') or 'dump'}, {_num(row.get('dump_ha'))} ha total"
    if kind == "subsidence":
        return f"{row.get('habitation') or 'habitation'} · {row.get('risk_level') or ''}".strip(" ·")
    if kind == "encroachment":
        return f"{row.get('reference_name')} ({row.get('layer_type')})"
    if kind == "change":
        return (f"{_num(row.get('change_ha'))} ha changed between "
                f"{row.get('from_date')} and {row.get('to_date')}")
    return ""


def rank(items):
    """
    Order the whole list.

    Band first, then the kind ordering written down at the top of this module,
    then size within the kind. Sorting by raw magnitude across kinds would put
    38 hectares of proximity above 6 hectares of boundary breach, which is
    exactly backwards.
    """
    def key(a):
        return (BAND_RANK.get(a["band"], 9),
                KIND_RANK.index(a["kind"]) if a["kind"] in KIND_RANK else 9,
                -float(a["measure_value"] or 0))
    return sorted([a for a in items if a], key=key)


def summarise(items):
    bands, kinds = {}, {}
    for a in items:
        bands[a["band"]] = bands.get(a["band"], 0) + 1
        kinds[a["kind"]] = kinds.get(a["kind"], 0) + 1
    return {
        "total": len(items),
        "by_band": {b: bands.get(b, 0)
                    for b in ("Critical", "High", "Medium", "Low")},
        "by_kind": kinds,
        "mines_affected": len({a["mine_id"] for a in items if a.get("mine_id")}),
        "actionable": sum(1 for a in items if a.get("ground")),
        "needs_inspection_first": sum(1 for a in items if a["inspection_first"]),
    }
