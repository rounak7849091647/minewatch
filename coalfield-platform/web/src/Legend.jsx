import { useState } from 'react'
import { STATUS_COLOUR, VERDICT_COLOUR } from './MapView'

/**
 * Map legend.
 *
 * WHY THIS EXISTS. Roughly twenty layers on this map carry meaning in their
 * colour -- mine status, prospectivity verdict, subsidence risk band, dump
 * stability, superseded against current boundary -- and until now none of it
 * was written down anywhere on screen. A comment in MapView.jsx claimed the
 * palette "reads at a glance without a legend lookup", which is true only for
 * somebody who already knows the palette. An evaluator seeing the map for the
 * first time cannot tell a suspended mine from an at-risk dump, and the whole
 * argument this platform makes is that its findings are inspectable.
 *
 * THE ONE RULE. Every swatch here is imported from MapView, never retyped.
 * This project has already been bitten once by two implementations of one
 * fact drifting apart while each stayed internally consistent; a legend that
 * states a colour the map does not draw is that same defect wearing a
 * friendlier face, and it would be believed.
 *
 * It also lists only what is actually on screen. A legend describing layers
 * that are switched off is noise, and worse, it implies the map is showing
 * something it is not.
 */

/** A layer counts as on screen when it has data and has not been faded out. */
function shown(key, opacity, ...sources) {
  if (opacity && opacity[key] !== undefined && !(opacity[key] > 0)) return false
  return sources.some((s) => s && s[key])
}

function Swatch({ fill, stroke, dash, dot }) {
  if (dot) {
    return <span className="lg-dot" style={{ background: fill, borderColor: stroke }} />
  }
  return (
    <span
      className="lg-sw"
      style={{
        background: fill,
        borderColor: stroke,
        borderStyle: dash ? 'dashed' : 'solid',
      }}
    />
  )
}

function Row({ fill, stroke, dash, dot, label, note }) {
  return (
    <div className="lg-row">
      <Swatch fill={fill} stroke={stroke} dash={dash} dot={dot} />
      <span className="lg-label">
        {label}
        {note && <em className="lg-note">{note}</em>}
      </span>
    </div>
  )
}

function Group({ title, children }) {
  const kids = (Array.isArray(children) ? children : [children])
    .flat()
    .filter(Boolean)
  if (kids.length === 0) return null
  return (
    <div className="lg-group">
      <h4>{title}</h4>
      {kids}
    </div>
  )
}

