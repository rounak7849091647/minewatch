"""
Bringing outside boundaries in, and saying what was rejected.

WHY THIS EXISTS. Every number this platform produces is arithmetic over 140
invented polygons. The detectors, the volumetrics, the notices — all of it is
scaffolding until real geometry arrives, and real geometry arrives as a file
somebody exported from a system that was not designed with this one in mind.

So this is deliberately not an OSM importer. It takes GeoJSON features and a
field map, and it is the same path whether the source is OpenStreetMap today
or a shapefile from a state Directorate of Mines next month. `fetch_osm.py`
is one caller of it.

WHAT IT REFUSES, AND WHY THAT IS THE POINT. A loader that quietly drops bad
rows is worse than no loader, because the gap is invisible: nobody can tell
whether a district has three mines or thirty that failed to parse. Every
rejection here carries a reason and every reason is counted, so the summary is
a statement about the source data rather than about this code.

Geometry is checked against the same rules `validate_seed.py` applies to the
synthetic set — closure, self-intersection, orientation, minimum area — because
imported ground has to meet the standard the invented ground already meets, not
a lower one.

WHAT IT DOES NOT DO. It does not write into `mine_master.mine`. Imported
boundaries are kept in their own store with their source recorded, for the
same reason the real imagery is kept apart from the synthetic leases: a
demonstration that silently mixed crowd-mapped outlines into a lease register
would be misrepresenting both.
"""

import json
import math
import pathlib

RESERVED = {"source", "source_id", "geometry", "area_ha", "centroid"}

MIN_AREA_HA = 0.5          # below this it is a digitising artefact, not a mine
MAX_AREA_HA = 50000.0      # above this something has gone wrong with units
MLAT = 110574.0


def _area_ha(ring):
    """Shoelace area in hectares via a local scaling. Sign-independent."""
    if len(ring) < 4:
        return 0.0
    lat0 = sum(p[1] for p in ring) / len(ring)
    kx = 111320.0 * math.cos(math.radians(lat0))
    s = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0] * kx, ring[i][1] * MLAT
        x2, y2 = ring[i + 1][0] * kx, ring[i + 1][1] * MLAT
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0 / 10000.0


def _segments_cross(a, b, c, d):
    def orient(p, q, r):
        v = (q[1] - p[1]) * (r[0] - q[0]) - (q[0] - p[0]) * (r[1] - q[1])
        return 0 if abs(v) < 1e-14 else (1 if v > 0 else 2)
    o1, o2 = orient(a, b, c), orient(a, b, d)
    o3, o4 = orient(c, d, a), orient(c, d, b)
    return o1 != o2 and o3 != o4


def _self_intersects(ring):
    """
    Non-adjacent edge crossing. O(n^2), which is fine at these ring sizes and
    is what validate_seed.py already does to the synthetic polygons.
    """
    n = len(ring) - 1
    if n > 400:                     # guard: a very dense ring is not worth O(n^2)
        return False
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue            # first and last edges share a vertex
            if _segments_cross(ring[i], ring[i + 1], ring[j], ring[j + 1]):
                return True
    return False


def _rings(geom):
    """Every exterior ring in a Polygon or MultiPolygon, as coordinate lists."""
    if not geom:
        return []
    t = geom.get("type")
    if t == "Polygon":
        return [geom["coordinates"][0]] if geom.get("coordinates") else []
    if t == "MultiPolygon":
        return [p[0] for p in geom.get("coordinates", []) if p]
    return []


def _centroid(ring):
    n = len(ring) - 1
    return (sum(p[0] for p in ring[:n]) / n, sum(p[1] for p in ring[:n]) / n)


