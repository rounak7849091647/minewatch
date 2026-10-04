"""
OGC API - Features and STAC: the catalogue, defined once.

WHY THIS MODULE EXISTS. Three things serve this data -- the PostGIS API, the
preview server, and the static export for Cloudflare. When the multi-mineral
migration went in, the grade contract was updated in one of them and not the
others, and the result was a mine panel reading "undefined-5200 kcal/kg" and a
browser scan pricing limestone off a chromite band. Nothing caught it because
each implementation was internally consistent.

So the collection catalogue, the conformance list and the document builders
live here and are imported by all three. A collection added here appears in
every backend or in none of them. This is the same arrangement prospectivity.py
has, for the same reason.

WHAT IS IMPLEMENTED. OGC API - Features Part 1 (Core), which is the JSON-native
successor to WFS: a landing page, a conformance declaration, a collection list,
and paged GeoJSON item access with bbox and property filtering. The existing
GeoServer WMS/WFS stays exactly where it is -- this sits beside it, because
tenders increasingly ask for both and they answer different questions.

Plus a STAC catalogue over the change-detection products, so the imagery
analysis is discoverable by anything that speaks STAC rather than only by this
portal's own UI.

WHAT IS DELIBERATELY NOT IMPLEMENTED. Parts 2-5 (CRS negotiation, CQL2
filtering, transactions). Core plus GeoJSON is what a read-only reference
service needs, and claiming conformance to a class that is not actually
implemented is worse than not claiming it -- a validator will catch it and the
claim is then a defect rather than a feature.
"""

# --------------------------------------------------------------------------
# Conformance
#
# Every URI here is a promise a validator will test. Only classes that are
# genuinely implemented are listed.
# --------------------------------------------------------------------------
CONFORMANCE = [
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core",
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/oas30",
    "http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/geojson",
]

STAC_VERSION = "1.0.0"
STAC_CONFORMANCE = [
    "https://api.stacspec.org/v1.0.0/core",
    "https://api.stacspec.org/v1.0.0/collections",
    "https://api.stacspec.org/v1.0.0/ogcapi-features",
] + CONFORMANCE

DEFAULT_LIMIT = 100
MAX_LIMIT = 5000


def _c(cid, title, description, *, source, table, geom="geom", id_col="id",
       props, temporal=None, temporal_start=None, keywords=(),
       sql_geom="ST_Force2D(geom)", sql_where=None):
    return {
        "id": cid, "title": title, "description": description,
        "source": source,      # attribute on the preview server's Model
        "table": table,        # schema-qualified table for the SQL backend
        "geom": geom,          # dict key on the preview server's rows
        # The SQL backend needs an expression, not a key: `geom2d` is a
        # Shapely-side convenience and ST_Force2D is its SQL equivalent. A
        # row filter is needed where the two backends see different sets --
        # mine-boundaries is versioned and only the current one is served.
        "sql_geom": sql_geom,
        "sql_where": sql_where,
        "id_col": id_col,
        "props": list(props),  # property names, in output order
        # `temporal` is the instant, or the END of an interval when
        # `temporal_start` is also set. A collection extent has to cover its
        # own items: computing it from the end date alone gave an extent
        # beginning after some items had already started, and a client that
        # pre-filters on the collection extent would drop them.
        "temporal": temporal,
        "temporal_start": temporal_start,
        "keywords": list(keywords),
    }