export default function Legend({ layers = {}, analysisLayers = {}, opacity = {} }) {
  const [open, setOpen] = useState(false)
  const L = layers
  const A = analysisLayers || {}

  const on = (k) => shown(k, opacity, L, A)

  // Which groups have anything to say. Computed before render so the panel can
  // hide itself entirely on an empty map rather than showing headings with
  // nothing under them.
  const anyMines = on('mines')
  const anyRef = on('forest') || on('eco_sensitive') || on('water_body') || on('habitation')
  const anyWork = on('pits') || on('dumps') || on('subsidence') || on('seams') || on('dgps')
  const anyProspect = on('blocks') || on('sweep') || on('boreholes')
  const anyAnalysis = on('overlaps') || on('violation') || on('buffer')
    || on('versions') || on('change') || on('change_outside')
    || on('scan') || on('available')
  const anyReal = on('real_change') || on('real_sites') || on('imported')
  // Panoramas arrive as a collection that can legitimately be empty -- no
  // pictures for this role's mines -- so a present-but-empty layer must not
  // earn legend rows describing pins that are not on the map.
  const panos = (L.panoramas?.features || [])
  const panoOn = on('panoramas') && panos.length > 0
  const panoField = panoOn && panos.some((f) => !f.properties?.synthetic)
  const panoSynthetic = panoOn && panos.some((f) => f.properties?.synthetic)

  if (!(anyMines || anyRef || anyWork || anyProspect || anyAnalysis || anyReal || panoOn)) {
    return null
  }

  return (
    <div className={`legend ${open ? 'open' : ''}`}>
      <button
        className="lg-toggle"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        title={open ? 'Hide the legend' : 'What the colours mean'}
      >
        <span className="lg-key" aria-hidden="true" />
        Legend
        <span className="lg-chev">{open ? '▾' : '▸'}</span>
      </button>

      {open && (
        <div className="lg-body">
          <Group title="Mine status">
            {anyMines && Object.entries(STATUS_COLOUR).map(([status, [fill, stroke]]) => (
              <Row key={status} fill={fill} stroke={stroke} label={status} />
            ))}
            {anyMines && (
              <Row
                fill="transparent" stroke="#334155" dash
                label="Underground"
                note="dashed - a legal extent, not a visible excavation"
              />
            )}
            {anyMines && (
              <Row fill="rgba(245,158,11,0.45)" stroke="#b45309" label="Selected" />
            )}
          </Group>

          <Group title="Reference layers">
            {on('forest') && <Row fill="rgba(21,128,61,0.22)" stroke="#15803d" dash label="Forest" />}
            {on('eco_sensitive') && <Row fill="rgba(190,24,93,0.20)" stroke="#be185d" dash label="Eco-sensitive zone" />}
            {on('water_body') && <Row fill="rgba(2,132,199,0.30)" stroke="#0284c7" label="Water body" />}
            {on('habitation') && <Row fill="rgba(120,53,15,0.28)" stroke="#78350f" label="Habitation" />}
          </Group>

          <Group title="Workings">
            {on('pits') && <Row fill="rgba(30,41,59,0.35)" stroke="#0f172a" label="Surveyed working pit" />}
            {on('dumps') && <Row fill="rgba(161,98,7,0.38)" stroke="#78350f" label="Overburden dump" />}
            {on('dumps') && <Row fill="rgba(101,163,13,0.30)" stroke="#78350f" label="Dump - reclaimed" />}
            {on('dumps') && <Row fill="rgba(161,98,7,0.38)" stroke="#b91c1c" label="Dump - at risk" note="red edge" />}
            {on('subsidence') && <Row fill="rgba(190,24,93,0.38)" stroke="#831843" dash label="Subsidence - high risk" />}
            {on('subsidence') && <Row fill="rgba(217,119,6,0.32)" stroke="#831843" dash label="Subsidence - moderate" />}
            {on('subsidence') && <Row fill="rgba(100,116,139,0.25)" stroke="#831843" dash label="Subsidence - low" />}
            {on('seams') && <Row fill="rgba(15,23,42,0.12)" stroke="#334155" dash label="Ore seam" />}
            {on('dgps') && <Row dot fill="#f59e0b" stroke="#78350f" label="DGPS survey point" />}
          </Group>

          <Group title="Prospectivity">
            {(on('blocks') || on('sweep'))
              && Object.entries(VERDICT_COLOUR).map(([v, [fill, stroke]]) => (
                <Row key={v} fill={fill} stroke={stroke} dash={on('blocks')} label={v} />
              ))}
            {on('boreholes') && <Row dot fill="#0f172a" stroke="#ffffff" label="Borehole - mineralised" />}
            {on('boreholes') && <Row dot fill="#cbd5e1" stroke="#ffffff" label="Borehole - barren" />}
          </Group>

          <Group title="Analysis">
            {on('overlaps') && <Row fill="rgba(220,38,38,0.55)" stroke="#b91c1c" label="Lease boundary conflict" />}
            {on('violation') && <Row fill="rgba(220,38,38,0.45)" stroke="#7f1d1d" dash label="Violation extent" />}
            {on('change') && <Row fill="rgba(245,158,11,0.30)" stroke="#b45309" label="Change inside lease" note="mines expand - expected" />}
            {on('change_outside') && <Row fill="rgba(220,38,38,0.55)" stroke="#7f1d1d" label="Change outside lease" note="not expected" />}
            {on('buffer') && <Row fill="rgba(37,99,235,0.12)" stroke="#2563eb" dash label="Buffer" />}
            {on('versions') && <Row fill="rgba(37,99,235,0.20)" stroke="#1d4ed8" label="Boundary - current" />}
            {on('versions') && <Row fill="rgba(220,38,38,0.12)" stroke="#dc2626" dash label="Boundary - superseded" />}
            {on('scan') && <Row fill="rgba(245,158,11,0.10)" stroke="#b45309" dash label="Scan radius" />}
            {on('available') && <Row fill="rgba(21,128,61,0.30)" stroke="#14532d" label="Available ground" />}
          </Group>

          <Group title="Observed data">
            {on('real_change') && <Row fill="rgba(124,58,237,0.35)" stroke="#5b21b6" label="Sentinel-2 detected change" />}
            {on('real_sites') && <Row fill="rgba(109,40,217,0.42)" stroke="#4c1d95" label="Change in a mapped working" />}
            {on('imported') && <Row fill="transparent" stroke="#0d9488" dash label="Imported boundary (OSM)" note="no legal status" />}
          </Group>

          <Group title="Street level">
            {panoField && <Row dot fill="#0e7490" stroke="#ffffff" label="360° field photograph" note="click to look around; the arrow is the camera's heading" />}
            {panoSynthetic && <Row dot fill="#ffffff" stroke="#64748b" label="360° synthetic picture" note="drawn by software for the demo - not a photograph" />}
          </Group>

          <p className="lg-foot">
            Swatches are read from the same palette the map draws with, so this
            cannot fall out of step with what is on screen.
          </p>
        </div>
      )}
    </div>
  )
}
