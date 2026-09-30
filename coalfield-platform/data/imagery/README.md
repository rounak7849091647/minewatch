# Locally supplied imagery

Cloud-Optimized GeoTIFFs here appear in the map's imagery picker and are drawn
at their native resolution.

## Why this exists

Free basemaps run out of real pixels, and no setting fixes that. Measured over
the Indian coalfields:

| Source | metres per pixel | deepest real zoom |
|---|---|---|
| Landsat | 30 | — |
| Sentinel-2 | 10 | — |
| Yandex | ~1.2 | z17 |
| Esri Clarity | ~1.2 | z17 |
| **Esri World Imagery (the default here)** | **0.6** | **z18** |
| all 196 Esri Wayback releases | 0.6 | z18 |
| Google Maps at z21 | 0.07 | z21 |
| **Drone orthophoto** | **0.02 – 0.10** | z20 – z22 |

Past z18 the satellite view is enlargement, not detail. Every free provider was
tested, including all 196 dated Wayback releases; none has deeper coverage over
mining ground. Amap and other Chinese services return blank tiles over India
entirely.

Only two things genuinely beat this, and neither is a tile service: a **drone
survey** or **purchased commercial imagery**. Both arrive as a file, which is
what this folder is for. Mining departments and operators already fly drones
for pit surveys, so the file often exists already — usually on somebody's hard
drive rather than in a monitoring system.

## Finding imagery

`fetch_ortho.py` searches OpenAerialMap, which hosts openly-licensed drone
surveys, and cross-references each footprint against OpenStreetMap to find the
ones actually over mining ground.

```bash
python data/fetch_ortho.py --search odisha
```

Regions: `odisha`, `telangana`, `andhra`, `chhattisgarh`, `jharkhand`, `india`,
or a raw `w,s,e,n` bbox.

That ranking matters. OpenAerialMap holds 952 scenes over India and almost all
are farmland, floods or plantations — sorting by resolution alone gets you a
beautiful 1.2 cm picture of somebody's field. A 10 cm survey of a quarry is
worth more here than a 2 cm survey of anything else.

**Then look at them.** The search writes `_contact_sheet.png`: every candidate
as a labelled thumbnail, a few hundred kilobytes each against a few hundred
megabytes for a scene. This is not a nicety. The tags rank the list; they do
not decide it, because **OpenStreetMap's quarry coverage in India is thin and
its silence is not evidence**. The Karenkapura survey in the Karauli/Dholpur
red-sandstone belt shows worked faces, a flooded pit and haul tracks across
bare rock, and OSM reported zero mining features within two kilometres of it.
Ranking on tags alone would have discarded it.

Searching all 819 scenes over the subcontinent that are at least 400 m across
found exactly **one** drone-grade orthophoto over tagged Indian mining ground.
Looking at the pictures found a second. That ratio is the argument for the
contact sheet.

```bash
python data/fetch_ortho.py --fetch 8          # index from the search
python data/fetch_ortho.py --fetch https://…/scene.tif
```

The fetch downloads the scene, measures it, reprojects to Web Mercator, writes
a COG and records it in `manifest.json`.

## Preparing your own file

Any georeferenced raster works; it has to become a COG first, because a COG is
read in pieces over HTTP range requests. A plain GeoTIFF has to be downloaded
whole before anything draws — for a 340 MB survey that means the map appears
broken for a minute.

```bash
gdal_translate input.tif ortho_cog.tif \
    -of COG -co COMPRESS=DEFLATE -co BLOCKSIZE=512 -co OVERVIEW_RESAMPLING=AVERAGE
```

Then describe it in `manifest.json`:

```json
{
  "rasters": [
    {
      "file": "talcher_drone_2026.tif",
      "label": "Talcher — drone ortho, March 2026",
      "resolution_m": 0.04,
      "acquired": "2026-03-11",
      "source": "Departmental UAV survey",
      "attribution": "Directorate of Mines & Geology",
      "crs": "EPSG:3857",
      "bbox": [85.19, 20.94, 85.21, 20.96]
    }
  ]
}
```

`bbox` is what lets the map fly to the raster. Without it, selecting a survey a
few hundred metres across from a district-wide view shows nothing, and looks
like a failure to load.

## Compression

`--compress webp` is the default, and the reason is arithmetic.

These scenes arrive as JPEG-compressed TIFFs. Re-encoding one losslessly gave a
**341 MB file from a 28.7 MB source** — twelve times the size to preserve, bit
for bit, the compression artefacts already baked into the original by somebody
else's encoder. That is not fidelity, it is storage.

| compression | size | alpha | notes |
|---|---|---|---|
| DEFLATE | 341 MB | 4 bands | lossless; use if your source was lossless |
| JPEG q90 | 45 MB | mask only | geotiff.js does not apply masks — black corners return |
| **WEBP q85** | **33 MB** | **4 bands** | default |

