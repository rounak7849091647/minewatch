#!/usr/bin/env python3
"""
Geometry validator for db/02_seed.sql. Stdlib only.

Parses the generated SQL, reconstructs every polygon, and checks the things
that would otherwise only fail in front of an audience:

  1. every ring is closed
  2. no ring self-intersects
       PostGIS raises TopologyException on ST_Intersection over an invalid
       polygon, and ST_Intersection is what every conflict view here is built
       on. One bad ring takes out conflict detection, the risk watchlist and
       most of the dashboard at once.
  3. the planted boundary overlaps really do intersect
  4. the planted OB dumps really do extend outside their lease
  5. the planted working pits really do extend beyond their boundary
  6. the planted habitations really do sit inside a subsidence zone
  7. the seed file is valid UTF-8

Run after every regeneration:

    python data/validate_seed.py

Exit code is non-zero if anything fails, so it drops straight into CI.
"""

import re
import sys
from pathlib import Path

SEED_SQL = Path(__file__).resolve().parent.parent / "db" / "02_seed.sql"

# --------------------------------------------------------------------------
# Minimal planar geometry — good enough at these extents, and dependency-free
# --------------------------------------------------------------------------


def _orient(a, b, c):
    v = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if abs(v) < 1e-14:
        return 0
    return 1 if v > 0 else -1


def _on_segment(a, b, p):
    return (min(a[0], b[0]) - 1e-12 <= p[0] <= max(a[0], b[0]) + 1e-12
            and min(a[1], b[1]) - 1e-12 <= p[1] <= max(a[1], b[1]) + 1e-12)


def segments_cross(p1, p2, p3, p4):
    """Proper or improper intersection of segments p1p2 and p3p4."""
    d1, d2 = _orient(p3, p4, p1), _orient(p3, p4, p2)
    d3, d4 = _orient(p1, p2, p3), _orient(p1, p2, p4)
    if d1 != d2 and d3 != d4:
        return True
    if d1 == 0 and _on_segment(p3, p4, p1):
        return True
    if d2 == 0 and _on_segment(p3, p4, p2):
        return True
    if d3 == 0 and _on_segment(p1, p2, p3):
        return True
    if d4 == 0 and _on_segment(p1, p2, p4):
        return True
    return False


def ring_is_simple(ring):
    """True if no two non-adjacent edges of the closed ring intersect."""
    n = len(ring) - 1                      # ring[-1] == ring[0]
    for i in range(n):
        a1, a2 = ring[i], ring[i + 1]
        for j in range(i + 1, n):
            if j == i or (i == 0 and j == n - 1) or j == i + 1:
                continue                   # skip shared-vertex neighbours
            if segments_cross(a1, a2, ring[j], ring[j + 1]):
                return False
    return True


def point_in_ring(pt, ring):
    """Ray casting. Boundary cases are not distinguished — not needed here."""
    x, y = pt[0], pt[1]
    inside = False
    n = len(ring) - 1
    for i in range(n):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        if (y1 > y) != (y2 > y):
            xin = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < xin:
                inside = not inside
    return inside


def rings_intersect(a, b):
    """True if two closed rings share any area or edge."""
    na, nb = len(a) - 1, len(b) - 1
    for i in range(na):
        for j in range(nb):
            if segments_cross(a[i], a[i + 1], b[j], b[j + 1]):
                return True
    return point_in_ring(a[0], b) or point_in_ring(b[0], a)


def any_vertex_outside(inner, outer):
    """True if any vertex of `inner` falls outside ring `outer`."""
    return any(not point_in_ring(p, outer) for p in inner[:-1])


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

WKT_RE = re.compile(r"POLYGON\s*Z?\s*\(\((.*?)\)\)", re.IGNORECASE | re.DOTALL)

# A geometry literal holds hundreds of commas, so the VALUES list cannot be
# split on commas until the geometry is masked out. WKT contains no single
# quotes, which makes the match unambiguous.
GEOM_EXPR_RE = re.compile(
    r"ST_SetSRID\(\s*ST_GeomFromText\('[^']*'\)\s*,\s*\d+\s*\)",
    re.IGNORECASE | re.DOTALL)