# --------------------------------------------------------------------------
# The catalogue.
#
# Every collection is something a regulator would reasonably want to pull into
# their own GIS. Internal scratch geometry is not exposed.
# --------------------------------------------------------------------------
COLLECTIONS = [
    _c("mine-boundaries", "Mine lease boundaries",
       "Sanctioned lease extents. Only the current version of each boundary is "
       "served; superseded versions are available through the portal's own "
       "history endpoint because they are a different question.",
       source="current_boundary", table="spatial.mine_boundary",
       geom="geom2d", sql_where="is_current",
       props=["mine_id", "survey_date", "source", "accuracy_m", "quality"],
       temporal="survey_date",
       keywords=["mining", "lease", "cadastre"]),

    _c("working-pits", "Surveyed working pits",
       "Excavation extents as surveyed, with mean and maximum depth. The plan "
       "area and the depth together are what the volumetric reconciliation "
       "runs on.",
       source="pits", table="spatial.working_pit", geom="geom2d",
       props=["mine_id", "survey_date", "source", "mean_depth_m",
              "max_depth_m", "surface_rl_m"],
       temporal="survey_date",
       keywords=["mining", "excavation", "pit"]),

    _c("ob-dumps", "Overburden dumps",
       "Waste rock dumps, with height, slope and stability rating.",
       source="dumps", table="spatial.ob_dump",
       props=["mine_id", "dump_name", "dump_type", "height_m", "slope_deg",
              "stability", "reclaimed"],
       keywords=["mining", "overburden", "waste"]),

    _c("subsidence-zones", "Subsidence zones",
       "Ground movement over underground workings. Sensitive: these polygons "
       "describe risk to inhabited land.",
       source="subsidence", table="spatial.subsidence_zone",
       props=["mine_id", "risk_level", "max_subsidence_m", "monitored_since",
              "last_survey"],
       temporal="last_survey",
       keywords=["mining", "subsidence", "hazard"]),

    _c("forest-diversions", "Forest diversion orders",
       "Land diverted under the Forest (Conservation) Act, with the proposal "
       "number and the stage reached. Absence of a polygon here is what makes "
       "forest worked without diversion detectable.",
       source="diversions", table="spatial.forest_diversion",
       props=["mine_id", "proposal_no", "stage", "diverted_ha", "ca_land_ha",
              "approved_on"],
       temporal="approved_on",
       keywords=["forest", "clearance", "statutory"]),

    _c("reference-layers", "Reference layers",
       "Forest, eco-sensitive zones, water bodies and habitation -- the "
       "constraint geometry every availability calculation is run against.",
       source="reference", table="spatial.reference_layer",
       props=["layer_type", "name", "source", "is_sensitive"],
       keywords=["constraints", "environment", "protected areas"]),

    _c("prospect-blocks", "Prospect blocks",
       "Delineated exploration blocks, each carrying the mineral it is "
       "prospective for.",
       source="blocks", table="exploration.prospect_block",
       props=["block_code", "name", "mineral_id", "district_id", "area_id",
              "source", "delineated_on"],
       temporal="delineated_on",
       keywords=["exploration", "prospectivity"]),

    _c("boreholes", "Exploration boreholes",
       "Drill collars with total depth and whether the hole was mineralised. "
       "The evidence every resource estimate on this platform reduces to.",
       source="boreholes", table="exploration.borehole",
       props=["bh_code", "block_id", "total_depth_m", "mineralised",
              "collar_rl_m", "agency", "drilled_on"],
       temporal="drilled_on",
       keywords=["exploration", "drilling", "borehole"]),

    _c("ore-seams", "Ore seams",
       "Mapped seam extents with thickness, depth and gradient.",
       source="seams", table="spatial.ore_seam",
       props=["mine_id", "seam_name", "thickness_m", "depth_m",
              "gradient_deg", "workable", "grade_id"],
       keywords=["geology", "seam", "resource"]),

    _c("change-detections", "Detected surface change",
       "Vectorised vegetation-index change between two dates, corrected for "
       "the scene-wide seasonal shift. Change inside a lease is expected; the "
       "outside_boundary_ha figure is the part that is not.",
       source="changes", table="spatial.change_detection",
       props=["mine_id", "from_date", "to_date", "sensor", "index_used",
              "threshold", "scene_shift", "changed_pixels", "change_ha",
              "outside_boundary_ha"],
       temporal="to_date", temporal_start="from_date",
       keywords=["remote sensing", "change detection", "monitoring"]),
]

BY_ID = {c["id"]: c for c in COLLECTIONS}

# STAC is served over this one, because a change detection is genuinely a
# processed product derived from a dated scene pair.
STAC_COLLECTION_ID = "change-detection"


def link(rel, href, type_="application/json", title=None):
    d = {"rel": rel, "href": href, "type": type_}
    if title:
        d["title"] = title
    return d