Swapping the Sadanand survey from DEFLATE to WebP:

```
geometry identical : True
colour difference  : mean 3.18 of 255 (1.2%)
alpha preserved    : 100.0% of samples identical
341 MB -> 33 MB
```

**The grid is bit-identical.** Lossy compression approximates colour, not
position, so no measurement taken off the map moves. Given the source was
already JPEG, storing it losslessly preserved nothing but its artefacts.

Use `--compress deflate` if imagery arrived lossless — a raw photogrammetry
output or a purchased scene — and should stay that way.

## Six things this gets right, because each was got wrong first

**Ground metres, not projected metres.** A Web Mercator pixel is not a ground
pixel — the projection stretches by 1/cos(latitude). The Sadanand survey is
10.32 cm on the ground and 10.90 cm in Mercator units. Reporting the second
would make the map 5.6% wrong about its own scale, which is not a number that
survives being questioned in a hearing. `resolution_m` is ground resolution.

**Transparency, from the footprint — after two wrong answers.** A drone survey
is a rotated, ragged polygon inside a rectangular file; the rest is fill. Draw
the fill and the map gets a hard-edged box covering the ground around the
survey. This is the most obviously wrong thing the feature can do on screen,
and it took three attempts.

*Attempt one — "is the pixel black".* The fill is nominally 0, so masking
`max(R,G,B) == 0` looks right. These files arrive JPEG-compressed, and JPEG
ringing lifts the fill off zero, so nearly every fill pixel tests as real data.
Sadanand shipped with **40% of its area an opaque black rectangle**.

*Attempt two — `WarpedVRT(add_alpha=True)`.* The warper marks pixels that no
input pixel reached. But the fill is inside the input, so it *is* input; this
only catches the thin sliver rotation adds during reprojection. And when the
fill is white rather than black, as at Karenkapura, there is no "black" test to
fall back on: **46% of it shipped as an opaque white box**.

Both were reported as verified. The check was the bug — it sampled where alpha
was already zero, confirmed the colour there, and never asked what the other
half of the frame was doing.

*What works.* The footprint is a shape, not a set of pixel values. Downsample,
read the fill colour from the **whole border** (the two commonest edge colours,
since a white flight-fill and a black warp sliver can both be present),
polygonise, and keep the largest polygon's **outer ring**. The outer ring is
the point: holes inside it are real ground that happens to match the fill —
wet asphalt, a shadowed pit floor, a white roof — and keeping only the exterior
puts them back. A survey is one connected piece of ground.

The whole file is then written in a **single sequential pass**. That is not
style: a second pass editing an already-compressed file makes GDAL rewrite
every tile whose size changed, appending the new copy and orphaning the old.
Doing that to a 1.9 gigapixel survey turned a 290 MB intermediate into **2.0 GB
of mostly dead space** inside a synced folder.

**Publish only what verified.** The COG is written under a `_partial_` name and
moved into place after it passes the COG check. Building one streams gigapixels
through a warper for several minutes; interrupt that and the partial file is
still a `.tif` in the imagery folder, which the picker will happily offer. Both
backends also hide any file whose name begins with `_`.

**A WebGL tile layer.** A GeoTIFF source produces `DataTile` — raw bands — not
the decoded `ImageTile` an ordinary tile layer expects. Handing it to
`TileLayer` throws `getImage is not a function` on every animation frame: the
layer stays blank *and* the exception stalls the map's view animation, so it
never even travels to the raster. Two symptoms, one cause, neither mentioning
the layer class.

**Attribution.** Everything on OpenAerialMap is CC-BY: free to reuse, on
condition of credit. OpenLayers' GeoTIFF source accepts an `attributions`
option and silently discards it — it is never forwarded to the parent class —
so it has to be set with `setAttributions()` afterwards. A silent failure there
is a licence breach that looks like nothing at all.

**"Unknown" is not "none".** The mining cross-reference asks Overpass, a shared
and rate-limited public service. One query per scene means dozens of queries,
several of which come back 429 — and a row that failed looks exactly like a row
with no mining nearby unless the two are kept apart. They are: a failed query
records `None` and prints `unknown`, never `—`. The queries are also batched,
many bounding boxes at a time with `out center` so results can be assigned back
locally, which turned 8 scenes from "3 unknown" into 8 answered in one request.

## What this is not

It is not super-resolution. Nothing here upscales or sharpens. An upscaling
model invents plausible detail, and on a map where somebody measures a pit edge
that ends up in a notice under MMDR Section 21, invented detail is
indistinguishable from evidence. These are real pixels from a real sensor or
they are not shown.
