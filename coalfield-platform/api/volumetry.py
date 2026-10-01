"""
Pit volume from the surveyed surface, and how the pit got there.

WHY THIS EXISTS. The volumetric reconciliation compares what a mine took out
of the ground against what it declared. Until now the "took out" side was
computed as plan area multiplied by mean depth -- which is not a measurement,
it is an assumption that the floor is flat. Every vertex of a surveyed pit
carries its own floor reduced level; the schema says so explicitly and keeps
the Z rather than storing a depth, precisely so the datum is not lost. Using a
single averaged depth throws that away.

The difference is not academic. A pit worked in benches, or one following a
seam that dips, has a floor that is nowhere near its own mean. Area times mean
depth is exact only when the floor is a horizontal plane, and no working pit
is.

This module computes the void the survey actually describes, and reports the
flat-floor figure alongside it so the two can be compared rather than one
quietly replacing the other. When a mine is accused of removing more than it
declared, the arithmetic behind the accusation has to be inspectable.

WHAT IT DOES NOT DO. It does not know the pre-mining topography beyond the
single `surface_rl_m` datum the survey records, so the reference surface is a
horizontal plane at that level. On rolling ground that is itself an
approximation, and a DEM difference would be better. It is stated in the
output rather than left implicit.
"""

import math

MLAT = 110574.0


def _mlon(lat):
    return 111320.0 * math.cos(math.radians(lat))


def tin_volume(ring_z, surface_rl, lat0):
    """
    Void volume in cubic metres between a horizontal datum and a surveyed floor.

    `ring_z` is the pit's exterior ring as (lon, lat, floor_rl) triples.

    The polygon is decomposed into triangles fanning out from its centroid and
    each triangle contributes its planar area times the mean of its three
    corner depths. That decomposition is the shoelace formula, so the triangle
    areas sum to the polygon's area exactly for any simple polygon -- the
    volume is not an approximation of the area, only of how the floor varies
    between the points that were actually surveyed. Linear interpolation
    between survey points is the same assumption a TIN makes, which is what a
    surveyor's own software would do with these points.
    """
    pts = list(ring_z)
    if len(pts) >= 2 and pts[0][:2] == pts[-1][:2]:
        pts = pts[:-1]                     # drop the closing vertex
    if len(pts) < 3:
        return 0.0

    kx, ky = _mlon(lat0), MLAT
    xs = [(p[0] * kx, p[1] * ky, p[2]) for p in pts]

    cx = sum(p[0] for p in xs) / len(xs)
    cy = sum(p[1] for p in xs) / len(xs)
    # Best linear estimate of the floor under the centroid. Anything cleverer
    # would be inventing detail the survey did not capture.
    cz = sum(p[2] for p in xs) / len(xs)

    total = 0.0
    n = len(xs)
    for i in range(n):
        x1, y1, z1 = xs[i]
        x2, y2, z2 = xs[(i + 1) % n]
        # Signed area, so a concave bay subtracts instead of double-counting.
        a2 = (x1 - cx) * (y2 - cy) - (x2 - cx) * (y1 - cy)
        area = a2 / 2.0
        mean_depth = ((surface_rl - z1) + (surface_rl - z2)
                      + (surface_rl - cz)) / 3.0
        total += area * mean_depth
    return abs(total)


