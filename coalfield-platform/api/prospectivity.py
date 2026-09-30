"""
Prospectivity scoring — is this ground worth mining, and is it allowed?

Pure arithmetic. No database, no geometry library, no I/O. Callers gather the
facts however they can (PostGIS in production, Shapely in the preview harness)
and hand them to `assess()`, which is the single definition of the answer. That
is the point of this module existing: two implementations that both compute a
verdict will eventually disagree, and the one that disagrees in front of a
customer is the one nobody tested.

DESIGN RULE, same as everywhere else in this platform: no bare score. Every
assessment returns the numbers it was computed from and a list of plain-English
reasons. A prospectivity verdict decides where public money and public land go;
"the model says 0.72" is not a defensible basis for that, and it is not what a
geologist would accept from a junior either.

WHAT THIS IS NOT. It is not a resource statement. Real reporting under UNFC or
JORC requires a competent person, QA/QC on the assays, and density measured on
core rather than assumed. The categories here are named after the real ones
because the drill spacing genuinely drives them, but a number out of this
module is a screening estimate for deciding where to drill next.
"""

# Defaults, used only when a caller supplies no mineral. Every one of these is
# a COAL number, and applying a coal density to an iron ore body is a 2x error
# in the tonnage — so the mineral row carries its own and these are a fallback,
# not a constant.
COAL_DENSITY_T_PER_M3 = 1.35
RECOVERY_OPENCAST = 0.90
RECOVERY_UNDERGROUND = 0.45

DEFAULT_MINERAL = {
    "name": "Coal",
    "density_t_per_m3": COAL_DENSITY_T_PER_M3,
    "recovery_opencast": RECOVERY_OPENCAST,
    "recovery_underground": RECOVERY_UNDERGROUND,
    "min_workable_m": 1.5,
    "sr_viable": 12.0,
    "sr_marginal": 18.0,
    "quality_label": "GCV",
    "quality_unit": "kcal/kg",
    "unit": "tonne",
}

# Drill spacing to resource confidence. Spacing is measured from where the
# boreholes actually are — mean nearest-neighbour distance — never from the
# grid someone intended to drill.
SPACING_PROVED_M = 300
SPACING_INDICATED_M = 600
SPACING_INFERRED_M = 1200

# Depth bands that decide the mining method.
DEPTH_OPENCAST_M = 150
DEPTH_UNDERGROUND_M = 450

# Coal's stripping-ratio economics, kept as the fallback. Iron ore stops paying
# at about 4 cum/t and limestone at under 2 — using coal's 12 for either would
# call an uneconomic pit "comfortably economic".
SR_VIABLE = 12.0
SR_MARGINAL = 18.0

MIN_WORKABLE_SEAM_M = 1.5      # below this, aggregate thickness is not a mine
MIN_BOREHOLES = 3              # below this, decline to estimate

# AREA OF INFLUENCE.
#
# A borehole tells you about the ground around it, not about the whole polygon
# you happened to draw. Crediting an entire block or grid cell with the mean
# seam thickness of the holes inside it makes the tonnage a function of how big
# you drew the box: the same ground swept at 3 km cells reported 755 Mt and at
# 2 km cells 365 Mt. A number that moves with your grid is not a number.
#
# Standard practice is to credit each hole an area of influence set by the drill
# spacing. INFLUENCE_FRACTION is deliberately below the 0.707 needed to tile a
# square grid without gaps, so the estimate under-credits rather than over-.
INFLUENCE_FRACTION = 0.70
INFLUENCE_MIN_M = 250
INFLUENCE_MAX_M = 1200
INFLUENCE_DEFAULT_M = 500


def influence_radius_m(mean_spacing_m):
    """Radius of influence around each borehole, from the actual drill spacing."""
    if not mean_spacing_m:
        return INFLUENCE_DEFAULT_M
    return max(INFLUENCE_MIN_M, min(INFLUENCE_MAX_M,
                                    mean_spacing_m * INFLUENCE_FRACTION))


def _confidence(spacing_m, n_ore_bh):
    if n_ore_bh < MIN_BOREHOLES or spacing_m is None:
        return "Reconnaissance", "too few boreholes to categorise"
    if spacing_m <= SPACING_PROVED_M:
        return "Proved", f"boreholes average {spacing_m:.0f} m apart"
    if spacing_m <= SPACING_INDICATED_M:
        return "Indicated", f"boreholes average {spacing_m:.0f} m apart"
    if spacing_m <= SPACING_INFERRED_M:
        return "Inferred", f"boreholes average {spacing_m:.0f} m apart"
    return "Reconnaissance", f"boreholes average {spacing_m:.0f} m apart - too sparse"


