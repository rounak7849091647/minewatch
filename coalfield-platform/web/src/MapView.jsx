import { useEffect, useRef } from 'react'
import Map from 'ol/Map'
import View from 'ol/View'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import VectorSource from 'ol/source/Vector'
import OSM from 'ol/source/OSM'
import XYZ from 'ol/source/XYZ'
import GeoTIFFSource from 'ol/source/GeoTIFF'
import WebGLTileLayer from 'ol/layer/WebGLTile'
import TileWMS from 'ol/source/TileWMS'
import GeoJSON from 'ol/format/GeoJSON'
import { Style, Fill, Stroke, Circle as CircleStyle, Text, RegularShape } from 'ol/style'
import { fromLonLat, toLonLat } from 'ol/proj'
import { getRenderPixel } from 'ol/render'
import ScaleLine from 'ol/control/ScaleLine'
import MousePosition from 'ol/control/MousePosition'
import { createStringXY } from 'ol/coordinate'
import { defaults as defaultControls } from 'ol/control'
import Draw from 'ol/interaction/Draw'
import { getLength as sphereLength, getArea as sphereArea } from 'ol/sphere'
import { unByKey } from 'ol/Observable'

// Godavari Valley Coalfield, roughly centred
const CENTRE = [79.6, 18.4]
const ZOOM = 8.2

// How far in the view will let you go. At this latitude the scale bar reads
// ~50 m at zoom 19, ~20 m at zoom 20 and ~10 m at zoom 21, so a cap of 19 is
// exactly why the finest reading available was 50 m.
const MAX_ZOOM = 21

// Imagery sources, and how deep each one really has pixels.
//
// The depth is NOT a constant, and hardcoding one was a mistake worth
// recording. Esri World Imagery was declared good to z19; measured over
// Ramagundam, Talcher, Joda and Mangampet it runs out at z18 and returns a
// flat grey placeholder above that — byte-identical at every site. So zooming
// to 19 over a mine replaced the photograph with a blank tile. Clarity was
// worse: it 404s from z18 over all four, so selecting it and zooming in made
// the imagery vanish entirely.
//
// Depth also varies by place — Hyderabad genuinely has z19 where the coalfield
// does not — so a single number is wrong everywhere except by accident.
// Esri publishes a `tilemap` endpoint that answers the question directly, and
// asking it is both more honest and more detailed than any constant.
const IMAGERY = {
  esri: {
    label: 'Esri World Imagery',
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    tilemap: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tilemap',
    fallbackMaxZoom: 18,
    attributions: 'Imagery (c) Esri, Maxar, Earthstar Geographics',
    note: 'Free, no key. Measured to z18 over the coalfields and z19 over towns, which is why detail stops improving at about 0.6 m per pixel.',
    keyed: false,
  },
  clarity: {
    label: 'Esri Clarity',
    url: 'https://clarity.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    tilemap: null,
    fallbackMaxZoom: 17,
    attributions: 'Imagery (c) Esri Clarity, Maxar',
    note: 'A different archive, sometimes a different year. Shallower over rural India: measured to z17 at every mining site tested.',
    keyed: false,
  },

  // ---- keyed providers -------------------------------------------------
  // Esri runs out of pixels at z18 over the coalfields, which is the entire
  // reason the view breaks into blocks past about 50 m. No free basemap
  // fixes that. Google, Mapbox and Bing all license commercial sub-metre
  // imagery, and every free tier that exposes it needs an API key.
  //
  // The undocumented Google tile host does serve z21 here; it was measured,
  // and it is deliberately NOT wired in. Using it outside the Maps Platform
  // breaks Google's terms, and an unlicensed basemap inside a system sold to
  // a state government is a liability rather than a shortcut.
  //
  // Set a key and the provider appears in the picker. Its depth is probed
  // like every other source, so the sidebar keeps telling the truth about
  // what is real pixels and what is enlargement.
  mapbox: {
    label: 'Mapbox Satellite',
    url: 'https://api.mapbox.com/v4/mapbox.satellite/{z}/{x}/{y}@2x.jpg90?access_token=KEY',
    tilemap: null,
    fallbackMaxZoom: 19,
    attributions: '(c) Mapbox (c) Maxar',
    note: 'Maxar imagery, typically z19-20 over Indian mining areas. Free tier covers 50,000 tile loads a month.',
    keyed: true,
    keyName: 'VITE_MAPBOX_TOKEN',
  },
  bing: {
    label: 'Bing Aerial',
    url: 'https://ecn.t3.tiles.virtualearth.net/tiles/a{q}.jpeg?g=1&key=KEY',
    tilemap: null,
    fallbackMaxZoom: 19,
    attributions: '(c) Microsoft, Maxar',
    note: 'Often a different acquisition date from Esri, so useful as a second opinion as well as for depth.',
    keyed: true,
    keyName: 'VITE_BING_KEY',
  },
  google: {
    label: 'Google (Maps Platform)',
    url: 'https://tile.googleapis.com/v1/2dtiles/{z}/{x}/{y}?session=SESSION&key=KEY',
    tilemap: null,
    fallbackMaxZoom: 20,
    attributions: '(c) Google',
    note: 'The deepest imagery available here, measured to z21 over Talcher. Needs a Maps Platform key and a session token; billing must be enabled even inside the free monthly credit.',
    keyed: true,
    keyName: 'VITE_GOOGLE_MAPS_KEY',
  },
}

// A keyed provider only appears once its key is present. Offering one that
// cannot load repeats the offline-basemap mistake: a picker entry that
// silently yields a blank map.
const KEYS = {
  mapbox: import.meta.env.VITE_MAPBOX_TOKEN,
  bing: import.meta.env.VITE_BING_KEY,
  google: import.meta.env.VITE_GOOGLE_MAPS_KEY,
}
export const AVAILABLE_IMAGERY = Object.fromEntries(
  Object.entries(IMAGERY).filter(([k, v]) => !v.keyed || KEYS[k]),
)

/** Bing addresses tiles by quadkey rather than by x and y. */
function quadkey(z, x, y) {
  let q = ''
  for (let i = z; i > 0; i -= 1) {
    let d = 0
    const mask = 1 << (i - 1)
    if ((x & mask) !== 0) d += 1
    if ((y & mask) !== 0) d += 2
    q += d
  }
  return q
}

// Deepest level with real pixels, per source and per 256-tile area at z14.
// z14 is coarse enough that one answer covers a whole working area, so panning
// around a coalfield asks once rather than on every frame.
const PROBE_Z = 14
// A plain object, not a Map — this module does `import Map from 'ol/Map'`,
// so `new Map()` here builds an OpenLayers map, which has no .has() and
// throws on every probe. The shadowing is invisible at the call site.
const depthCache = Object.create(null)