def parse_ring(wkt_body):
    pts = []
    for chunk in wkt_body.split(","):
        parts = chunk.strip().split()
        if len(parts) < 2:
            return None
        pts.append((float(parts[0]), float(parts[1])))
    return pts


def extract(sql, table):
    """
    Return {row_id: (ring, owner_id)} for INSERTs into `table`.

    owner_id is the mine_id column where the table has one, so planted-case
    checks can be tied back to their mine.
    """
    out = {}
    pattern = re.compile(
        r"INSERT INTO " + re.escape(table) + r"\s*\((.*?)\)\s*VALUES\s*\((.*?)\);",
        re.IGNORECASE | re.DOTALL)
    for m in pattern.finditer(sql):
        cols = [c.strip() for c in m.group(1).split(",")]
        values = m.group(2)
        wkt = WKT_RE.search(values)
        if not wkt:
            continue
        ring = parse_ring(wkt.group(1))
        if ring is None:
            continue
        head = [c.strip() for c in GEOM_EXPR_RE.sub("GEOM", values).split(",")]
        try:
            row_id = int(head[0])
        except ValueError:
            continue
        owner = None
        if "mine_id" in cols:
            idx = cols.index("mine_id")
            try:
                owner = int(head[idx])
            except (ValueError, IndexError):
                owner = None
        # is_current matters for boundaries: only the current one is the
        # sanctioned footprint everything else is compared against.
        current = True
        if "is_current" in cols:
            idx = cols.index("is_current")
            current = head[idx].lower() == "true" if idx < len(head) else True
        out[row_id] = (ring, owner, current)
    return out


def cheat_ids(sql, header):
    """Pull the mine ids listed under a cheat-sheet heading."""
    ids = []
    grab = False
    for line in sql.splitlines():
        if line.startswith("-- ") and header in line:
            grab = True
            continue
        if grab:
            m = re.match(r"--\s+(\d+)\s+\S+", line)
            if m:
                ids.append(int(m.group(1)))
                continue
            m2 = re.match(r"--\s+mine (\d+) <-> mine (\d+)", line)
            if m2:
                ids.append((int(m2.group(1)), int(m2.group(2))))
                continue
            if line.startswith("--"):
                break
    return ids


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