def plan_area_m2(ring_z, lat0):
    """Plan area by the shoelace formula, in square metres."""
    pts = list(ring_z)
    if len(pts) >= 2 and pts[0][:2] == pts[-1][:2]:
        pts = pts[:-1]
    if len(pts) < 3:
        return 0.0
    kx, ky = _mlon(lat0), MLAT
    xs = [(p[0] * kx, p[1] * ky) for p in pts]
    s = 0.0
    n = len(xs)
    for i in range(n):
        x1, y1 = xs[i]
        x2, y2 = xs[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def compare(ring_z, surface_rl, mean_depth_m, lat0):
    """
    Both figures side by side, with the disagreement between them.

    `flat_mcum` is what the platform reported before this module existed. It is
    kept in the output deliberately: a number that changes without the old one
    being visible is a number nobody can check.
    """
    area = plan_area_m2(ring_z, lat0)
    tin = tin_volume(ring_z, surface_rl, lat0)
    flat = area * float(mean_depth_m or 0.0)
    diff_pct = (100.0 * (tin - flat) / flat) if flat > 0 else None
    return {
        "plan_area_ha": round(area / 10000.0, 3),
        "surveyed_mcum": round(tin / 1e6, 4),
        "flat_floor_mcum": round(flat / 1e6, 4),
        "difference_pct": round(diff_pct, 2) if diff_pct is not None else None,
        "method": "TIN prism between the surveyed floor and a horizontal "
                  "datum at the recorded pre-mining surface RL",
        "caveat": "The reference surface is a plane at the recorded surface "
                  "RL, not a pre-mining DEM. On rolling ground that is itself "
                  "an approximation.",
    }


# --------------------------------------------------------------------------
# Expansion through time
# --------------------------------------------------------------------------
def _years_between(d1, d2):
    return (d2 - d1).days / 365.25


def trajectory(surveys, *, boundary_clearance_m=None):
    """
    How fast a pit is growing, and when that becomes somebody's problem.

    `surveys` is a list of dicts ordered oldest first, each carrying
    survey_date, plan_area_ha, surveyed_mcum and mean_depth_m.

    Rates are taken across the whole record rather than from the last pair.
    Two consecutive surveys can be four months apart with the second flown in
    a wet season, and a rate computed off that pair alone swings wildly. The
    span is stated so a short record is visible as a short record.

    `boundary_clearance_m` is the shortest distance from the current pit edge
    to the lease boundary. Combined with the rate at which the edge is
    advancing, it gives the only genuinely forward-looking number on this
    platform: roughly when the pit reaches the line it is not allowed to
    cross. It is a linear extrapolation and is labelled as one -- mining
    plans change, and this is a prompt to go and look, not a prediction.
    """
    if len(surveys) < 2:
        return None

    first, last = surveys[0], surveys[-1]
    span = _years_between(first["survey_date"], last["survey_date"])
    if span <= 0:
        return None

    d_area = last["plan_area_ha"] - first["plan_area_ha"]
    d_vol = last["surveyed_mcum"] - first["surveyed_mcum"]
    d_depth = float(last["mean_depth_m"]) - float(first["mean_depth_m"])

    area_rate = d_area / span
    vol_rate = d_vol / span
    depth_rate = d_depth / span

    # An equivalent-circle radius turns an areal growth rate into how fast the
    # working edge advances, which is what a clearance distance can be
    # compared against. A pit is not a circle, but the boundary it is closing
    # on does not care about its shape -- only about the edge nearest to it.
    def radius_m(ha):
        return math.sqrt(max(ha, 0.0) * 10000.0 / math.pi)

    edge_rate = (radius_m(last["plan_area_ha"])
                 - radius_m(first["plan_area_ha"])) / span

    out = {
        "surveys": len(surveys),
        "first_survey": str(first["survey_date"]),
        "last_survey": str(last["survey_date"]),
        "record_years": round(span, 2),
        "area_ha_per_year": round(area_rate, 3),
        "volume_mcum_per_year": round(vol_rate, 4),
        "depth_m_per_year": round(depth_rate, 3),
        "edge_advance_m_per_year": round(edge_rate, 2),
        "basis": f"rates measured across {len(surveys)} surveys spanning "
                 f"{span:.1f} years, not from the last pair",
    }

    if boundary_clearance_m is not None:
        out["boundary_clearance_m"] = round(boundary_clearance_m, 1)
        if boundary_clearance_m <= 0:
            out["breach"] = "already beyond the sanctioned boundary"
            out["years_to_breach"] = 0.0
        elif edge_rate <= 0.5:
            # Below half a metre a year the extrapolation is noise, and a date
            # computed from it would be a fabricated precision.
            out["breach"] = ("edge is not advancing measurably - no meaningful "
                             "projection")
            out["years_to_breach"] = None
        else:
            yrs = boundary_clearance_m / edge_rate
            out["years_to_breach"] = round(yrs, 2)
            out["breach"] = (
                f"at {edge_rate:.1f} m/year the working edge reaches the "
                f"sanctioned boundary in about {yrs:.1f} years "
                f"({boundary_clearance_m:.0f} m of clearance left)")
            out["projection"] = "linear extrapolation of the measured rate"
    return out


def urgency(traj):
    """
    Ranking for the watchlist, and the reason for it in words.

    Bands rather than a score: a regulator has to act on this, and "3.2" is
    not something anyone can act on or argue with.
    """
    if not traj:
        return None, None
    y = traj.get("years_to_breach")
    if y == 0.0:
        return "Breached", "the pit is already outside the sanctioned boundary"
    if y is None:
        return "Stable", traj.get("breach", "no measurable advance")
    if y <= 1:
        return "Imminent", f"projected to reach the boundary within {y:.1f} years"
    if y <= 3:
        return "Near", f"projected to reach the boundary in {y:.1f} years"
    if y <= 8:
        return "Watch", f"boundary is {y:.1f} years away at the current rate"
    return "Distant", f"boundary is {y:.1f} years away at the current rate"


# --------------------------------------------------------------------------
# What the flat datum costs
# --------------------------------------------------------------------------
def terrain_uncertainty(mean_depth_m, relief_m, district=None,
                        epoch="2011-2015"):
    """
    How far a volume computed from one elevation can be from the truth.

    `compare()` measures the void between the surveyed floor and a horizontal
    plane at the single recorded surface RL. Real ground is not horizontal:
    measured from Copernicus DEM GLO-30, relief across a one-kilometre
    footprint runs to a median of 23.5 m over the Indian mining districts in
    this platform, and 79.3 m over Keonjhar.

    Half the relief is used as the bound, not the whole of it. A single datum
    chosen sensibly sits somewhere inside the range rather than at one
    extreme, so the worst case is roughly half the spread either way. Quoting
    the full relief would overstate the doubt as badly as ignoring it
    understates it.

    This is an uncertainty, not a correction. It does not move the estimate;
    it says how much weight the estimate will bear. An operator's surveyor
    will raise exactly this point, and a notice that has already stated it is
    in a far better position than one that has not.
    """
    if not mean_depth_m or mean_depth_m <= 0 or not relief_m:
        return None
    bound = float(relief_m) / 2.0
    pct = 100.0 * bound / float(mean_depth_m)
    return {
        "relief_m": round(float(relief_m), 1),
        "district": district,
        "bound_m": round(bound, 1),
        "uncertainty_pct": round(pct, 1),
        "basis": (f"terrain relief across a 1 km footprint, from Copernicus "
                  f"DEM GLO-30 ({epoch}); half the relief is taken as the "
                  f"bound on how far one recorded elevation can sit from the "
                  f"true mean surface"),
        "material": pct >= 10.0,
    }