function probeKey(src, lon, lat) {
  const n = 2 ** PROBE_Z
  const x = Math.floor(((lon + 180) / 360) * n)
  const y = Math.floor(
    ((1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2) * n)
  return `${src}/${x}/${y}`
}

/**
 * Ask Esri which is the deepest level that actually holds imagery here.
 *
 * Falls back to the source's measured floor on any failure. A wrong answer in
 * that direction costs sharpness; a wrong answer the other way puts a blank
 * tile where the photograph should be, which is the bug this replaced.
 */
async function probeDepth(cfg, srcKey, lon, lat) {
  const key = probeKey(srcKey, lon, lat)
  if (key in depthCache) return depthCache[key]
  let depth = cfg.fallbackMaxZoom
  if (cfg.tilemap) {
    for (let z = 20; z >= cfg.fallbackMaxZoom; z -= 1) {
      const n = 2 ** z
      const x = Math.floor(((lon + 180) / 360) * n)
      const y = Math.floor(
        ((1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2) * n)
      try {
        const r = await fetch(`${cfg.tilemap}/${z}/${y}/${x}/1/1`)
        if (!r.ok) continue
        const d = await r.json()
        if (d && Array.isArray(d.data) && d.data[0] === 1) { depth = z; break }
      } catch { /* offline or blocked - keep the fallback */ }
    }
  }
  depthCache[key] = depth
  return depth
}

/**
 * An XYZ source that never requests a tile the server does not have.
 *
 * Past the deepest real level there is nothing new to fetch. Requesting it
 * anyway returns a placeholder (Esri) or a 404 (Clarity) and the imagery
 * disappears at exactly the moment somebody zooms in to look closely. Instead
 * the deepest REAL tile is reused and the renderer scales it: the scale bar
 * keeps shrinking so measurements stay usable, and the picture stops gaining
 * detail — which the sidebar says in words.
 *
 * `depthRef.current` is updated by the probe, so the same source sharpens
 * automatically when you pan somewhere better covered.
 */
/**
 * A source that stops at the deepest level the server really has.
 *
 * THE BUG THIS REPLACES, because it is an easy one to write twice.
 *
 * The previous version kept `maxZoom` at 21 and rewrote the URL of any tile
 * deeper than the native level to point at its parent. That looks reasonable
 * and is wrong: OpenLayers draws whatever image comes back into the slot it
 * asked for. Four neighbouring z19 tiles all resolved to the same z18 parent,
 * so each one was painted with the WHOLE parent image stretched to fill it.
 * The result on screen was the same patch of ground repeated in a grid with
 * hard seams between the copies -- which is exactly what it looked like.
 *
 * The correct approach is to tell the source how deep it goes and let the
 * renderer handle the rest. Given `maxZoom`, OpenLayers reuses the deepest
 * real tile and scales it across the whole view as one continuous image: no
 * duplication, no seams, and the picture simply stops gaining detail, which
 * the sidebar already says in words.
 *
 * `maxZoom` is fixed at construction, so a change in probed depth means a new
 * source rather than a refresh of this one. The caller does that.
 */
function overzoomXYZ(cfg, nativeMaxZoom) {
  let { url } = cfg
  const { attributions, keyed, keyName } = cfg
  // The key is substituted here rather than stored in the table, so a token
  // never sits in a config object that might get logged.
  if (keyed) {
    const k = import.meta.env[keyName]
    if (!k) return new XYZ({ attributions })
    url = url.replace('KEY', k)
  }

  const depth = Math.max(1, Math.min(nativeMaxZoom || 18, MAX_ZOOM))

  // Bing addresses tiles by quadkey, so it still needs a URL function -- but
  // one that only translates the coordinate it was given, never substitutes a
  // different tile.
  if (url.indexOf('{q}') >= 0) {
    return new XYZ({
      attributions,
      maxZoom: depth,
      tileUrlFunction: (tc) => {
        if (!tc) return undefined
        const [z, x, y] = tc
        return url.replace('{q}', quadkey(z, x, y))
      },
    })
  }

  return new XYZ({ attributions, maxZoom: depth, url })
}


/**
 * Where a raster of this ground resolution stops having real pixels.
 *
 * If the view is currently `res` ground-metres per pixel at zoom `z`, then the
 * zoom at which one screen pixel equals one raster pixel is z + log2(res / r).
 * Deriving it from the live view rather than a constant means it stays correct
 * at any latitude without repeating the Mercator scale factor here.
 */
function nativeZoomFor(res, z, r) {
  if (!r || !(r > 0) || !(res > 0)) return null
  return Number((z + Math.log2(res / r)).toFixed(2))
}

/** Is the view centre actually over this raster? */
function inBbox(lon, lat, bbox) {
  if (!bbox || bbox.length !== 4) return false
  return lon >= bbox[0] && lon <= bbox[2] && lat >= bbox[1] && lat <= bbox[3]
}

export const STATUS_COLOUR = {
  Producing:  ['rgba(15,118,110,0.38)', '#0f766e'],
  Developing: ['rgba(37,99,235,0.30)',  '#1d4ed8'],
  Suspended:  ['rgba(202,138,4,0.35)',  '#a16207'],
  Closed:     ['rgba(107,114,128,0.30)', '#4b5563'],
  Abandoned:  ['rgba(190,24,93,0.30)',  '#9d174d'],
}

function mineStyle(feature, selectedId) {
  const p = feature.getProperties()
  const [fill, stroke] = STATUS_COLOUR[p.status] || STATUS_COLOUR.Closed
  const selected = selectedId && Number(p.id) === Number(selectedId)
  return new Style({
    fill: new Fill({ color: selected ? 'rgba(245,158,11,0.45)' : fill }),
    stroke: new Stroke({
      color: selected ? '#b45309' : stroke,
      width: selected ? 3 : 1.2,
      // Underground workings get a dashed edge: the surface boundary is a
      // legal extent, not an excavation you can see from the air.
      lineDash: p.mine_type === 'Underground' ? [7, 4] : undefined,
    }),
  })
}

// Prospectivity verdicts, worst to best. Colour carries the ranking so the
// map reads at a glance without a legend lookup.
export const VERDICT_COLOUR = {
  'Prime':             ['rgba(21,128,61,0.45)',  '#14532d'],
  'Viable':            ['rgba(13,148,136,0.40)', '#0f766e'],
  'Marginal':          ['rgba(202,138,4,0.38)',  '#a16207'],
  'Constrained':       ['rgba(234,88,12,0.38)',  '#9a3412'],
  'Unprospective':     ['rgba(100,116,139,0.28)', '#475569'],
  'Insufficient data': ['rgba(148,163,184,0.22)', '#64748b'],
}

// ---- measurement ------------------------------------------------------
//
// Distances and areas are computed with ol/sphere, which measures on the
// ellipsoid rather than on the projected plane. That distinction is not
// pedantry here: Web Mercator inflates area by 1/cos(lat)^2, so at 18.4 N a
// planar reading would come out about 11% high, and every figure this
// platform puts in a notice is in hectares. A measure tool that disagreed
// with the detectors by 11% would be worse than no measure tool, because
// somebody would quote it.
//
// The detectors themselves scale degrees to metres about the local latitude
// (see preview_server.py), so these two agree to well under a percent.

/** Metres -> a string a person reads, with the unit that suits the size. */
function fmtLength(m) {
  if (!(m > 0)) return '0 m'
  if (m < 1000) return `${m.toFixed(m < 100 ? 1 : 0)} m`
  return `${(m / 1000).toFixed(2)} km`
}

/**
 * Square metres -> hectares, which is the unit every finding on this platform
 * is expressed in. Square kilometres are added alongside once the figure is
 * large enough that hectares stop being easy to picture.
 */
function fmtArea(m2) {
  if (!(m2 > 0)) return '0 ha'
  const ha = m2 / 10000
  if (ha < 0.01) return `${m2.toFixed(0)} m²`
  if (ha < 1000) return `${ha.toFixed(2)} ha`
  return `${ha.toFixed(0)} ha (${(m2 / 1e6).toFixed(2)} km²)`
}

/**
 * The reading for a sketch, whichever kind it is.
 *
 * A sketch with no extent yet returns nothing rather than "0 ha". The first
 * click of a new measurement creates a degenerate geometry, and a readout
 * reading zero at that moment looks like a broken tool rather than an empty
 * one -- the caller shows its own prompt instead.
 */
export function measurementOf(geom) {
  if (!geom) return ''
  const type = geom.getType()
  if (type === 'Polygon') {
    const a = sphereArea(geom)
    const p = sphereLength(geom)
    if (!(a > 0) && !(p > 0)) return ''
    return `${fmtArea(a)}  ·  perimeter ${fmtLength(p)}`
  }
  if (type === 'LineString') {
    const l = sphereLength(geom)
    if (!(l > 0)) return ''
    return fmtLength(l)
  }
  return ''
}

export { IMAGERY, MAX_ZOOM }


// ---- map sheet export -------------------------------------------------
//
// WHY A WORLD FILE AND NOT JUST A PICTURE. A screenshot of a map is evidence
// of nothing: it cannot be overlaid, measured or checked against a boundary.
// A PNG plus a .pgw and a .prj drops straight into QGIS at the right place at
// the right scale, which is what a GIS cell actually needs when a notice has
// to carry a map.
//
// THE STAMP IS DRAWN INSIDE THE IMAGE, NOT BELOW IT. Adding a caption strip
// under the map would make the PNG taller than the extent it claims, and the
// world file would then georeference the caption as if it were ground. The
// strip is overlaid on the bottom of the map instead, so the image is exactly
// the view and the arithmetic in the .pgw is exact.
//
// EVERY SHEET IS STAMPED SYNTHETIC, for the reason src/reports.js gives about
// its notices: these outputs are shaped like the real thing, which is
// precisely why a demonstration copy must be impossible to mistake for one.
const SHEET_STAMP_H = 34

function composeMapCanvas(map) {
  const size = map.getSize()
  if (!size) return null
  const out = document.createElement('canvas')
  out.width = size[0]
  out.height = size[1]
  const ctx = out.getContext('2d')
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, 0, out.width, out.height)

  // Each layer renders to its own canvas with its own transform and opacity;
  // drawing them without those is how an export comes out misaligned at a
  // fractional zoom, or with every layer fully opaque.
  const canvases = map.getViewport()
    .querySelectorAll('.ol-layer canvas, canvas.ol-layer')
  canvases.forEach((canvas) => {
    if (!canvas.width || !canvas.height) return
    const holder = canvas.parentNode
    const opacity = (holder && holder.style.opacity) || canvas.style.opacity
    ctx.globalAlpha = opacity === '' || opacity === undefined ? 1 : Number(opacity)
    const transform = canvas.style.transform
    const m = transform && transform.match(/^matrix\(([^)]+)\)$/)
    if (m) ctx.setTransform(...m[1].split(',').map(Number))
    else ctx.setTransform(1, 0, 0, 1, 0, 0)
    const bg = holder && holder.style.backgroundColor
    if (bg) { ctx.fillStyle = bg; ctx.fillRect(0, 0, canvas.width, canvas.height) }
    ctx.drawImage(canvas, 0, 0)
  })
  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.globalAlpha = 1
  return out
}