def landing(base, title, description):
    """OGC API - Features landing page."""
    return {
        "title": title,
        "description": description,
        "links": [
            link("self", f"{base}/", title="This document"),
            link("conformance", f"{base}/conformance",
                 title="Conformance classes implemented by this server"),
            link("data", f"{base}/collections", title="Feature collections"),
            link("service-desc", f"{base}/api",
                 "application/vnd.oai.openapi+json;version=3.0",
                 title="API definition"),
            link("child", f"{base}/stac", title="STAC catalogue"),
        ],
    }


def conformance():
    return {"conformsTo": CONFORMANCE}


def collection_doc(c, base, *, count=None, bbox=None, interval=None):
    """
    One collection's metadata document.

    An extent is only reported when it has actually been computed. Emitting the
    whole-world bbox as a placeholder would make every collection look like it
    covers the planet, and a client choosing what to fetch would be misled by
    it.
    """
    doc = {
        "id": c["id"],
        "title": c["title"],
        "description": c["description"],
        "keywords": c["keywords"],
        "itemType": "feature",
        "crs": ["http://www.opengis.net/def/crs/OGC/1.3/CRS84"],
        "links": [
            link("self", f"{base}/collections/{c['id']}", title=c["title"]),
            link("items", f"{base}/collections/{c['id']}/items",
                 "application/geo+json", title=f"{c['title']} as GeoJSON"),
            link("root", f"{base}/", title="Landing page"),
        ],
    }
    extent = {}
    if bbox:
        extent["spatial"] = {
            "bbox": [list(bbox)],
            "crs": "http://www.opengis.net/def/crs/OGC/1.3/CRS84",
        }
    if interval:
        extent["temporal"] = {
            "interval": [list(interval)],
            "trs": "http://www.opengis.net/def/uom/ISO-8601/0/Gregorian",
        }
    if extent:
        doc["extent"] = extent
    if count is not None:
        doc["itemCount"] = count
    return doc


def collections_doc(base, docs):
    return {
        "links": [
            link("self", f"{base}/collections", title="Feature collections"),
            link("root", f"{base}/", title="Landing page"),
        ],
        "collections": docs,
    }


def feature(cid, fid, geometry, properties, base):
    return {
        "type": "Feature",
        "id": fid,
        "geometry": geometry,
        "properties": properties,
        "links": [
            link("self", f"{base}/collections/{cid}/items/{fid}",
                 "application/geo+json"),
            link("collection", f"{base}/collections/{cid}"),
        ],
    }


def item_collection(cid, features, base, *, matched, returned, limit, offset,
                    query=""):
    """
    A page of features.

    numberMatched is the size of the whole filtered set and numberReturned is
    the size of this page. Reporting the page size as both -- which is the easy
    mistake -- tells a client harvesting the collection that it has everything
    after the first request.
    """
    sep = "&" if query else ""
    links = [
        link("self", f"{base}/collections/{cid}/items?{query}{sep}"
                     f"limit={limit}&offset={offset}", "application/geo+json"),
        link("collection", f"{base}/collections/{cid}"),
        link("root", f"{base}/"),
    ]
    if offset + returned < matched:
        links.append(link("next", f"{base}/collections/{cid}/items?{query}{sep}"
                                  f"limit={limit}&offset={offset + limit}",
                          "application/geo+json"))
    if offset > 0:
        links.append(link("prev", f"{base}/collections/{cid}/items?{query}{sep}"
                                  f"limit={limit}&offset={max(0, offset - limit)}",
                          "application/geo+json"))
    return {
        "type": "FeatureCollection",
        "features": features,
        "numberMatched": matched,
        "numberReturned": returned,
        "links": links,
        "timeStamp": None,   # filled by the caller that knows the clock
    }


def parse_bbox(raw):
    """
    'minLon,minLat,maxLon,maxLat' -> tuple, or None.

    Returns None rather than raising on nonsense, because a malformed bbox
    should narrow nothing rather than 500 the request.
    """
    if not raw:
        return None
    try:
        parts = [float(v) for v in str(raw).split(",")]
    except ValueError:
        return None
    if len(parts) == 6:                      # 3D bbox: drop the height terms
        parts = [parts[0], parts[1], parts[3], parts[4]]
    if len(parts) != 4:
        return None
    x1, y1, x2, y2 = parts
    return (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def parse_limit(raw, default=DEFAULT_LIMIT):
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_LIMIT, n))