def main():
    if not SEED_SQL.exists():
        print(f"FAIL  {SEED_SQL} not found - run generate_seed.py first")
        return 1

    raw = SEED_SQL.read_bytes()
    try:
        sql = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        print("FAIL  02_seed.sql is not valid UTF-8 — PostgreSQL will reject the")
        print(f"      whole file and the database will come up empty.  {e}")
        print("      Cause: Path.write_text() without encoding='utf-8'.")
        return 1

    failures = []
    print(f"seed file      : {SEED_SQL.name}  ({len(raw):,} bytes, valid UTF-8)")

    tables = {
        "spatial.mine_boundary":    extract(sql, "spatial.mine_boundary"),
        "spatial.working_pit":      extract(sql, "spatial.working_pit"),
        "spatial.ore_seam":         extract(sql, "spatial.ore_seam"),
        "spatial.ob_dump":          extract(sql, "spatial.ob_dump"),
        "spatial.subsidence_zone":  extract(sql, "spatial.subsidence_zone"),
        "spatial.forest_diversion": extract(sql, "spatial.forest_diversion"),
        "spatial.reference_layer":  extract(sql, "spatial.reference_layer"),
        "exploration.prospect_block": extract(sql, "exploration.prospect_block"),
    }

    # 1 + 2 — closure and simplicity across every polygon in the file
    total = 0
    for name, rows in tables.items():
        bad_close, bad_simple = [], []
        for rid, (ring, _owner, _cur) in rows.items():
            total += 1
            if ring[0] != ring[-1]:
                bad_close.append(rid)
            elif not ring_is_simple(ring):
                bad_simple.append(rid)
        # An empty table is a FAILURE, not a pass. Every table listed here is
        # seeded by the generator, so nought rows means the name no longer
        # matches the schema -- and a validator that reports "ok  0 polygons"
        # is worse than no validator, because it certifies ground it never
        # looked at. This is not hypothetical: the multi-mineral migration
        # renamed spatial.coal_seam to spatial.ore_seam, the list here was not
        # updated, and 401 seam polygons went unchecked for closure and
        # self-intersection while the run reported ok.
        empty = not rows
        status = "ok" if not (bad_close or bad_simple or empty) else "FAIL"
        print(f"  {status:<4} {name:<26} {len(rows):>4} polygons"
              f"{'  NO ROWS - table missing or renamed in the schema' if empty else ''}"
              f"{'' if status == 'ok' or empty else f'  unclosed={bad_close} self-intersecting={bad_simple}'}")
        if empty:
            failures.append(
                f"{name}: no rows extracted - the table is absent from the seed, "
                f"so nothing was validated")
        if bad_close:
            failures.append(f"{name}: unclosed rings {bad_close}")
        if bad_simple:
            failures.append(f"{name}: self-intersecting rings {bad_simple}")
    print(f"       {total} polygons checked for closure and self-intersection")
    print()

    boundaries = {}
    for rid, (ring, owner, current) in tables["spatial.mine_boundary"].items():
        if current and owner is not None:
            boundaries[owner] = ring

    # 3 — planted boundary overlaps
    pairs = [p for p in cheat_ids(sql, "Planted mine-on-mine boundary overlaps")
             if isinstance(p, tuple)]
    hit = sum(1 for a, b in pairs
              if a in boundaries and b in boundaries
              and rings_intersect(boundaries[a], boundaries[b]))
    ok = hit == len(pairs) and pairs
    print(f"  {'ok' if ok else 'FAIL'}   planted boundary overlaps      "
          f"{hit}/{len(pairs)} pairs actually intersect")
    if not ok:
        failures.append(f"planted overlaps: only {hit}/{len(pairs)} intersect")

    # 4 — planted OB dumps outside the lease
    dump_ids = [i for i in cheat_ids(sql, "Planted OB dumps outside") if isinstance(i, int)]
    dumps_by_mine = {}
    for rid, (ring, owner, _c) in tables["spatial.ob_dump"].items():
        dumps_by_mine.setdefault(owner, []).append(ring)
    hit = sum(1 for mid in dump_ids
              if mid in boundaries
              and any(any_vertex_outside(d, boundaries[mid]) for d in dumps_by_mine.get(mid, [])))
    ok = hit == len(dump_ids) and dump_ids
    print(f"  {'ok' if ok else 'FAIL'}   planted dumps outside lease    "
          f"{hit}/{len(dump_ids)} mines have a dump extending outside")
    if not ok:
        failures.append(f"planted dumps: only {hit}/{len(dump_ids)} extend outside")

    # 5 — planted pits beyond the sanctioned boundary
    pit_ids = [i for i in cheat_ids(sql, "Planted pits beyond") if isinstance(i, int)]
    pits_by_mine = {}
    for rid, (ring, owner, _c) in tables["spatial.working_pit"].items():
        pits_by_mine.setdefault(owner, []).append(ring)
    hit = sum(1 for mid in pit_ids
              if mid in boundaries
              and any(any_vertex_outside(p, boundaries[mid]) for p in pits_by_mine.get(mid, [])))
    ok = hit == len(pit_ids) and pit_ids
    print(f"  {'ok' if ok else 'FAIL'}   planted pits beyond boundary   "
          f"{hit}/{len(pit_ids)} mines have a pit extending beyond")
    if not ok:
        failures.append(f"planted pits: only {hit}/{len(pit_ids)} extend beyond")

    # 5b — and NOTHING ELSE may be beyond it.
    #
    # Every check above asks "was each planted case really planted". None of
    # them asked the reverse, so the suite passed while the seed carried a
    # seventh pit outside its boundary against six planted -- a pit slid
    # toward the line for the expansion forecast whose edge crossed a concave
    # stretch of boundary even though all its vertices were inside. A
    # generator that quietly produces an extra violation is producing a false
    # positive in every detector downstream, and that is the one failure this
    # file exists to make impossible.
    stray = sorted(mid for mid, rings in pits_by_mine.items()
                   if mid not in pit_ids and mid in boundaries
                   and any(any_vertex_outside(p, boundaries[mid]) for p in rings))
    ok = not stray
    print(f"  {'ok' if ok else 'FAIL'}   no unplanted pit violations    "
          f"{len(stray)} unexpected mines with a pit outside")
    if not ok:
        failures.append(f"unplanted pits beyond boundary: mine ids {stray}")

    # 6 — habitation inside a subsidence zone
    hab_ids = [i for i in cheat_ids(sql, "Subsidence zones with habitation inside")
               if isinstance(i, int)]
    zones_by_mine = {}
    for rid, (ring, owner, _c) in tables["spatial.subsidence_zone"].items():
        zones_by_mine.setdefault(owner, []).append(ring)
    habitations = [ring for rid, (ring, _o, _c) in tables["spatial.reference_layer"].items()
                   if _is_habitation(sql, rid)]
    hit = 0
    for mid in hab_ids:
        for z in zones_by_mine.get(mid, []):
            if any(rings_intersect(z, h) for h in habitations):
                hit += 1
                break
    ok = hit == len(hab_ids) and hab_ids
    print(f"  {'ok' if ok else 'FAIL'}   habitation in subsidence zone  "
          f"{hit}/{len(hab_ids)} zones contain a habitation")
    if not ok:
        failures.append(f"subsidence exposure: only {hit}/{len(hab_ids)} intersect")

    # --- administrative chain ------------------------------------------
    #
    # A mine names a district, a mandal and a village, and each has to sit
    # inside the one above it. Nothing checked that, and the conflict-planting
    # step moved a mine into its partner's district while leaving its mandal
    # behind: four mines were recorded in a mandal in another STATE --
    # BPT/OC/0064 in Jajpur, Odisha, with its mandal in Guntur. Every query
    # still ran, because both rows existed; it only surfaced when the platform
    # was scoped to two states and the dangling reference became a KeyError.
    mandal_district = {int(m.group(1)): int(m.group(2)) for m in re.finditer(
        r"INSERT INTO mine_master\.mandal \(id, district_id, name\) VALUES "
        r"\((\d+), (\d+),", sql)}
    village_mandal = {int(m.group(1)): int(m.group(2)) for m in re.finditer(
        r"INSERT INTO mine_master\.village \(id, mandal_id, name, population\) "
        r"VALUES \((\d+), (\d+),", sql)}
    mine_rows = [m.groups() for m in re.finditer(
        r"INSERT INTO mine_master\.mine \([^)]*\) VALUES \((\d+), '[^']*', "
        r"'([^']*)', [^,]*, [^,]*, \d+, \d+, (\d+), (\d+), (\d+),", sql)]

    if not mandal_district or not mine_rows:
        failures.append("the administrative-chain patterns matched nothing; "
                        "02_seed.sql changed shape and this check is vacuous")
    else:
        off_district = [code for _id, code, d, ma, _v in mine_rows
                        if mandal_district.get(int(ma)) != int(d)]
        off_mandal = [code for _id, code, _d, ma, v in mine_rows
                      if village_mandal.get(int(v)) != int(ma)]
        print(f"admin chain    : {len(mine_rows)} mines, "
              f"{len(mandal_district)} mandals, {len(village_mandal)} villages")
        if off_district:
            failures.append(
                f"{len(off_district)} mine(s) name a mandal in another "
                f"district: {', '.join(off_district[:5])}")
        if off_mandal:
            failures.append(
                f"{len(off_mandal)} mine(s) name a village in another "
                f"mandal: {', '.join(off_mandal[:5])}")

    print()
    if failures:
        print(f"FAILED - {len(failures)} problem(s):")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("PASSED - geometry is sound and every planted case is real.")
    return 0


_HAB_CACHE = {}


def _is_habitation(sql, rid):
    """Reference-layer rows carry their type as a literal in the INSERT."""
    if not _HAB_CACHE:
        for m in re.finditer(
                r"INSERT INTO spatial\.reference_layer\s*\((.*?)\)\s*VALUES\s*\((\d+),\s*'([a-z_]+)'",
                sql, re.IGNORECASE | re.DOTALL):
            _HAB_CACHE[int(m.group(2))] = m.group(3)
    return _HAB_CACHE.get(rid) == "habitation"


if __name__ == "__main__":
    sys.exit(main())