function stampSheet(canvas, { scaleText, centre, date }) {
  const ctx = canvas.getContext('2d')
  const y = canvas.height - SHEET_STAMP_H
  ctx.fillStyle = 'rgba(255,255,255,0.88)'
  ctx.fillRect(0, y, canvas.width, SHEET_STAMP_H)
  ctx.fillStyle = '#b91c1c'
  ctx.fillRect(0, y, 4, SHEET_STAMP_H)
  ctx.fillStyle = '#0f172a'
  ctx.font = '600 12px system-ui, -apple-system, sans-serif'
  ctx.fillText('MineWatch — SYNTHETIC DEMONSTRATION DATA, not a statutory map',
               12, y + 15)
  ctx.font = '11px system-ui, -apple-system, sans-serif'
  ctx.fillStyle = '#475569'
  ctx.fillText(`EPSG:3857 · ${scaleText} · centre ${centre} · ${date}`,
               12, y + 29)
  return canvas
}

/**
 * The world file. Six lines: x pixel size, rotation, rotation, y pixel size
 * (negative, because image rows run down and northings run up), then the
 * CENTRE of the top-left pixel -- not its corner, which is the single
 * commonest way a world file lands half a pixel out.
 */
function worldFile(resolution, extent) {
  const [minX, , , maxY] = extent
  return [resolution, 0, 0, -resolution,
          minX + resolution / 2, maxY - resolution / 2]
    .map((n) => n.toFixed(10)).join('\n') + '\n'
}

const WEB_MERCATOR_PRJ =
  'PROJCS["WGS 84 / Pseudo-Mercator",GEOGCS["WGS 84",DATUM["WGS_1984",' +
  'SPHEROID["WGS 84",6378137,298.257223563,AUTHORITY["EPSG","7030"]],' +
  'AUTHORITY["EPSG","6326"]],PRIMEM["Greenwich",0],UNIT["degree",' +
  '0.0174532925199433],AUTHORITY["EPSG","4326"]],PROJECTION["Mercator_1SP"],' +
  'PARAMETER["central_meridian",0],PARAMETER["scale_factor",1],' +
  'PARAMETER["false_easting",0],PARAMETER["false_northing",0],' +
  'UNIT["metre",1],AXIS["X",EAST],AXIS["Y",NORTH],AUTHORITY["EPSG","3857"]]'

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

export function exportMapSheet(map, { scaleText = '', onDone } = {}) {
  // rendercomplete, not a bare read: tiles still loading are blank canvases,
  // and exporting during a pan produces a sheet with holes in it.
  map.once('rendercomplete', () => {
    const canvas = composeMapCanvas(map)
    if (!canvas) { onDone && onDone(null); return }
    const view = map.getView()
    const resolution = view.getResolution()
    const extent = view.calculateExtent(map.getSize())
    const [lon, lat] = toLonLat(view.getCenter())
    const date = new Date().toISOString().slice(0, 10)
    const stem = `minewatch-map-${date}`

    stampSheet(canvas, {
      scaleText: scaleText || `1 px ≈ ${resolution.toFixed(2)} m`,
      centre: `${lat.toFixed(5)}, ${lon.toFixed(5)}`,
      date,
    })
    canvas.toBlob((png) => {
      if (png) downloadBlob(png, `${stem}.png`)
      downloadBlob(new Blob([worldFile(resolution, extent)],
                            { type: 'text/plain' }), `${stem}.pgw`)
      downloadBlob(new Blob([WEB_MERCATOR_PRJ], { type: 'text/plain' }),
                   `${stem}.prj`)
      onDone && onDone({ width: canvas.width, height: canvas.height,
                         bytes: png ? png.size : 0,
                         resolution_m: Number(resolution.toFixed(3)) })
    }, 'image/png')
  })
  map.renderSync()
}

