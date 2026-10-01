import { useEffect, useRef } from 'react'
import Map from 'ol/Map'
import View from 'ol/View'
import TileLayer from 'ol/layer/Tile'
import VectorLayer from 'ol/layer/Vector'
import VectorSource from 'ol/source/Vector'
import OSM from 'ol/source/OSM'
import XYZ from 'ol/source/XYZ'
import GeoJSON from 'ol/format/GeoJSON'
import { Style, Fill, Stroke, Circle as CircleStyle, Text } from 'ol/style'
import { fromLonLat } from 'ol/proj'
import { getRenderPixel } from 'ol/render'
import ScaleLine from 'ol/control/ScaleLine'
import MousePosition from 'ol/control/MousePosition'
import { createStringXY } from 'ol/coordinate'
import { defaults as defaultControls } from 'ol/control'

// Telangana, roughly centred
const CENTRE = [79.0, 17.9]
const ZOOM = 7.4

const STATUS_COLOUR = {
  Active:    ['rgba(34,139,84,0.35)',  '#1d7a49'],
  Inactive:  ['rgba(202,138,4,0.35)',  '#a16207'],
  Closed:    ['rgba(107,114,128,0.30)', '#4b5563'],
  Abandoned: ['rgba(190,24,93,0.30)',  '#9d174d'],
}

const REF_STYLE = {
  forest:        ['rgba(21,128,61,0.22)',  '#15803d'],
  eco_sensitive: ['rgba(190,24,93,0.20)',  '#be185d'],
  water_body:    ['rgba(2,132,199,0.28)',  '#0284c7'],
}

function leaseStyle(feature, selectedId) {
  const p = feature.getProperties()
  const [fill, stroke] = STATUS_COLOUR[p.status] || STATUS_COLOUR.Closed
  const selected = selectedId && Number(p.id) === Number(selectedId)
  return new Style({
    fill: new Fill({ color: selected ? 'rgba(37,99,235,0.45)' : fill }),
    stroke: new Stroke({ color: selected ? '#1d4ed8' : stroke, width: selected ? 3 : 1.2 }),
  })
}

export default function MapView({
  layers, opacity, selectedId, onSelectLease, analysisLayers, swipe, basemap,
}) {
  const elRef = useRef(null)
  const mapRef = useRef(null)
  const srcRef = useRef({})
  const swipeRef = useRef(swipe)
  const selectedRef = useRef(selectedId)

  swipeRef.current = swipe
  selectedRef.current = selectedId

  // ---- one-time map construction -------------------------------------
  useEffect(() => {
    const fmt = new GeoJSON({ featureProjection: 'EPSG:3857', dataProjection: 'EPSG:4326' })

    const osm = new TileLayer({ source: new OSM(), properties: { key: 'osm' } })
    // Second base layer drives the swipe comparison. In the delivery system
    // these are temporal satellite scenes; here it is a second tile source so
    // the interaction is real rather than mimed.
    const sat = new TileLayer({
      source: new XYZ({
        url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        attributions: 'Imagery © Esri',
        maxZoom: 19,
      }),
      properties: { key: 'sat' },
    })

    const mk = (key, style) => {
      const source = new VectorSource()
      srcRef.current[key] = { source, fmt }
      return new VectorLayer({ source, style, properties: { key } })
    }

    const forest = mk('forest', () => new Style({
      fill: new Fill({ color: REF_STYLE.forest[0] }),
      stroke: new Stroke({ color: REF_STYLE.forest[1], width: 1, lineDash: [4, 3] }),
    }))
    const eco = mk('eco_sensitive', () => new Style({
      fill: new Fill({ color: REF_STYLE.eco_sensitive[0] }),
      stroke: new Stroke({ color: REF_STYLE.eco_sensitive[1], width: 1.5, lineDash: [6, 3] }),
    }))
    const water = mk('water_body', () => new Style({
      fill: new Fill({ color: REF_STYLE.water_body[0] }),
      stroke: new Stroke({ color: REF_STYLE.water_body[1], width: 1 }),
    }))
    const leases = mk('leases', (f) => leaseStyle(f, selectedRef.current))
    const overlaps = mk('overlaps', () => new Style({
      fill: new Fill({ color: 'rgba(220,38,38,0.55)' }),
      stroke: new Stroke({ color: '#b91c1c', width: 2 }),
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
    const dgps = mk('dgps', () => new Style({
      image: new CircleStyle({
        radius: 3,
        fill: new Fill({ color: '#f59e0b' }),
        stroke: new Stroke({ color: '#78350f', width: 1 }),
      }),
    }))

    const map = new Map({
      target: elRef.current,
      layers: [osm, sat, forest, eco, water, leases, buffer, overlaps, versions, dgps],
      view: new View({ center: fromLonLat(CENTRE), zoom: ZOOM, maxZoom: 19 }),
      controls: defaultControls().extend([
        new ScaleLine(),
        // Coordinate readout on hover — an explicit Module 1 requirement.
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
      const w = map.getSize()[0] * (swipeRef.current.value / 100)
      const tl = getRenderPixel(event, [w, 0])
      const tr = getRenderPixel(event, [map.getSize()[0], 0])
      const bl = getRenderPixel(event, [w, map.getSize()[1]])
      const br = getRenderPixel(event, map.getSize())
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

    // ---- identify -------------------------------------------------------
    map.on('singleclick', (evt) => {
      const hit = map.forEachFeatureAtPixel(evt.pixel, (f, layer) =>
        layer && layer.get('key') === 'leases' ? f : undefined)
      if (hit) onSelectLease(Number(hit.get('id')))
    })

    map.on('pointermove', (evt) => {
      if (evt.dragging) return
      const hit = map.forEachFeatureAtPixel(evt.pixel, (f, l) =>
        l && l.get('key') === 'leases')
      map.getTargetElement().style.cursor = hit ? 'pointer' : ''
    })

    mapRef.current = map
    return () => { map.setTarget(null); mapRef.current = null }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ---- data updates ----------------------------------------------------
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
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
  }, [analysisLayers])

  // ---- visibility + opacity -------------------------------------------
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    map.getLayers().forEach((l) => {
      const key = l.get('key')
      if (key === 'osm') { l.setVisible(true); return }
      if (key === 'sat') { l.setVisible(basemap === 'swipe' || basemap === 'sat'); return }
      if (key in opacity) l.setOpacity(opacity[key])
      if (key in layers || key in (analysisLayers || {})) {
        l.setVisible(opacity[key] === undefined ? true : opacity[key] > 0)
      }
    })
    map.render()
  }, [opacity, basemap, layers, analysisLayers])

  // repaint swipe clip and selection highlight without rebuilding sources
  useEffect(() => { mapRef.current && mapRef.current.render() }, [swipe])
  useEffect(() => {
    const map = mapRef.current
    if (!map) return
    map.getLayers().forEach((l) => l.get('key') === 'leases' && l.changed())
  }, [selectedId])

  // fly to a selected lease
  useEffect(() => {
    const map = mapRef.current
    if (!map || !selectedId) return
    const entry = srcRef.current.leases
    const f = entry && entry.source.getFeatures()
      .find((x) => Number(x.get('id')) === Number(selectedId))
    if (f) {
      map.getView().fit(f.getGeometry().getExtent(), {
        padding: [80, 80, 80, 80], duration: 500, maxZoom: 15,
      })
    }
  }, [selectedId])

  return <div ref={elRef} className="map" />
}