def parse_offset(raw):
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


# --------------------------------------------------------------------------
# STAC
# --------------------------------------------------------------------------
def stac_catalog(base, title, description):
    return {
        "type": "Catalog",
        "stac_version": STAC_VERSION,
        "id": "minewatch",
        "title": title,
        "description": description,
        "conformsTo": STAC_CONFORMANCE,
        "links": [
            link("self", f"{base}/stac"),
            link("root", f"{base}/stac"),
            link("data", f"{base}/stac/collections"),
            link("search", f"{base}/stac/search", title="STAC item search"),
            link("child", f"{base}/stac/collections/{STAC_COLLECTION_ID}",
                 title="Change detection products"),
            link("service-desc", f"{base}/",
                 title="OGC API - Features landing page"),
        ],
    }


def stac_collection(base, *, bbox=None, interval=None, count=None):
    """
    The change-detection product collection.

    The description states that the source imagery is synthetic. A STAC
    catalogue is machine-readable metadata that travels away from this portal,
    and a downstream consumer has no other way to find that out.
    """
    return {
        "type": "Collection",
        "stac_version": STAC_VERSION,
        "id": STAC_COLLECTION_ID,
        "title": "Surface change detection products",
        "description":
            "Vectorised surface change derived by differencing a vegetation "
            "index between two dates and removing the scene-wide seasonal "
            "shift before thresholding. NOTE: this demonstration runs the real "
            "pipeline over SYNTHETIC Sentinel-2 imagery; the geometry, "
            "thresholds and areas are computed, but the pixels are generated. "
            "Do not treat these as observations of the actual ground.",
        "license": "proprietary",
        "keywords": ["change detection", "mining", "NDVI", "monitoring"],
        "providers": [{
            "name": "MineWatch demonstration platform",
            "roles": ["processor", "host"],
        }],
        "extent": {
            "spatial": {"bbox": [list(bbox)] if bbox else [[-180, -90, 180, 90]]},
            "temporal": {"interval": [list(interval) if interval
                                      else [None, None]]},
        },
        "summaries": {
            "platform": ["sentinel-2"],
            "instruments": ["msi"],
        },
        "itemCount": count,
        "links": [
            link("self", f"{base}/stac/collections/{STAC_COLLECTION_ID}"),
            link("root", f"{base}/stac"),
            link("parent", f"{base}/stac"),
            link("items", f"{base}/stac/collections/{STAC_COLLECTION_ID}/items",
                 "application/geo+json"),
        ],
    }


def stac_item(row, geometry, bbox, base, *, mine_code=None):
    """
    One change detection as a STAC Item.

    datetime is null with start/end set, which is the correct STAC encoding for
    a product derived from an interval rather than an instant. Putting the end
    date in datetime would make a temporal search for the acquisition window
    miss it.
    """
    fid = row["id"]
    start = _iso(row.get("from_date"))
    end = _iso(row.get("to_date"))
    props = {
        "datetime": None,
        "start_datetime": start,
        "end_datetime": end,
        "platform": "sentinel-2",
        "instruments": ["msi"],
        "constellation": "sentinel-2",
        "mine:id": row.get("mine_id"),
        "mine:code": mine_code,
        "change:index": row.get("index_used"),
        "change:threshold": _num(row.get("threshold")),
        "change:scene_shift": _num(row.get("scene_shift")),
        "change:pixels": row.get("changed_pixels"),
        "change:area_ha": _num(row.get("change_ha")),
        "change:outside_boundary_ha": _num(row.get("outside_boundary_ha")),
        "processing:level": "L3",
        "processing:software": {"minewatch-change-detection": "1.0"},
    }
    return {
        "type": "Feature",
        "stac_version": STAC_VERSION,
        "id": f"change-{fid}",
        "collection": STAC_COLLECTION_ID,
        "geometry": geometry,
        "bbox": list(bbox) if bbox else None,
        "properties": props,
        "assets": {
            "geometry": {
                "href": f"{base}/collections/change-detections/items/{fid}",
                "type": "application/geo+json",
                "title": "Change polygon as OGC API - Features",
                "roles": ["data"],
            },
        },
        "links": [
            link("self",
                 f"{base}/stac/collections/{STAC_COLLECTION_ID}/items/change-{fid}",
                 "application/geo+json"),
            link("parent", f"{base}/stac/collections/{STAC_COLLECTION_ID}"),
            link("collection", f"{base}/stac/collections/{STAC_COLLECTION_ID}"),
            link("root", f"{base}/stac"),
        ],
    }