def assess(*, gross_ha, available_ha, constraint_ha, n_boreholes, n_coal_boreholes,
           net_thickness_m, mean_depth_m, weighted_quality, mean_spacing_m,
           resource_area_ha=None, grade_code=None, basic_price=None, name=None,
           mineral=None):
    """
    Score one piece of ground.

    constraint_ha is a dict of {layer: hectares} for the things that stand in
    the way — 'lease', 'eco_sensitive', 'water_body', 'habitation' are hard,
    'forest' is conditional on a diversion order under the Forest
    (Conservation) Act.

    resource_area_ha is the available ground that drilling actually supports —
    available area intersected with the boreholes' areas of influence. Tonnage
    is computed on that, not on the full available area. Callers that cannot
    compute it fall back to available_ha, which overstates.
    """
    reasons = []
    M = dict(DEFAULT_MINERAL, **(mineral or {}))
    density = float(M["density_t_per_m3"])
    rec_oc = float(M["recovery_opencast"])
    rec_ug = float(M["recovery_underground"])
    min_workable = float(M["min_workable_m"])
    sr_viable = float(M["sr_viable"] or SR_VIABLE)
    sr_marginal = float(M["sr_marginal"] or SR_MARGINAL)
    unit = M.get("unit") or "tonne"
    ore = (M.get("name") or "mineral").lower()

    constraint_ha = dict(constraint_ha or {})
    hard_ha = sum(constraint_ha.get(k, 0.0)
                  for k in ("lease", "eco_sensitive", "water_body", "habitation"))
    forest_ha = constraint_ha.get("forest", 0.0)

    available_pct = (100.0 * available_ha / gross_ha) if gross_ha else 0.0

    # ---- resource ------------------------------------------------------
    confidence, conf_note = _confidence(mean_spacing_m, n_coal_boreholes)

    # Tonnage rests on the drilled area, not on everything inside the outline.
    tonnage_area_ha = available_ha if resource_area_ha is None else resource_area_ha
    tonnage_area_ha = min(tonnage_area_ha, available_ha)

    insitu_t = recoverable_t = 0.0
    if net_thickness_m and tonnage_area_ha > 0:
        insitu_t = tonnage_area_ha * 10_000 * net_thickness_m * density

    # ---- method --------------------------------------------------------
    stripping_ratio = None
    if mean_depth_m is None or not net_thickness_m:
        method = "Undetermined"
    elif mean_depth_m <= DEPTH_OPENCAST_M:
        method = "Opencast"
        # Overburden volume per unit won: strip `mean_depth_m` of rock to reach
        # `net_thickness_m` of ore, and a cubic metre of that ore weighs
        # `density` tonnes.
        stripping_ratio = mean_depth_m / (net_thickness_m * density)
    elif mean_depth_m <= DEPTH_UNDERGROUND_M:
        method = "Underground"
    else:
        method = "Underground (deep)"

    recovery = rec_oc if method == "Opencast" else rec_ug
    recoverable_t = insitu_t * recovery

    gross_value = (recoverable_t * float(basic_price)) if basic_price else None

    # ---- verdict -------------------------------------------------------
    verdict = None

    if n_coal_boreholes < MIN_BOREHOLES:
        verdict = "Insufficient data"
        reasons.append(
            f"only {n_coal_boreholes} mineralised borehole(s) in this ground - "
            f"drill before estimating anything")
    elif not net_thickness_m or net_thickness_m < min_workable:
        verdict = "Unprospective"
        reasons.append(
            f"aggregate workable thickness is {net_thickness_m:.2f} m, below the "
            f"{min_workable:g} m screening floor for {ore}")
    elif available_pct < 25:
        verdict = "Constrained"
        reasons.append(
            f"only {available_pct:.0f}% of the block is legally available "
            f"({hard_ha:.1f} ha excluded outright)")
    else:
        if method == "Opencast" and stripping_ratio is not None:
            if stripping_ratio <= sr_viable:
                verdict = "Prime"
                reasons.append(
                    f"opencast at {mean_depth_m:.0f} m with a stripping ratio of "
                    f"{stripping_ratio:.1f} cum/{unit} against a {sr_viable:g} threshold for {ore} - comfortably economic")
            elif stripping_ratio <= sr_marginal:
                verdict = "Viable"
                reasons.append(
                    f"opencast, stripping ratio {stripping_ratio:.1f} cum/{unit} - "
                    f"workable but sensitive to coal price")
            else:
                verdict = "Marginal"
                reasons.append(
                    f"stripping ratio {stripping_ratio:.1f} cum/{unit} exceeds the "
                    f"{sr_marginal:g} cum/{unit} threshold for {ore} - uneconomic opencast")
        elif method == "Underground":
            verdict = "Viable" if net_thickness_m >= 4.0 else "Marginal"
            reasons.append(
                f"underground at {mean_depth_m:.0f} m with {net_thickness_m:.1f} m of "
                f"workable seam")
        elif method == "Underground (deep)":
            verdict = "Marginal"
            reasons.append(
                f"seams at {mean_depth_m:.0f} m - deep-mine capital and "
                f"ventilation cost dominate")
        else:
            verdict = "Insufficient data"
            reasons.append("depth to seam not established")

    # ---- supporting reasons -------------------------------------------
    if confidence in ("Inferred", "Reconnaissance") and verdict not in (
            "Insufficient data", "Unprospective"):
        reasons.append(
            f"resource confidence is {confidence} ({conf_note}) - tonnage is "
            f"indicative until infill drilling")

    if constraint_ha.get("lease", 0) > 0.01:
        reasons.append(
            f"{constraint_ha['lease']:.1f} ha already sits inside a granted "
            f"mining lease and is not available")
    if constraint_ha.get("eco_sensitive", 0) > 0.01:
        reasons.append(
            f"{constraint_ha['eco_sensitive']:.1f} ha falls in an eco-sensitive "
            f"zone - excluded, not merely conditional")
    if constraint_ha.get("habitation", 0) > 0.01:
        reasons.append(
            f"{constraint_ha['habitation']:.1f} ha overlies habitation - "
            f"resettlement, not a clearance")
    if constraint_ha.get("water_body", 0) > 0.01:
        reasons.append(
            f"{constraint_ha['water_body']:.1f} ha is water body or stream "
            f"reserve")
    if forest_ha > 0.01:
        reasons.append(
            f"{forest_ha:.1f} ha is forest land - workable only with a Stage-II "
            f"diversion under the Forest (Conservation) Act, which is a "
            f"multi-year path")

    if (resource_area_ha is not None and available_ha > 0
            and tonnage_area_ha < available_ha * 0.98
            and verdict not in ("Insufficient data", "Unprospective")):
        reasons.append(
            f"tonnage is computed on {tonnage_area_ha:.0f} ha that the drilling "
            f"actually supports, not the full {available_ha:.0f} ha available - "
            f"each hole is credited a "
            f"{influence_radius_m(mean_spacing_m):.0f} m radius of influence")

    if weighted_quality and grade_code:
        reasons.append(
            f"thickness-weighted {M.get('quality_label') or 'quality'} "
            f"{weighted_quality:g} {M.get('quality_unit') or ''} puts it in "
            f"grade {grade_code}".replace("  ", " "))

    # If we have just declined to estimate, we do not then publish a tonnage.
    # Carrying the number through anyway is how a screening figure ends up in
    # a board pack with the caveat stripped off.
    if verdict == "Insufficient data":
        insitu_t = recoverable_t = None
        gross_value = None

    return {
        "name": name,
        "verdict": verdict,
        "reasons": reasons,
        "resource": {
            "confidence": confidence,
            "boreholes": n_boreholes,
            "mineralised_boreholes": n_coal_boreholes,
            "mean_spacing_m": round(mean_spacing_m) if mean_spacing_m else None,
            "net_thickness_m": round(net_thickness_m, 2) if net_thickness_m else 0.0,
            "mean_depth_m": round(mean_depth_m, 1) if mean_depth_m else None,
            "weighted_quality": round(weighted_quality) if weighted_quality else None,
            "grade": grade_code,
            "resource_area_ha": round(tonnage_area_ha, 2),
            "influence_radius_m": round(influence_radius_m(mean_spacing_m)),
            "insitu_mt": round(insitu_t / 1e6, 3) if insitu_t is not None else None,
            "recoverable_mt": round(recoverable_t / 1e6, 3) if recoverable_t is not None else None,
            "recovery_factor": recovery,
            "density_assumed": density,
            "mineral": M.get("name"),
            "quality_label": M.get("quality_label"),
            "quality_unit": M.get("quality_unit"),
            "unit": unit,
        },
        "method": {
            "method": method,
            "stripping_ratio": round(stripping_ratio, 2) if stripping_ratio else None,
            "sr_threshold_viable": sr_viable,
        },
        "land": {
            "gross_ha": round(gross_ha, 2),
            "available_ha": round(available_ha, 2),
            "available_pct": round(available_pct, 1),
            "hard_excluded_ha": round(hard_ha, 2),
            "forest_conditional_ha": round(forest_ha, 2),
            "constraints": {k: round(v, 2) for k, v in constraint_ha.items() if v > 0.001},
        },
        "value": {
            "basic_price_per_t": float(basic_price) if basic_price else None,
            "indicative_gross_value_cr": round(gross_value / 1e7, 1) if gross_value else None,
        },
    }


VERDICT_ORDER = {
    "Prime": 5, "Viable": 4, "Marginal": 3,
    "Constrained": 2, "Unprospective": 1, "Insufficient data": 0,
}


def rank_key(a):
    """Sort best-first: verdict class, then recoverable tonnage."""
    return (-VERDICT_ORDER.get(a["verdict"], 0),
            -(a["resource"]["recoverable_mt"] or 0.0))