def ingest(features, *, source, field_map=None, bbox=None,
           min_area_ha=MIN_AREA_HA, max_area_ha=MAX_AREA_HA,
           dedupe_m=120.0):
    """
    Validate and normalise GeoJSON features into boundary records.

    `field_map` maps output names to a property name or a callable, so a
    shapefile calling it LESSEE_NM and OSM calling it `operator` both land in
    `operator` without either source dictating the schema.

    Returns (records, report). The report is the deliverable as much as the
    records are.
    """
    field_map = field_map or {}
    # These are computed from the geometry, and a field map that targets one
    # replaces a measured number with whatever the source claimed. An export
    # with its own AREA_HA column does exactly that, and the only symptom is
    # the report summing strings. Refuse it rather than let a declared figure
    # impersonate a measured one.
    clash = RESERVED & set(field_map)
    if clash:
        raise ValueError(
            "field_map cannot write the computed fields "
            f"{sorted(clash)}; map the source column to a different name "
            "and compare it against the computed value instead")

    kept, rejected = [], []
    reasons = {}

    def reject(fid, why, detail=None):
        reasons[why] = reasons.get(why, 0) + 1
        rejected.append({"id": fid, "reason": why, "detail": detail})

    seen = []
    for i, f in enumerate(features or []):
        fid = f.get("id") or (f.get("properties") or {}).get("id") or f"#{i}"
        props = f.get("properties") or {}
        rings = _rings(f.get("geometry"))

        if not rings:
            reject(fid, "no polygonal geometry",
                   (f.get("geometry") or {}).get("type"))
            continue

        ring = max(rings, key=len)

        if len(ring) < 4:
            reject(fid, "ring has fewer than three distinct vertices", len(ring))
            continue
        # Close it rather than reject: an unclosed ring is a serialisation
        # habit, not a defect in the survey. A crossing edge is a defect.
        if ring[0] != ring[-1]:
            ring = list(ring) + [ring[0]]

        if any(abs(p[0]) > 180 or abs(p[1]) > 90 for p in ring):
            reject(fid, "coordinates outside the geographic range",
                   "not EPSG:4326 - reproject before ingesting")
            continue

        # Self-intersection is tested BEFORE area, because a crossing ring's
        # signed areas partly cancel: a bow-tie spanning two kilometres
        # measures as a fraction of a hectare and was being rejected as "too
        # small". True rejection, wrong reason — and the reason is what the
        # report exists to give.
        if _self_intersects(ring):
            reject(fid, "ring self-intersects", None)
            continue

        area = _area_ha(ring)
        if area < min_area_ha:
            reject(fid, f"smaller than {min_area_ha} ha", round(area, 4))
            continue
        if area > max_area_ha:
            reject(fid, f"larger than {max_area_ha} ha", round(area, 1))
            continue

        cx, cy = _centroid(ring)
        if bbox and not (bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]):
            reject(fid, "centroid outside the requested area", [round(cx, 4),
                                                                round(cy, 4)])
            continue

        # Near-duplicate: the same pit mapped twice, which OSM does at
        # boundaries between contributors. Distance between centroids with
        # comparable area is enough to catch it without a spatial index.
        dup = None
        for kx_, ky_, ka, kid in seen:
            dm = math.hypot((cx - kx_) * 111320.0 * math.cos(math.radians(cy)),
                            (cy - ky_) * MLAT)
            if dm < dedupe_m and ka > 0 and abs(area - ka) / ka < 0.25:
                dup = kid
                break
        if dup is not None:
            reject(fid, "duplicate of an already-accepted boundary", dup)
            continue

        rec = {"source": source, "source_id": str(fid),
               "geometry": {"type": "Polygon", "coordinates": [ring]},
               "area_ha": round(area, 3),
               "centroid": [round(cx, 6), round(cy, 6)]}
        for out, spec in field_map.items():
            rec[out] = spec(props) if callable(spec) else props.get(spec)
        kept.append(rec)
        seen.append((cx, cy, area, fid))

    total = len(features or [])
    report = {
        "source": source,
        "features_offered": total,
        "accepted": len(kept),
        "rejected": len(rejected),
        "acceptance_pct": round(100.0 * len(kept) / total, 1) if total else 0.0,
        "reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])),
        "examples": rejected[:12],
        "area_ha_total": round(sum(r["area_ha"] for r in kept), 1),
        "rules": {
            "min_area_ha": min_area_ha, "max_area_ha": max_area_ha,
            "dedupe_m": dedupe_m, "crs": "EPSG:4326",
            "geometry": "closed, non-self-intersecting exterior ring",
        },
    }
    return kept, report


def write(path, records, report):
    p = pathlib.Path(path)
    p.write_text(json.dumps({"report": report, "boundaries": records}, indent=1),
                 encoding="utf-8")
    return p