def openapi(base, title, version="1.0.0"):
    """
    OpenAPI 3.0 service description.

    This exists because CONFORMANCE claims the `oas30` class, and that claim
    is only true if a definition is actually served at the service-desc link.
    A validator checks it, so an unbacked claim is a defect rather than a
    feature -- which is the whole reason Parts 2-5 are not claimed.

    It is generated from the same COLLECTIONS list the endpoints are, so a
    collection cannot appear in one and not the other.
    """
    def _p(name, where, desc, schema, example=None):
        d = {"name": name, "in": where, "description": desc,
             "required": where == "path", "schema": schema}
        if example is not None:
            d["example"] = example
        return d

    limit = _p("limit", "query", "Maximum features per page.",
               {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT,
                "default": DEFAULT_LIMIT})
    offset = _p("offset", "query", "Features to skip before the page starts.",
                {"type": "integer", "minimum": 0, "default": 0})
    bbox = _p("bbox", "query",
              "minLon,minLat,maxLon,maxLat in CRS84. A malformed value "
              "narrows nothing rather than failing the request.",
              {"type": "string"}, "77.5,17.0,81.5,19.5")

    ok_json = {"200": {"description": "OK", "content": {
        "application/json": {"schema": {"type": "object"}}}}}
    ok_geo = {"200": {"description": "OK", "content": {
        "application/geo+json": {"schema": {"type": "object"}}}},
        "404": {"description": "Collection or feature not found"}}

    paths = {
        "/": {"get": {"summary": "Landing page", "operationId": "getLandingPage",
                      "tags": ["Capabilities"], "responses": ok_json}},
        "/conformance": {"get": {
            "summary": "Conformance classes implemented",
            "operationId": "getConformance", "tags": ["Capabilities"],
            "responses": ok_json}},
        "/collections": {"get": {
            "summary": "Feature collections offered",
            "operationId": "getCollections", "tags": ["Capabilities"],
            "responses": ok_json}},
    }

    ids = [c["id"] for c in COLLECTIONS]
    cid_param = _p("collectionId", "path", "Collection identifier.",
                   {"type": "string", "enum": ids})

    paths["/collections/{collectionId}"] = {"get": {
        "summary": "Describe one collection", "operationId": "describeCollection",
        "tags": ["Capabilities"], "parameters": [cid_param],
        "responses": ok_json}}

    # Every declared property is filterable by exact match. Listing them here
    # is what makes the filter discoverable rather than folklore.
    prop_params = []
    seen = set()
    for c in COLLECTIONS:
        for k in c["props"]:
            if k in seen:
                continue
            seen.add(k)
            prop_params.append(_p(
                k, "query",
                f"Exact-match filter on `{k}` (collections that declare it).",
                {"type": "string"}))

    paths["/collections/{collectionId}/items"] = {"get": {
        "summary": "Fetch features", "operationId": "getFeatures",
        "tags": ["Data"],
        "parameters": [cid_param, limit, offset, bbox] + prop_params,
        "responses": ok_geo}}

    paths["/collections/{collectionId}/items/{featureId}"] = {"get": {
        "summary": "Fetch a single feature", "operationId": "getFeature",
        "tags": ["Data"],
        "parameters": [cid_param,
                       _p("featureId", "path", "Feature identifier.",
                          {"type": "string"})],
        "responses": ok_geo}}

    for path, summary, op in (
        ("/stac", "STAC catalogue root", "getStacRoot"),
        ("/stac/collections", "STAC collections", "getStacCollections"),
        ("/stac/search", "Search STAC items", "getStacSearch"),
    ):
        paths[path] = {"get": {
            "summary": summary, "operationId": op, "tags": ["STAC"],
            "parameters": ([bbox, limit,
                            _p("datetime", "query",
                               "RFC 3339 instant or interval; either end may "
                               "be open with '..'.", {"type": "string"},
                               "2026-01-01/2026-12-31")]
                           if op == "getStacSearch" else []),
            "responses": ok_json}}

    return {
        "openapi": "3.0.3",
        "info": {
            "title": title,
            "version": version,
            "description":
                "OGC API - Features Part 1 (Core) over mineral monitoring "
                "reference data, plus a STAC catalogue of change-detection "
                "products. All data is synthetic demonstration data.",
        },
        "servers": [{"url": base}],
        "tags": [{"name": "Capabilities"}, {"name": "Data"}, {"name": "STAC"}],
        "paths": paths,
    }


