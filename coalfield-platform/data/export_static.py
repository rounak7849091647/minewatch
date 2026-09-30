#!/usr/bin/env python3
"""
Export the whole API as static JSON, for hosting with no server at all.

WHY THIS EXISTS. Cloudflare Pages/Workers cannot run this stack: Workers are
V8 isolates, so there is no PostgreSQL, no PostGIS, and no Python with Shapely
or psycopg. D1 is SQLite with no spatial extension. Rather than rewrite the
spatial engine to fit the host, note that the demonstration dataset is
synthetic and never changes — so every response can be computed once, here,
and served as a file.

WHAT STAYS DYNAMIC. Two endpoints take free parameters and cannot be
enumerated:

  * scan  (any lon/lat/radius)  -> computed in the browser with Turf
  * buffer (any distance)       -> precomputed at four fixed distances, and
                                   the UI offers only those in static builds

The scan is the capability worth protecting, so it moves to the client rather
than being degraded. Its thresholds are exported to constants.json from
prospectivity.py so the Python and JavaScript cannot disagree about them.

    python data/export_static.py --out cloudflare/dist

Then build the frontend with VITE_STATIC_API=1 and copy web/dist over the top.
"""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "data"))
sys.path.insert(0, str(ROOT / "api"))

import preview_server as ps          # noqa: E402
import prospectivity as prosp        # noqa: E402

BUFFER_DISTANCES = [500, 1000, 2000, 5000]