export default function MapView({
  layers, opacity, selectedId, onSelectMine, analysisLayers, swipe, basemap,
  scanMode, onScan, onSelectBlock, imagery = 'esri', onZoom,
  onRasterError,
  flyTo, flyZoom, localRaster,
  measure = 'off', measureNonce = 0, onMeasure, onMeasureCount,
  onSelectPanorama,
  exportNonce = 0, onExported,
  tableLayer = null, onTableRows, zoomToFeature = null,
}) {
  const elRef = useRef(null)
  const mapRef = useRef(null)
  const srcRef = useRef({})
  const swipeRef = useRef(swipe)
  const selectedRef = useRef(selectedId)
  const scanRef = useRef(scanMode)
  const measureRef = useRef(measure)
  const drawRef = useRef(null)
  const satRef = useRef(null)
  const localRef = useRef(null)
  const rasterRef = useRef(null)
  // Deepest level with real pixels here. Starts at the measured
  // floor and is raised by the probe where better imagery exists.
  const depthRef = useRef(IMAGERY.esri.fallbackMaxZoom)
  const cbRef = useRef({ onScan, onSelectBlock, onSelectMine })
  const imageryRef = useRef(imagery)

  swipeRef.current = swipe
  selectedRef.current = selectedId
  scanRef.current = scanMode
  measureRef.current = measure
  cbRef.current = { onScan, onSelectBlock, onSelectMine, onZoom,
                    onRasterError, onMeasureCount, onSelectPanorama }
  imageryRef.current = imagery

  // ---- one-time map construction -------------------------------------
  useEffect(() => {
    const fmt = new GeoJSON({ featureProjection: 'EPSG:3857', dataProjection: 'EPSG:4326' })

    const osm = new TileLayer({ source: new OSM(), properties: { key: 'osm' } })

    // Second base layer drives the swipe comparison. In a production system
    // these are temporal satellite scenes; here it is a second tile source so
    // the interaction is real rather than mimed.
    const sat = new TileLayer({
      source: overzoomXYZ(IMAGERY.esri, depthRef.current),
      properties: { key: 'sat' },
    })
    satRef.current = sat

    // Locally supplied imagery -- a drone ortho or a purchased scene -- is
    // added on demand rather than kept as an empty slot here, because it
    // needs a different layer class from everything else on this map. See
    // the effect that builds it for why.

    // OFFLINE BASE. Both layers above are external tile services, and a demo
    // that dies when the venue wifi does is not a demo. This one is served by
    // our own GeoServer out of our own PostGIS, so the portal stays fully
    // functional with the network unplugged. It is deliberately a real OGC
    // WMS request rather than a local vector copy — if someone asks whether
    // the stack is genuinely OGC-compliant, this is the answer, live.
    const wmsBase = new TileLayer({
      source: new TileWMS({
        url: '/geoserver/minewatch/wms',
        params: { LAYERS: 'minewatch:reference_layer', TILED: true },
        serverType: 'geoserver',
        transition: 0,
      }),
      properties: { key: 'wms_base' },
      opacity: 0.85,
    })

    const mk = (key, style) => {
      const source = new VectorSource()
      srcRef.current[key] = { source, fmt }
      return new VectorLayer({ source, style, properties: { key } })
    }

    const forest = mk('forest', () => new Style({
      fill: new Fill({ color: 'rgba(21,128,61,0.22)' }),
      stroke: new Stroke({ color: '#15803d', width: 1, lineDash: [4, 3] }),
    }))
    const eco = mk('eco_sensitive', () => new Style({
      fill: new Fill({ color: 'rgba(190,24,93,0.20)' }),
      stroke: new Stroke({ color: '#be185d', width: 1.5, lineDash: [6, 3] }),
    }))
    const water = mk('water_body', () => new Style({
      fill: new Fill({ color: 'rgba(2,132,199,0.30)' }),
      stroke: new Stroke({ color: '#0284c7', width: 1 }),
    }))
    // Village labels are essential when you are looking at a subsidence zone
    // and useless at coalfield zoom, where 24 of them overprint each other and
    // the map turns into a word cloud. Resolution here is metres per pixel:
    // ~611 at the opening view, ~38 by the time a single mine fills the screen.
    const LABEL_RESOLUTION = 55

    const habitation = mk('habitation', (f, resolution) => new Style({
      fill: new Fill({ color: 'rgba(120,53,15,0.28)' }),
      stroke: new Stroke({ color: '#78350f', width: 1.2 }),
      text: resolution < LABEL_RESOLUTION
        ? new Text({
          text: f.get('name') || '',
          font: '10px sans-serif',
          fill: new Fill({ color: '#451a03' }),
          stroke: new Stroke({ color: '#fff', width: 3 }),
          overflow: true,
        })
        : undefined,
    }))
    const dumps = mk('dumps', (f) => new Style({
      fill: new Fill({
        color: f.get('reclaimed') ? 'rgba(101,163,13,0.30)' : 'rgba(161,98,7,0.38)',
      }),
      stroke: new Stroke({
        color: f.get('stability') === 'At Risk' ? '#b91c1c' : '#78350f',
        width: f.get('stability') === 'At Risk' ? 2 : 1,
      }),
    }))
    const subsidence = mk('subsidence', (f) => {
      const r = f.get('risk_level')
      const c = r === 'High' ? 'rgba(190,24,93,0.38)'
        : r === 'Moderate' ? 'rgba(217,119,6,0.32)' : 'rgba(100,116,139,0.25)'
      return new Style({
        fill: new Fill({ color: c }),
        stroke: new Stroke({ color: '#831843', width: 1.4, lineDash: [3, 3] }),
      })
    })
    const pits = mk('pits', () => new Style({
      fill: new Fill({ color: 'rgba(30,41,59,0.35)' }),
      stroke: new Stroke({ color: '#0f172a', width: 1.4 }),
    }))
    const mines = mk('mines', (f) => mineStyle(f, selectedRef.current))

    // Prospect blocks: ground that is not a mine yet.
    const blocks = mk('blocks', (f) => {
      const [fill, stroke] = VERDICT_COLOUR[f.get('verdict')]
        || VERDICT_COLOUR['Insufficient data']
      return new Style({
        fill: new Fill({ color: fill }),
        stroke: new Stroke({ color: stroke, width: 2, lineDash: [10, 5] }),
      })
    })
    const boreholes = mk('boreholes', (f) => new Style({
      image: new CircleStyle({
        radius: f.get('mineralised') ? 4 : 3,
        fill: new Fill({ color: f.get('mineralised') ? '#0f172a' : '#cbd5e1' }),
        stroke: new Stroke({ color: '#fff', width: 1 }),
      }),
    }))
    // Detected change: ground where the vegetation index fell between two
    // dates. Amber for change inside the lease (expected - mines expand),
    // red for change outside it (not expected at all).
    const change = mk('change', () => new Style({
      fill: new Fill({ color: 'rgba(245,158,11,0.30)' }),
      stroke: new Stroke({ color: '#b45309', width: 1.2 }),
    }))
    const changeOutside = mk('change_outside', () => new Style({
      fill: new Fill({ color: 'rgba(220,38,38,0.55)' }),
      stroke: new Stroke({ color: '#7f1d1d', width: 2 }),
    }))

    // Sweep cells, shaded by verdict. Same palette as the prospect blocks so
    // the two read as one scale rather than two unrelated colourings.
    const sweep = mk('sweep', (f) => {
      const [fill, stroke] = VERDICT_COLOUR[f.get('verdict')]
        || VERDICT_COLOUR['Insufficient data']
      return new Style({
        fill: new Fill({ color: fill }),
        stroke: new Stroke({ color: stroke, width: 0.8 }),
      })
    })

    // The scanned circle, and the part of it that is actually mineable.
    const scan = mk('scan', () => new Style({
      fill: new Fill({ color: 'rgba(245,158,11,0.10)' }),
      stroke: new Stroke({ color: '#b45309', width: 2, lineDash: [4, 4] }),
    }))
    const available = mk('available', () => new Style({
      fill: new Fill({ color: 'rgba(21,128,61,0.30)' }),
      stroke: new Stroke({ color: '#14532d', width: 1.5 }),
    }))

    // Analysis result layers
    const overlaps = mk('overlaps', () => new Style({
      fill: new Fill({ color: 'rgba(220,38,38,0.55)' }),
      stroke: new Stroke({ color: '#b91c1c', width: 2 }),
    }))
    const violation = mk('violation', () => new Style({
      fill: new Fill({ color: 'rgba(220,38,38,0.45)' }),
      stroke: new Stroke({ color: '#7f1d1d', width: 2, lineDash: [5, 3] }),
    }))
    const buffer = mk('buffer', () => new Style({
      fill: new Fill({ color: 'rgba(37,99,235,0.12)' }),
      stroke: new Stroke({ color: '#2563eb', width: 2, lineDash: [8, 4] }),
    }))
    const versions = mk('versions', (f) => {
      const current = f.get('is_current')
      return new Style({
        fill: new Fill({ color: current ? 'rgba(37,99,235,0.20)' : 'rgba(220,38,38,0.12)' }),
        stroke: new Stroke({
          color: current ? '#1d4ed8' : '#dc2626',
          width: 2,
          lineDash: current ? undefined : [6, 4],
        }),
        text: new Text({
          text: `v${f.get('version')}${current ? ' (current)' : ''}`,
          font: '11px sans-serif',
          fill: new Fill({ color: '#111' }),
          stroke: new Stroke({ color: '#fff', width: 3 }),
        }),
      })
    })
    const seams = mk('seams', (f, resolution) => new Style({
      fill: new Fill({ color: 'rgba(15,23,42,0.12)' }),
      stroke: new Stroke({ color: '#334155', width: 1, lineDash: [2, 3] }),
      text: resolution < LABEL_RESOLUTION
        ? new Text({
          text: f.get('seam_name') || '',
          font: '10px sans-serif',
          fill: new Fill({ color: '#0f172a' }),
          stroke: new Stroke({ color: '#fff', width: 2.5 }),
        })
        : undefined,
    }))
    const dgps = mk('dgps', () => new Style({
      image: new CircleStyle({
        radius: 3,
        fill: new Fill({ color: '#f59e0b' }),
        stroke: new Stroke({ color: '#78350f', width: 1 }),
      }),
    }))

    // Ad-hoc measurement. Kept visually distinct from every data layer --
    // solid magenta against a palette that is otherwise earth tones, reds and
    // blues -- because a measurement is something the user drew, not
    // something the platform is asserting about the ground. Confusing the two
    // on a compliance map would be a genuine problem.
    const measure = mk('measure', (f) => {
      const geom = f.getGeometry()
      const label = measurementOf(geom)
      return new Style({
        fill: new Fill({ color: 'rgba(217,70,239,0.12)' }),
        stroke: new Stroke({ color: '#a21caf', width: 2.5 }),
        image: new CircleStyle({
          radius: 4,
          fill: new Fill({ color: '#a21caf' }),
          stroke: new Stroke({ color: '#fff', width: 1.5 }),
        }),
        text: label
          ? new Text({
            text: label,
            font: '600 12px sans-serif',
            fill: new Fill({ color: '#701a75' }),
            stroke: new Stroke({ color: '#fff', width: 3.5 }),
            overflow: true,
            // Sit the reading above a line and inside a polygon, so it does
            // not land under the cursor while the shape is being drawn.
            placement: 'point',
            offsetY: geom && geom.getType() === 'LineString' ? -12 : 0,
          })
          : undefined,
      })
    })

    // Real Sentinel-2 detections. Deliberately a different colour from every
    // synthetic layer: this is observed ground, and it must not be mistaken
    // for one of the invented leases.
    const realChange = mk('real_change', () => new Style({
      fill: new Fill({ color: 'rgba(124,58,237,0.35)' }),
      stroke: new Stroke({ color: '#5b21b6', width: 1.5 }),
    }))

    // Imported boundaries. Dashed and a different hue from every seeded
    // layer, because a crowd-mapped outline is not a sanctioned extent and
    // must never be mistaken for one on the map.
    const imported = mk('imported', () => new Style({
      fill: new Fill({ color: 'rgba(217,119,6,0.18)' }),
      stroke: new Stroke({ color: '#b45309', width: 1.6, lineDash: [6, 4] }),
    }))

    // Observed change inside a mapped working. Solid violet: this is
    // the one layer with nothing generated in it, and it should not
    // look like the synthetic overlays.
    const realSites = mk('real_sites', () => new Style({
      fill: new Fill({ color: 'rgba(109,40,217,0.42)' }),
      stroke: new Stroke({ color: '#4c1d95', width: 2 }),
    }))

    // 360 panoramas: a pin where the camera stood, and a short sight line
    // along the recorded heading so the map says which way the picture
    // faces before anyone opens it. Synthetic pictures get a hollow grey pin;
    // a field photograph gets a solid one. Seen from coalfield zoom, the
    // difference between "somebody stood here" and "software drew this" has
    // to be visible without a click.
    const panoStyleCache = {}
    const panoramas = mk('panoramas', (f) => {
      const synthetic = !!f.get('synthetic')
      const heading = f.get('heading_deg')
      const key = `${synthetic}|${heading}`
      if (!panoStyleCache[key]) {
        const pin = new Style({
          image: new CircleStyle({
            radius: 7,
            fill: new Fill({ color: synthetic ? '#ffffff' : '#0e7490' }),
            stroke: new Stroke({ color: synthetic ? '#64748b' : '#ffffff', width: 2.5 }),
          }),
          zIndex: 2,
        })
        const out = [pin]
        if (typeof heading === 'number') {
          // RegularShape rotation is clockwise from up, which is a compass
          // bearing, so the recorded heading is used as it is.
          out.push(new Style({
            image: new RegularShape({
              points: 3, radius: 7, displacement: [0, 12],
              rotation: (heading * Math.PI) / 180, rotateWithView: true,
              fill: new Fill({ color: synthetic ? '#64748b' : '#0e7490' }),
            }),
            zIndex: 1,
          }))
        }
        panoStyleCache[key] = out
      }
      return panoStyleCache[key]
    })

    // How many measurements are on the map. The Clear control keys off this
    // rather than off the live readout: tearing the interaction down aborts
    // the sketch, and keying off the readout meant a finished measurement
    // stayed drawn with nothing left on screen able to remove it.
    {
      const ms = srcRef.current.measure
      if (ms) {
        const report = () => {
          const cb = cbRef.current
          cb.onMeasureCount && cb.onMeasureCount(ms.source.getFeatures().length)
        }
        ms.source.on('addfeature', report)
        ms.source.on('removefeature', report)
        ms.source.on('clear', report)
      }
    }

    const map = new Map({
      target: elRef.current,
      layers: [
        osm, sat, wmsBase,
        forest, eco, water, habitation,
        sweep,
        seams, subsidence, dumps, pits, blocks, mines,
        change, changeOutside, realChange, imported, realSites,
        scan, available, boreholes,
        buffer, overlaps, violation, versions, dgps,
        // Pins above the analysis fills, so a panorama standing on flagged
        // ground stays clickable when the finding is drawn over it.
        panoramas,
        // Measurement sits above everything: it is drawn on top of whatever
        // is being measured, and its label has to stay readable over a
        // saturated analysis fill.
        measure,
      ],
      view: new View({ center: fromLonLat(CENTRE), zoom: ZOOM, maxZoom: MAX_ZOOM }),
      controls: defaultControls().extend([
        new ScaleLine(),
        new MousePosition({
          coordinateFormat: createStringXY(5),
          projection: 'EPSG:4326',
          className: 'ol-mouse-position',
        }),
      ]),
    })

    // ---- swipe comparison ---------------------------------------------
    sat.on('prerender', (event) => {
      const ctx = event.context
      const size = map.getSize()
      if (!size) return
      const w = size[0] * (swipeRef.current.value / 100)
      const tl = getRenderPixel(event, [w, 0])
      const tr = getRenderPixel(event, [size[0], 0])
      const bl = getRenderPixel(event, [w, size[1]])
      const br = getRenderPixel(event, size)
      ctx.save()
      ctx.beginPath()
      ctx.moveTo(tl[0], tl[1])
      ctx.lineTo(bl[0], bl[1])
      ctx.lineTo(br[0], br[1])
      ctx.lineTo(tr[0], tr[1])
      ctx.closePath()
      ctx.clip()
    })
    sat.on('postrender', (event) => event.context.restore())

    // A mouse pointer is one pixel; a fingertip covers about nine. Without a
    // hit tolerance a thin lease or a small quarry is effectively untappable on
    // a phone — you can see it and not select it.
    const HIT = matchMedia('(pointer: coarse)').matches ? 9 : 0

    // ---- identify -------------------------------------------------------
    map.on('singleclick', (evt) => {
      const cb = cbRef.current
      // Measuring owns the click entirely. Without this the vertex that ends
      // a segment also selects whatever mine is under it, so the panel opens
      // over the shape being drawn and the map flies away mid-measurement.
      if (measureRef.current && measureRef.current !== 'off') return
      // Scan mode wins: the whole point is to interrogate ground that has
      // nothing on it, so a click must not be swallowed by a feature.
      if (scanRef.current) {
        const [lon, lat] = toLonLat(evt.coordinate)
        cb.onScan && cb.onScan(lon, lat)
        return
      }
      // A panorama pin is checked before the mine it stands in. The pin is a
      // few pixels inside a polygon hundreds of pixels wide, so if the mine
      // were tested first no pin inside a lease could ever be opened.
      const pano = map.forEachFeatureAtPixel(evt.pixel, (f, layer) =>
        layer && layer.get('key') === 'panoramas' ? f : undefined,
      { hitTolerance: Math.max(HIT, 4) })
      if (pano && cb.onSelectPanorama) {
        cb.onSelectPanorama(pano.getProperties())
        return
      }
      const mine = map.forEachFeatureAtPixel(evt.pixel, (f, layer) =>
        layer && layer.get('key') === 'mines' ? f : undefined,
      { hitTolerance: HIT })
      if (mine) { cb.onSelectMine(Number(mine.get('id'))); return }
      const block = map.forEachFeatureAtPixel(evt.pixel, (f, layer) =>
        layer && layer.get('key') === 'blocks' ? f : undefined,
      { hitTolerance: HIT })
      if (block) cb.onSelectBlock && cb.onSelectBlock(Number(block.get('id')))
    })

    map.on('pointermove', (evt) => {
      if (evt.dragging) return
      if (measureRef.current && measureRef.current !== 'off') {
        map.getTargetElement().style.cursor = 'crosshair'
        return
      }
      if (scanRef.current) {
        map.getTargetElement().style.cursor = 'crosshair'
        return
      }
      const hit = map.forEachFeatureAtPixel(evt.pixel, (f, l) =>
        l && (l.get('key') === 'mines' || l.get('key') === 'blocks'
              || l.get('key') === 'panoramas'))
      map.getTargetElement().style.cursor = hit ? 'pointer' : ''
    })

    // Report zoom and true ground resolution so the sidebar can say whether
    // what you are looking at is real imagery or an upsampled one.
    const report = () => {
      const v = map.getView()
      const z = v.getZoom()
      if (z == null) return
      const res = v.getResolution() * Math.cos(
        (2 * Math.atan(Math.exp(v.getCenter()[1] / 6378137)) - Math.PI / 2))
      const [lon, lat] = toLonLat(v.getCenter())
      const cfg = IMAGERY[imageryRef.current] || IMAGERY.esri

      // A selected raster only speaks for the ground it covers. Off its
      // footprint the basemap's own limit is the one that applies.
      const r = rasterRef.current
      const over = r && inBbox(lon, lat, r.bbox)
      const rasterInfo = over ? {
        rasterLabel: r.label,
        rasterResolution: r.resolution_m,
        rasterNativeZoom: nativeZoomFor(res, z, r.resolution_m),
        rasterAttribution: r.attribution,
      } : {}

      cbRef.current.onZoom && cbRef.current.onZoom({
        zoom: Number(z.toFixed(2)),
        metresPerPixel: Number(res.toFixed(3)),
        nativeMaxZoom: depthRef.current,
        // A map that will not tell you where it is looking is hard to trust
        // and impossible to check. Five decimal places is about a metre.
        lon: Number(lon.toFixed(5)),
        lat: Number(lat.toFixed(5)),
        probing: true,
        ...rasterInfo,
      })

      // Ask what this ground actually has. Answers are cached per z14 tile,
      // so panning around one coalfield asks once.
      probeDepth(cfg, imageryRef.current, lon, lat).then((d) => {
        const changed = d !== depthRef.current
        depthRef.current = d
        // maxZoom is fixed when a source is built, so a deeper answer needs a
        // NEW source. refresh() only re-fetches tiles at the old depth, which
        // is why the first version of this appeared to do nothing.
        if (changed && satRef.current) {
          const cfgNow = IMAGERY[imageryRef.current] || IMAGERY.esri
          satRef.current.setSource(overzoomXYZ(cfgNow, d))
        }
        cbRef.current.onZoom && cbRef.current.onZoom({
          zoom: Number(z.toFixed(2)),
          metresPerPixel: Number(res.toFixed(3)),
          nativeMaxZoom: d,
          lon: Number(lon.toFixed(5)),
          lat: Number(lat.toFixed(5)),
          probing: false,
          ...rasterInfo,
        })
      })
    }
    map.on('moveend', report)
    report()

    mapRef.current = map
    return () => { map.setTarget(null); mapRef.current = null }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Selecting a mine opens a sheet over the bottom two thirds of a phone
  // screen, so fitting the geometry to the centre of the map puts it directly
  // underneath the panel describing it. Bias the fit into the strip that is
  // still visible. Must match the .panel height in styles.css.
  const SHEET_FRACTION = 0.64
  function fitPadding(map, base) {
    if (!window.matchMedia('(max-width: 760px)').matches) {
      return [base, base, base, base]
    }
    const [w, h] = map.getSize() || [400, 600]
    // Landscape puts the sheet on the right, portrait puts it along the
    // bottom. Padding the wrong edge lands the geometry underneath the panel
    // that is describing it.
    if (window.matchMedia('(max-height: 480px)').matches) {
      return [16, Math.round(w * 0.56) + 16, 16, 24]
    }
    return [base * 0.5, 24, Math.round(h * SHEET_FRACTION) + 16, 24]
  }

  // ---- data updates ----------------------------------------------------
  useEffect(() => {
    if (!mapRef.current) return
    Object.entries(layers).forEach(([key, geojson]) => {
      const entry = srcRef.current[key]
      if (!entry) return
      entry.source.clear()
      if (geojson && geojson.features && geojson.features.length) {
        entry.source.addFeatures(entry.fmt.readFeatures(geojson))
      }
    })
  }, [layers])

  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    Object.entries(analysisLayers || {}).forEach(([key, geojson]) => {
      const entry = srcRef.current[key]
      if (!entry) return
      entry.source.clear()
      if (geojson && geojson.features && geojson.features.length) {
        entry.source.addFeatures(entry.fmt.readFeatures(geojson))
      }
    })
    // Opening a prospect from the ranked list has to take you to it. Without
    // this the panel fills with numbers about ground that is off-screen.
    const focus = srcRef.current.scan?.source.getFeatures().length
      ? srcRef.current.scan.source
      : (srcRef.current.available?.source.getFeatures().length
        ? srcRef.current.available.source
        : null)
    if (focus) {
      map.getView().fit(focus.getExtent(), {
        padding: fitPadding(map, 90), duration: 500, maxZoom: 17,
      })
    }
  }, [analysisLayers])

  // ---- visibility + opacity -------------------------------------------
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    map.getLayers().forEach((l) => {
      const key = l.get('key')
      if (key === 'osm') { l.setVisible(basemap !== 'offline'); return }
      if (key === 'sat') { l.setVisible(basemap === 'swipe' || basemap === 'sat'); return }
      if (key === 'wms_base') { l.setVisible(basemap === 'offline'); return }
      if (key in opacity) l.setOpacity(opacity[key])
      if (key in layers || key in (analysisLayers || {})) {
        l.setVisible(opacity[key] === undefined ? true : opacity[key] > 0)
      }
    })
    map.render()
  }, [opacity, basemap, layers, analysisLayers])

  useEffect(() => {
    const sat = satRef.current
    if (!sat) return
    const cfg = IMAGERY[imagery] || IMAGERY.esri
    // Reset to this source's measured floor before the probe answers.
    // Carrying the previous source's depth over would request tiles Clarity
    // does not have and blank the layer.
    depthRef.current = cfg.fallbackMaxZoom
    sat.setSource(overzoomXYZ(cfg, depthRef.current))
  }, [imagery])

  // ---- measure tool ----------------------------------------------------
  //
  // The interaction is created and destroyed with the mode rather than kept
  // around disabled, because a live Draw swallows pointer events even when it
  // is not drawing -- which would quietly break identify and scan for anyone
  // who used the ruler once and moved on.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return

    if (drawRef.current) {
      map.removeInteraction(drawRef.current)
      drawRef.current = null
    }
    if (measure === 'off') {
      // Hand the cursor back; pointermove only resets it while a mode owns it.
      const el = map.getTargetElement()
      if (el) el.style.cursor = ''
      return undefined
    }

    const entry = srcRef.current.measure
    if (!entry) return undefined

    const draw = new Draw({
      source: entry.source,
      type: measure === 'area' ? 'Polygon' : 'LineString',
      style: new Style({
        fill: new Fill({ color: 'rgba(217,70,239,0.10)' }),
        stroke: new Stroke({ color: '#a21caf', width: 2, lineDash: [6, 4] }),
        image: new CircleStyle({
          radius: 4,
          fill: new Fill({ color: '#fff' }),
          stroke: new Stroke({ color: '#a21caf', width: 1.8 }),
        }),
      }),
    })

    // Report the reading as it is drawn, so the number moves with the cursor
    // instead of only appearing once the shape is closed.
    //
    // `tearing` separates a user abandoning a sketch from the interaction
    // being pulled out from under one. Removing an interaction mid-sketch
    // fires drawabort, and treating that as a user abort blanked the readout
    // every time the tool was switched off -- taking the Clear control with
    // it while the finished shape was still on the map.
    let unlisten = null
    let tearing = false
    draw.on('drawstart', (evt) => {
      const geom = evt.feature.getGeometry()
      const emit = () => onMeasure && onMeasure(measurementOf(geom))
      emit()
      unlisten = geom.on('change', emit)
    })
    draw.on('drawend', (evt) => {
      if (unlisten) { unByKey(unlisten); unlisten = null }
      onMeasure && onMeasure(measurementOf(evt.feature.getGeometry()))
    })
    draw.on('drawabort', () => {
      if (unlisten) { unByKey(unlisten); unlisten = null }
      if (!tearing) onMeasure && onMeasure('')
    })

    map.addInteraction(draw)
    drawRef.current = draw

    return () => {
      tearing = true
      if (unlisten) unByKey(unlisten)
      map.removeInteraction(draw)
      if (drawRef.current === draw) drawRef.current = null
    }
  }, [measure, onMeasure])

  // Clearing is driven by a counter rather than a boolean, so pressing Clear
  // twice works the second time as well.
  useEffect(() => {
    if (!measureNonce) return
    const entry = srcRef.current.measure
    if (entry) entry.source.clear()
    onMeasure && onMeasure('')
  }, [measureNonce])

  useEffect(() => { mapRef.current && mapRef.current.render() }, [swipe])

  // ---- attribute table --------------------------------------------------
  //
  // READ OFF THE LAYER THAT IS DRAWN, not fetched again. The table has to
  // show the rows the officer is looking at: the same features, after the
  // same filters, carrying the same properties the style used. Re-fetching
  // would give a second answer that is usually the same and occasionally is
  // not, and the one time it differs is the time somebody is comparing the
  // table against the map.
  useEffect(() => {
    if (!onTableRows) return
    const entry = tableLayer && srcRef.current[tableLayer]
    if (!entry) { onTableRows(null); return }
    const read = () => {
      const feats = entry.source.getFeatures()
      onTableRows({
        layer: tableLayer,
        rows: feats.map((f, i) => ({
          __id: f.getId() ?? i,
          ...f.getProperties(),
          geometry: undefined,
        })),
      })
    }
    read()
    // A layer still loading would otherwise table as empty and stay that way.
    entry.source.on('featuresloadend', read)
    entry.source.on('addfeature', read)
    return () => {
      entry.source.un('featuresloadend', read)
      entry.source.un('addfeature', read)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tableLayer, layers, analysisLayers])

  useEffect(() => {
    if (zoomToFeature == null || !mapRef.current || !tableLayer) return
    const entry = srcRef.current[tableLayer]
    if (!entry) return
    const feats = entry.source.getFeatures()
    const f = feats.find((x, i) => (x.getId() ?? i) === zoomToFeature)
    const geom = f && f.getGeometry()
    if (!geom) return
    mapRef.current.getView().fit(geom.getExtent(), {
      padding: [80, 80, 80, 80], maxZoom: 16, duration: 400,
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zoomToFeature])

  // Nonce rather than a boolean, the same way measureNonce works here: the
  // officer may want the same view twice and a flag would not fire again.
  //
  // THE REF IS WHAT MAKES IT FIRE EXACTLY ONCE. This effect also runs on
  // MOUNT, which is deliberate -- the button lives in the sidebar and is
  // reachable from a tab where the map is not rendered at all, so App
  // switches to the map and bumps the nonce, and the export happens as this
  // component appears. Without the ref the same pending nonce would export
  // again every time the officer left the map tab and came back.
  const exportedRef = useRef(0)
  useEffect(() => {
    if (!exportNonce || exportNonce === exportedRef.current) return
    if (!mapRef.current) return
    exportedRef.current = exportNonce
    exportMapSheet(mapRef.current, { onDone: onExported })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [exportNonce])
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    map.getLayers().forEach((l) => l.get('key') === 'mines' && l.changed())
  }, [selectedId])

  // Swap in the chosen local raster. A COG is read in pieces over
  // HTTP range requests, so only the tiles covering the current view
  // are fetched -- which is what makes a multi-gigabyte orthophoto
  // usable in a browser at all.
  useEffect(() => {
    const map = mapRef.current
    if (!map) return

    // Always clear the previous one first, so switching rasters cannot leave
    // two stacked and so deselecting really removes it.
    if (localRef.current) {
      map.removeLayer(localRef.current)
      localRef.current = null
    }
    if (!localRaster) return

    let cancelled = false
    try {
      const src = new GeoTIFFSource({
        sources: [{ url: localRaster.url }],
        // The alpha band written during preparation. A drone survey is an
        // irregular flight polygon inside a rectangular file; without this
        // the corners land on the basemap as an opaque black rectangle.
        normalize: true,
        // Smooth, not blocky. This raster carries real detail to about 10 cm,
        // so past its native level the honest appearance is softness -- the
        // same rule the basemap follows. Nearest-neighbour would reintroduce
        // exactly the squares this whole exercise was meant to remove.
        interpolate: true,
      })
      // CC-BY: credit travels with the pixels, in the map's own corner.
      //
      // This is set afterwards rather than passed in, because OpenLayers'
      // GeoTIFF source does not forward `attributions` to its parent -- the
      // option is accepted and silently dropped, and the credit simply never
      // appears. For imagery that is free to use ONLY on condition of
      // attribution, a silent failure here is a licence breach that looks
      // like nothing at all, so it is worth the extra line and this note.
      if (localRaster.attribution) src.setAttributions(localRaster.attribution)
      // A COG that fails to load leaves a blank layer and no explanation,
      // which reads as "the feature is broken". Say so instead.
      src.on('error', () => {
        if (cancelled) return
        cbRef.current.onRasterError
          && cbRef.current.onRasterError(localRaster.file)
      })

      // WHY WebGLTileLayer AND NOT TileLayer.
      //
      // This cost an afternoon, so it is written down. A GeoTIFF source hands
      // back DataTile -- raw numeric bands -- not the decoded ImageTile that
      // the ordinary canvas tile renderer expects. Give it to a TileLayer and
      // every animation frame throws `getImage is not a function`. The layer
      // stays blank, which looks like a load failure, and the exception in the
      // render loop also stalls any view animation in progress, so the map
      // does not even travel to the raster. Two symptoms, one cause, and
      // neither of them mentions the layer class.
      //
      // WebGLTileLayer is the renderer that understands bands: it uploads them
      // as textures and composes them on the GPU, which is also what makes a
      // 340 MB orthophoto pan smoothly.
      const layer = new WebGLTileLayer({
        source: src,
        properties: { key: 'local_tiff' },
        // Above the basemap, below every vector layer -- a lease boundary
        // drawn under the imagery it is meant to be checked against would
        // defeat the purpose.
        zIndex: 5,
      })
      map.addLayer(layer)
      localRef.current = layer
    } catch {
      cbRef.current.onRasterError
        && cbRef.current.onRasterError(localRaster.file)
    }
    return () => { cancelled = true }
  }, [localRaster])

  // The zoom readout needs the current selection, and it lives in a handler
  // that is not rebuilt on every render.
  useEffect(() => { rasterRef.current = localRaster }, [localRaster])

  // Fly to a coordinate handed over from another view.
  useEffect(() => {
    const map = mapRef.current
    if (!map || !flyTo) return
    // 14 suits a mine-scale finding. A centimetre-resolution ortho covers a
    // few hundred metres, so it needs to be much closer or the layer is a
    // speck the user concludes did not load.
    map.getView().animate({ center: fromLonLat(flyTo),
                            zoom: flyZoom || 14, duration: 600 })
  }, [flyTo, flyZoom])

  // fly to a selected mine
  useEffect(() => {
    const map = mapRef.current
    if (!map || !selectedId) return
    const entry = srcRef.current.mines
    const f = entry && entry.source.getFeatures()
      .find((x) => Number(x.get('id')) === Number(selectedId))
    if (f) {
      map.getView().fit(f.getGeometry().getExtent(), {
        padding: fitPadding(map, 80), duration: 500, maxZoom: 17,
      })
    }
  }, [selectedId])

  return <div ref={elRef} className="map" />
}