def _iso(v):
    if v is None:
        return None
    s = str(v)
    return s if "T" in s else f"{s}T00:00:00Z"


def _num(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else f


# ======================================================================
# OGC API - Records
#
# WHY RECORDS AND NOT CSW. The gap an evaluator names is "no catalogue", and
# the format they mean is usually CSW -- a 2007 OGC standard spoken over
# SOAP-ish XML, which GeoServer serves only with an extension this image does
# not carry. OGC API - Records is what OGC published to replace it: the same
# job, JSON over HTTP, and the same shape as the Features API already here.
# This is the same argument made for GeoPackage over Shapefile, and it is
# recorded rather than left for somebody to notice.
#
# WHAT A CATALOGUE IS FOR. Not search -- this platform has three ways to
# search already. It is for the question nobody could ask: WHAT DOES THIS
# PLATFORM PUBLISH? Ten Features collections, a STAC collection, eleven
# export datasets and the WMS/WFS layers were each discoverable only by
# knowing their own endpoint. A record names each one, says what it is, and
# links to it.
#
# EVERY RECORD IS BUILT FROM THE REGISTRY THAT SERVES THE THING. The Features
# records come from COLLECTIONS above; the export records come from the
# export registry in api/main.py. Nothing here restates a title, so a
# catalogue entry cannot describe something the platform no longer offers.
# ======================================================================

RECORDS_CONFORMANCE = [
    "http://www.opengis.net/spec/ogcapi-records-1/1.0/conf/core",
    "http://www.opengis.net/spec/ogcapi-records-1/1.0/conf/record-core",
    "http://www.opengis.net/spec/ogcapi-records-1/1.0/conf/json",
    "http://www.opengis.net/spec/ogcapi-common-2/1.0/conf/collections",
]

CATALOGUE_ID = "minewatch"

# India's mining jurisdictions, as a bounding box. Records that describe the
# whole register carry it; a record for one dataset carries nothing, because
# a geometry nobody computed is worse than no geometry.
INDIA_BBOX = [68.0, 6.5, 97.5, 37.5]


def _record(rid, *, title, description, kind, links, keywords=(),
            formats=(), bbox=None, updated=None):
    """
    One catalogue record, as OGC API - Records defines it: a GeoJSON Feature
    whose properties carry the metadata and whose links carry the way in.
    """
    return {
        "id": rid,
        "type": "Feature",
        "geometry": None if not bbox else {
            "type": "Polygon",
            "coordinates": [[[bbox[0], bbox[1]], [bbox[2], bbox[1]],
                             [bbox[2], bbox[3]], [bbox[0], bbox[3]],
                             [bbox[0], bbox[1]]]],
        },
        "time": None,
        "properties": {
            "type": kind,
            "title": title,
            "description": description,
            "keywords": sorted(set(keywords)),
            "formats": [{"name": f} for f in formats],
            "language": "en",
            "updated": updated,
            # Stated on every record, not in a footer somewhere. A catalogue
            # is the first thing a harvester reads and the last thing a human
            # does, so the provenance has to ride on the record itself.
            "rights": ("Synthetic demonstration data. Not a statutory record "
                       "and not survey-grade."),
        },
        "links": links,
    }


def records(base, *, exports=(), wms_layers=()):
    """
    Every record this platform offers.

    `exports` and `wms_layers` are passed in rather than imported, because
    the export registry lives in the API module that owns the handlers and
    the layer list is GeoServer's. A catalogue that reached into both would
    be a third place for them to drift.
    """
    out = []

    for c in COLLECTIONS:
        out.append(_record(
            f"features-{c['id']}",
            title=c["title"],
            description=c["description"],
            kind="dataset",
            keywords=list(c.get("keywords") or ()) + ["OGC API - Features"],
            formats=["application/geo+json"],
            links=[
                {"rel": "item", "type": "application/geo+json",
                 "title": "Features",
                 "href": f"{base}/ogc/collections/{c['id']}/items"},
                {"rel": "describedby", "type": "application/json",
                 "title": "Collection metadata",
                 "href": f"{base}/ogc/collections/{c['id']}"},
            ]))

    out.append(_record(
        "stac-change-detection",
        title="Change detection scenes",
        description=("Satellite change detections as a STAC collection: each "
                     "item carries the scene identifiers, the index and the "
                     "threshold it was found at, so a finding can be "
                     "re-derived rather than trusted."),
        kind="dataset",
        keywords=["STAC", "change detection", "Sentinel-2", "satellite"],
        formats=["application/geo+json"],
        bbox=INDIA_BBOX,
        links=[
            {"rel": "item", "type": "application/geo+json",
             "title": "STAC items",
             "href": f"{base}/ogc/stac/collections/change-detection/items"},
            {"rel": "search", "type": "application/geo+json",
             "title": "STAC search", "href": f"{base}/ogc/stac/search"},
        ]))

    for name, about, formats in exports:
        out.append(_record(
            f"export-{name}",
            title=f"{name.replace('-', ' ').capitalize()} (export)",
            description=about,
            kind="dataset",
            keywords=["export", "download"] + (
                ["GeoPackage", "KML"] if "gpkg" in formats else ["tabular"]),
            formats=formats,
            links=[{"rel": "enclosure",
                    "title": f"Download as {f}",
                    "href": f"{base}/export/{name}.{f}"} for f in formats]))

    for layer in wms_layers:
        out.append(_record(
            f"wms-{layer}",
            title=f"{layer.replace('_', ' ').capitalize()} (map service)",
            description=("Published by GeoServer as OGC WMS and WFS, for GIS "
                         "clients that consume services rather than files."),
            kind="service",
            keywords=["OGC", "WMS", "WFS", "GeoServer"],
            formats=["image/png", "application/gml+xml"],
            links=[
                {"rel": "service", "type": "image/png", "title": "WMS",
                 "href": "/geoserver/minewatch/wms?service=WMS&version=1.3.0"
                         f"&request=GetCapabilities&layers={layer}"},
                {"rel": "service", "type": "application/gml+xml",
                 "title": "WFS",
                 "href": "/geoserver/minewatch/wfs?service=WFS&version=2.0.0"
                         f"&request=GetFeature&typeNames={layer}"},
            ]))

    return out


def records_landing(base):
    return {
        "title": "MineWatch catalogue",
        "description": ("What this platform publishes: feature collections, "
                        "satellite scenes, downloadable datasets and map "
                        "services. OGC API - Records, which is what OGC "
                        "published to replace CSW."),
        "links": [
            {"rel": "self", "type": "application/json",
             "href": f"{base}/ogc/records"},
            {"rel": "conformance", "type": "application/json",
             "href": f"{base}/ogc/records/conformance"},
            {"rel": "data", "type": "application/json", "title": "Catalogues",
             "href": f"{base}/ogc/records/collections"},
            {"rel": "items", "type": "application/geo+json",
             "title": "Every record",
             "href": f"{base}/ogc/records/collections/{CATALOGUE_ID}/items"},
        ],
    }


def records_catalogue(base, count):
    return {
        "id": CATALOGUE_ID,
        "title": "MineWatch catalogue",
        "description": "Every dataset and service this platform offers.",
        "itemType": "record",
        "crs": ["http://www.opengis.net/def/crs/OGC/1.3/CRS84"],
        "extent": {"spatial": {"bbox": [INDIA_BBOX],
                               "crs": "http://www.opengis.net/def/crs/OGC/1.3/CRS84"}},
        "numberMatched": count,
        "links": [
            {"rel": "self", "type": "application/json",
             "href": f"{base}/ogc/records/collections/{CATALOGUE_ID}"},
            {"rel": "items", "type": "application/geo+json",
             "href": f"{base}/ogc/records/collections/{CATALOGUE_ID}/items"},
        ],
    }