def write(base: Path, rel: str, obj):
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, default=str, separators=(",", ":")),
                 encoding="utf-8")
    return p.stat().st_size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "cloudflare" / "dist"))
    # OGC and STAC link hrefs. Root-relative works on any host, which is the
    # right default when the deployment domain is not known at build time. A
    # STAC catalogue that will be harvested by something outside this site
    # wants absolute URLs, so pass the real origin when it is known:
    #   --base-url https://minewatch.pages.dev/api/v1/ogc
    ap.add_argument("--base-url", default="/api/v1/ogc")
    args = ap.parse_args()

    OGC_BASE = args.base_url.rstrip("/")
    STAMP = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    out = Path(args.out).resolve()
    api = out / "api" / "v1"
    if api.exists():
        # Windows keeps directory handles open behind file servers and OneDrive
        # sync, and a bare rmtree dies on them with WinError 5. Retry, then fall
        # back to emptying the tree file by file rather than aborting a build
        # over a transient lock.
        def _force(func, path, _exc):
            try:
                os.chmod(path, 0o700)
                func(path)
            except OSError:
                pass
        for attempt in range(3):
            shutil.rmtree(api, onerror=_force)
            if not api.exists():
                break
            time.sleep(0.6)
        if api.exists():
            for f in sorted(api.rglob("*"), key=lambda x: -len(x.parts)):
                try:
                    f.unlink() if f.is_file() else f.rmdir()
                except OSError:
                    pass
            print("  note: could not fully remove the old api/ tree "
                  "(a server or sync client is holding it) - files were "
                  "overwritten in place instead")

    print("building model ...", flush=True)
    M = ps.Model()
    A = ps.Api(M)
    total = 0
    files = 0

    def emit(rel, obj):
        nonlocal total, files
        total += write(out, f"api/v1/{rel}", obj)
        files += 1

    # ---- reference -----------------------------------------------------
    emit("health.json", A.health({}))
    emit("ref/states.json", A.states({}))
    emit("ref/minerals.json", A.minerals({}))
    emit("ref/districts.json", A.districts({}))
    emit("ref/areas.json", A.areas({}))
    emit("ref/grades.json", A.grades({}))
    emit("ref/companies.json", A.companies({}))
    emit("ref/roles.json", A.roles({}))
    print(f"  reference        {files} files")

    # ---- mines ---------------------------------------------------------
    emit("mines/index.json", A.mines({"limit": "2000"}))
    for mid in sorted(M.mines):
        emit(f"mines/{mid}.json", A.mine_detail(mid))
        emit(f"boundary-versions/{mid}.json", A.boundary_versions_geojson(mid))
    for mid in M.mines:
        emit(f"mines/{mid}/pit-history.json", A.pit_history(mid))
    print(f"  mines            {len(M.mines)} detail + {len(M.mines)} version sets "
          f"+ {len(M.mines)} pit histories")

    # ---- layers --------------------------------------------------------
    emit("layers/mines.json", A.mines_geojson({}))
    for lt in ("forest", "eco_sensitive", "water_body", "habitation", "railway"):
        emit(f"layers/reference-{lt}.json", A.reference_geojson(lt))
    emit("layers/pits.json", A.pits_geojson({}))
    emit("layers/dumps.json", A.dumps_geojson({}))
    emit("layers/subsidence.json", A.subsidence_geojson({}))
    emit("layers/seams.json", A.seams_geojson({}))
    emit("layers/change.json", A.change_layer({}))
    emit("layers/change-outside.json", A.change_outside_layer({}))
    emit("layers/blocks.json", A.blocks_geojson({}))
    emit("layers/boreholes.json", A.boreholes_geojson({}))
    print("  layers           14 files")

    # ---- analysis ------------------------------------------------------
    emit("analysis/overlap.json", A.overlap({}))
    emit("analysis/overlap.geo.json", A.overlap_geojson({}))
    emit("analysis/proximity.json", A.proximity({"only_encroaching": "true"}))
    emit("analysis/dump-outside.json", A.dump_outside({}))
    emit("analysis/dump-outside.geo.json", A.dump_outside_geojson({}))
    emit("analysis/pit-beyond.json", A.pit_beyond({}))
    emit("analysis/pit-beyond.geo.json", A.pit_beyond_geojson({}))
    emit("analysis/forest-violation.json", A.forest_violation({}))
    emit("analysis/forest-violation.geo.json", A.forest_violation_geojson({}))
    emit("analysis/subsidence-exposure.json", A.subsidence_exposure({}))
    print("  analysis         10 files")

    # ---- buffers at fixed distances ------------------------------------
    n_buf = 0
    for mid in sorted(M.mines):
        for d in BUFFER_DISTANCES:
            emit(f"buffer/{mid}-{d}.json",
                 A.buffer({"mine_id": str(mid), "distance_m": str(d)}))
            n_buf += 1
    print(f"  buffers          {n_buf} files ({len(BUFFER_DISTANCES)} distances x {len(M.mines)} mines)")

    # ---- MIS / analytics -----------------------------------------------
    emit("mis/summary.json", A.summary({}))
    emit("analytics/production-anomalies.json", A.production_anomalies({"threshold": "3.5"}))
    emit("analytics/stripping-anomalies.json", A.stripping_anomalies({}))
    emit("analytics/grade-slippage.json", A.grade_slippage({}))
    emit("analytics/risk-watchlist.json", A.watchlist({}))
    emit("analytics/despatch-reconciliation.json", A.reconciliation({}))
    emit("analytics/volumetrics.json", A.volumetrics({}))
    emit("analytics/pit-expansion.json", A.pit_expansion({}))
    emit("analytics/pit-volumetry.json", A.pit_volumetry({}))
    emit("analytics/change-alerts.json", A.change_alerts({}))
    emit("documents/discrepancies.json", A.doc_discrepancies({}))
    emit("documents/coverage.json", A.doc_coverage({}))
    # Page index for browser-side search. Lower-cased text only, which is all
    # the matcher needs and keeps the payload down.
    emit("documents/page-index.json", {
        "unreadable_pages": sum(1 for pg in M.doc_pages if not pg.get("text")),
        "pages": [{
            "d": pg["document_id"], "p": pg["page_no"],
            "m": M.docs_by_id[pg["document_id"]]["mine_id"],
            "c": M.mines[M.docs_by_id[pg["document_id"]]["mine_id"]]["mine_code"],
            "g": M.docs_by_id[pg["document_id"]]["category"],
            "t": pg["text"].lower(),
        } for pg in M.doc_pages if pg.get("text")],
    })
    emit("analytics/expiring.json", A.expiring({"days": "730"}))
    emit("analytics/clearance-expiry.json", A.clearance_expiry({"days": "365"}))
    print("  analytics        10 files")

    # ---- exploration ----------------------------------------------------
    emit("exploration/prospectivity.json", A.prospectivity({}))
    for b in M.blocks:
        emit(f"exploration/blocks/{b['id']}.json", A.block_assess(b["id"]))
    print(f"  exploration      1 + {len(M.blocks)} block assessments")

    # Raw geometry the browser needs to run a scan without a server, plus the
    # scoring thresholds. Exported from prospectivity.py rather than retyped in
    # JavaScript: the logic is ported, the numbers must not be.
    # A sweep is a systematic grid, so unlike the free-parameter point scan it
    # can be enumerated. One per district at the default cell size.
    for d in M.districts.values():
        emit(f"exploration/sweep-{d['id']}.json",
             A.sweep({"district_id": str(d["id"]), "cell_km": "2"}))
    print(f"  sweeps           {len(M.districts)} districts")

    emit("exploration/constants.json", {
        "COAL_DENSITY_T_PER_M3": prosp.COAL_DENSITY_T_PER_M3,
        "RECOVERY_OPENCAST": prosp.RECOVERY_OPENCAST,
        "RECOVERY_UNDERGROUND": prosp.RECOVERY_UNDERGROUND,
        "SPACING_PROVED_M": prosp.SPACING_PROVED_M,
        "SPACING_INDICATED_M": prosp.SPACING_INDICATED_M,
        "SPACING_INFERRED_M": prosp.SPACING_INFERRED_M,
        "DEPTH_OPENCAST_M": prosp.DEPTH_OPENCAST_M,
        "DEPTH_UNDERGROUND_M": prosp.DEPTH_UNDERGROUND_M,
        "SR_VIABLE": prosp.SR_VIABLE,
        "SR_MARGINAL": prosp.SR_MARGINAL,
        "MIN_WORKABLE_SEAM_M": prosp.MIN_WORKABLE_SEAM_M,
        "MIN_BOREHOLES": prosp.MIN_BOREHOLES,
        "INFLUENCE_FRACTION": prosp.INFLUENCE_FRACTION,
        "INFLUENCE_MIN_M": prosp.INFLUENCE_MIN_M,
        "INFLUENCE_MAX_M": prosp.INFLUENCE_MAX_M,
        "INFLUENCE_DEFAULT_M": prosp.INFLUENCE_DEFAULT_M,
        "HABITATION_STANDOFF_M": 200,
        "HARD_LAYERS": ["lease", "eco_sensitive", "water_body", "habitation"],
        # Per-mineral constants. The scalars above are coal's and remain the
        # fallback; without this map the browser scan would apply coal's 1.35
        # density and 12.0 stripping threshold to iron ore and laterite, which
        # is a 2x error in tonnage and turns a marginal quarry into a prime
        # one. The live API already scores per mineral -- this is what lets
        # the serverless build agree with it instead of quietly disagreeing.
        "MINERALS": {str(mn["id"]): {
            "id": mn["id"], "name": mn["name"], "unit": mn["unit"],
            "density_t_per_m3": float(mn["density_t_per_m3"]),
            "recovery_opencast": float(mn["recovery_opencast"]),
            "recovery_underground": float(mn["recovery_underground"]),
            "min_workable_m": float(mn["min_workable_m"]),
            "sr_viable": float(mn["sr_viable"]) if mn["sr_viable"] else None,
            "sr_marginal": float(mn["sr_marginal"]) if mn["sr_marginal"] else None,
            "quality_label": mn["quality_label"],
            "quality_unit": mn["quality_unit"],
        } for mn in M.minerals.values()},
    })

    # Borehole logs with their seam rollups, so a browser-side scan can
    # recompute net coal, depth and weighted GCV for whatever it encircles.
    # M.blocks is a list, so blocks[block_id] is positional and off by one --
    # it would have handed most holes the neighbouring block's mineral and only
    # failed loudly on the last one.
    block_mineral = {bl["id"]: bl["mineral_id"] for bl in M.blocks}

    emit("exploration/borehole-index.json", [{
        "id": b["id"], "bh_code": b["bh_code"], "block_id": b["block_id"],
        "lon": b["geom"].x, "lat": b["geom"].y,
        "mineral_id": block_mineral.get(b["block_id"]),
        "mineralised": bool(b["mineralised"]),
        "net_thickness_m": round(b["net_thickness_m"], 3),
        "first_seam_depth_m": (round(b["first_seam_depth_m"], 2)
                               if b["first_seam_depth_m"] else None),
        "weighted_quality": round(b["weighted_quality"]) if b["weighted_quality"] else None,
        "total_depth_m": float(b["total_depth_m"]),
        "seams": len(b["seams"]),
    } for b in M.boreholes])

    # Constraint geometry, flattened: leases plus the reference layers that
    # bear on availability. One file, so a scan is one fetch.
    cons = []
    for mid, bnd in M.current_boundary.items():
        cons.append({"kind": "lease", "id": mid,
                     "name": M.mines[mid]["mine_code"],
                     "geometry": ps.gj(bnd["geom2d"])})
    for rl in M.reference:
        if rl["layer_type"] in ("forest", "eco_sensitive", "water_body", "habitation"):
            cons.append({"kind": rl["layer_type"], "id": rl["id"],
                         "name": rl["name"], "geometry": ps.gj(rl["geom"])})
    emit("exploration/constraints.json", cons)

    # ------------------------------------------------------------------
    # OGC API - Features + STAC, pre-rendered.
    #
    # A read-only OGC API is a set of documents, so it exports to files
    # exactly. Two things cannot survive the trip and are handled honestly
    # rather than faked:
    #
    #   * server-side paging over arbitrary limit/offset. Each collection is
    #     written whole, so numberMatched really does equal numberReturned
    #     and no paging link points at a URL that would 404.
    #   * STAC search, which is a query interface. It returns the complete
    #     item set and says so, instead of looking like it applied filters.
    #
    # Files are written with a .json suffix; _redirects rewrites the clean
    # spec URLs onto them, because Cloudflare Pages matches static paths
    # exactly and will not resolve /conformance to conformance.json by
    # itself.
    # ------------------------------------------------------------------
    import ogc

    def rows_for(c):
        src = getattr(M, c["source"], None) or []
        return list(src.values()) if isinstance(src, dict) else list(src)

    def geom_for(c, row):
        g = row.get(c["geom"])
        return g if g is not None else row.get("geom")

    def props_for(c, row):
        d = {}
        for k in c["props"]:
            v = row.get(k)
            if hasattr(v, "isoformat"):
                v = v.isoformat()
            d[k] = v
        return d

    def extent_of(c, rows):
        boxes = [geom_for(c, x).bounds for x in rows if geom_for(c, x) is not None]
        bbox = None
        if boxes:
            bbox = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes))
        interval = None
        tkey = c.get("temporal")
        if tkey:
            skey = c.get("temporal_start") or tkey
            starts = sorted(str(x[skey]) for x in rows if x.get(skey))
            ends = sorted(str(x[tkey]) for x in rows if x.get(tkey))
            if starts and ends:
                interval = (ogc._iso(starts[0]), ogc._iso(ends[-1]))
        return bbox, interval

    emit("ogc/index.json", ogc.landing(
        OGC_BASE, "MineWatch OGC API - Features",
        "Mineral monitoring reference data for Telangana, Odisha and Andhra "
        "Pradesh. Synthetic demonstration data throughout."))
    emit("ogc/conformance.json", ogc.conformance())
    # service-desc in the landing page points here, and the oas30 conformance
    # class is only honest if this actually exists.
    emit("ogc/api.json", ogc.openapi(OGC_BASE, "MineWatch OGC API - Features"))

    col_docs = []
    n_items = 0
    for c in ogc.COLLECTIONS:
        rows = rows_for(c)
        bbox, interval = extent_of(c, rows)
        doc = ogc.collection_doc(c, OGC_BASE, count=len(rows), bbox=bbox,
                                 interval=interval)
        col_docs.append(doc)
        emit(f"ogc/collections/{c['id']}.json", doc)

        feats = [ogc.feature(c["id"], x[c["id_col"]], ps.gj(geom_for(c, x)),
                             props_for(c, x), OGC_BASE) for x in rows]
        emit(f"ogc/collections/{c['id']}/items.json", {
            "type": "FeatureCollection", "features": feats,
            "numberMatched": len(feats), "numberReturned": len(feats),
            "timeStamp": STAMP,
            "links": [
                ogc.link("self", f"{OGC_BASE}/collections/{c['id']}/items",
                         "application/geo+json"),
                ogc.link("collection", f"{OGC_BASE}/collections/{c['id']}"),
                ogc.link("root", f"{OGC_BASE}/"),
            ]})
        for f in feats:
            emit(f"ogc/collections/{c['id']}/items/{f['id']}.json", f)
        n_items += len(feats)

    emit("ogc/collections.json", ogc.collections_doc(OGC_BASE, col_docs))

    # ---- STAC over the change-detection products
    ch = ogc.BY_ID["change-detections"]
    ch_rows = rows_for(ch)
    cbbox, cinterval = extent_of(ch, ch_rows)

    emit("ogc/stac/index.json", ogc.stac_catalog(
        OGC_BASE, "MineWatch change-detection catalogue",
        "Surface change products derived from paired scenes over monitored "
        "mining leases."))
    stac_col = ogc.stac_collection(OGC_BASE, bbox=cbbox, interval=cinterval,
                                   count=len(ch_rows))
    SC = ogc.STAC_COLLECTION_ID
    emit(f"ogc/stac/collections/{SC}.json", stac_col)
    emit("ogc/stac/collections.json", {
        "collections": [stac_col],
        "links": [ogc.link("self", f"{OGC_BASE}/stac/collections"),
                  ogc.link("root", f"{OGC_BASE}/stac")]})

    stac_feats = [ogc.stac_item(x, ps.gj(x["geom"]), x["geom"].bounds, OGC_BASE,
                                mine_code=M.mines[x["mine_id"]]["mine_code"])
                  for x in ch_rows]
    stac_items = {
        "type": "FeatureCollection", "stac_version": ogc.STAC_VERSION,
        "features": stac_feats, "numberMatched": len(stac_feats),
        "numberReturned": len(stac_feats),
        "links": [
            ogc.link("self", f"{OGC_BASE}/stac/collections/{SC}/items",
                     "application/geo+json"),
            ogc.link("root", f"{OGC_BASE}/stac")]}
    emit(f"ogc/stac/collections/{SC}/items.json", stac_items)
    for f in stac_feats:
        emit(f"ogc/stac/collections/{SC}/items/{f['id']}.json", f)
    emit("ogc/stac/search.json", dict(
        stac_items,
        links=stac_items["links"] + [ogc.link(
            "canonical", f"{OGC_BASE}/stac/collections/{SC}/items",
            title="Static deployment: query parameters are NOT applied - "
                  "this is the complete item set")]))

    print(f"  ogc + stac      {len(ogc.COLLECTIONS)} collections, "
          f"{n_items} features, {len(stac_feats)} STAC items")

    emit("grades-index.json", [{
        "id": g["id"], "code": g["code"], "mineral_id": g["mineral_id"],
        "quality_min": g["quality_min"], "quality_max": g["quality_max"],
        "basic_price": float(g["basic_price"]),
    } for g in sorted(M.grades.values(),
                      key=lambda x: (x["mineral_id"], x["quality_min"]))])

    print(f"\n  {files} files, {total / 1e6:.1f} MB")
    print(f"  written to {out}")
    print("\nnext:")
    print("  cd web && VITE_STATIC_API=1 npm run build -- --outDir dist-static")
    print(f"  cp -r web/dist-static/* {out}/")
    print(f"  npx wrangler pages deploy {out} --project-name minewatch")


if __name__ == "__main__":
    main()
