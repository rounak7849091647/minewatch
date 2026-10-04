import { useEffect, useState, useCallback, useRef, useMemo } from 'react'

import { claims, logout, isAuthenticated } from './auth'
import MapView, { IMAGERY, AVAILABLE_IMAGERY } from './MapView'
import Legend from './Legend'
import StreetView from './StreetView'
import MinePanel from './MinePanel'
import ProspectPanel from './ProspectPanel'
import Dashboard from './Dashboard'
import Worklist from './Worklist'
import RealData from './RealData'
import Cases from './Cases'
import Filing from './Filing'
import AttributeTable from './AttributeTable'
import ReviewQueue from './ReviewQueue'
import { api, fmtNum } from './api'
import { showCauseNotice } from './reports'

// Role-based views. Field and area officers are scoped to their jurisdiction;
// the executive sees the whole coalfield. Subsidence and eco-sensitive layers
// are restricted, because they carry information about people's houses.
//
// THIS USED TO BE A DROP-DOWN. An officer picked their own role, and the API
// served every district to whoever asked; the limits were a filter on the
// screen. Now the role arrives in a signed token, the gateway verifies it,
// and the database enforces it -- so what is below is a LABEL for what the
// server has already decided, not a control. Editing any of it changes what
// this browser draws and nothing about what it is served.
const ROLE_LABELS = {
  field_officer: 'Field Officer',
  area_officer: 'Area Officer',
  executive: 'Executive',
  dept_admin: 'Department Admin',
  auditor: 'Auditor',
}

function roleFromClaims(c) {
  // No token means the preview server, which has no identity at all and
  // serves every district (its /health says "auth": "disabled", which is what
  // let main.jsx mount this without a sign-in). Showing a restricted role here
  // would hide layers the server is perfectly willing to send -- the UI would
  // be inventing a limit that does not exist.
  if (!c) {
    return { key: 'preview', label: 'Preview — no sign-in',
             user: '', districtId: null, sensitive: true }
  }
  const key = Object.keys(ROLE_LABELS).find(
    (r) => (c.realm_access?.roles || []).includes(r)) || 'field_officer'
  const first = String(c.mw_districts || '').split(',').map(d => d.trim()).filter(Boolean)[0]
  return {
    key,
    label: ROLE_LABELS[key] || key,
    user: c.preferred_username || '',
    // 'all' scope means no district lock. Anything else is locked to the
    // districts the token names.
    districtId: c.mw_scope === 'all' ? null : (first ? Number(first) : null),
    sensitive: String(c.mw_sensitive) === 'true',
  }
}

const LAYER_DEFS = [
  { key: 'mines',         label: 'Mine lease boundaries', swatch: '#0f766e' },
  { key: 'pits',          label: 'Surveyed working pits', swatch: '#0f172a' },
  { key: 'dumps',         label: 'Overburden dumps',      swatch: '#a16207' },
  { key: 'subsidence',    label: 'Subsidence zones',      swatch: '#be185d', sensitive: true },
  { key: 'forest',        label: 'Reserved forest',       swatch: '#15803d' },
  { key: 'eco_sensitive', label: 'Eco-sensitive zones',   swatch: '#be185d', sensitive: true },
  { key: 'water_body',    label: 'Water bodies',          swatch: '#0284c7' },
  { key: 'habitation',    label: 'Habitation',            swatch: '#78350f' },
  { key: 'blocks',        label: 'Prospect blocks',       swatch: '#15803d' },
  { key: 'boreholes',     label: 'Exploration boreholes', swatch: '#0f172a' },
  { key: 'panoramas',     label: '360° street-level photos', swatch: '#0e7490' },
]

// Analysis kinds that map onto a statutory ground, and can therefore be
// drawn up as a show-cause draft.
const NOTICE_KINDS = ['pit', 'dump', 'forest', 'change', 'proximity']

const DEFAULT_OPACITY = {
  mines: 1, pits: 0.85, dumps: 0.9, subsidence: 0.85,
  forest: 0.9, eco_sensitive: 0.9, water_body: 0.9, habitation: 0.8,
  blocks: 0, boreholes: 0,
  overlaps: 1, violation: 1, buffer: 1, versions: 1, seams: 0, dgps: 1,
  scan: 1, available: 1, sweep: 0.85, change: 0.9, change_outside: 1,
  real_change: 0.85, imported: 0.85, real_sites: 0.95,
  panoramas: 1,
}

// Phone layout is a different layout, not a narrower one. The controls become a
// drawer, the panels become bottom sheets, and the map gets the whole screen —
// so the component needs to know which it is rather than leaving it all to CSS.
function useIsPhone() {
  const [phone, setPhone] = useState(
    () => typeof window !== 'undefined'
      && window.matchMedia('(max-width: 760px)').matches,
  )
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 760px)')
    const on = (e) => setPhone(e.matches)
    mq.addEventListener('change', on)
    return () => mq.removeEventListener('change', on)
  }, [])
  return phone
}

// Reference controls (layers, base map, filters) are things you adjust
// occasionally. Analyses are the job. Putting the former first cost 1,498 px
// of scrolling before the first button that did anything, in a 632 px window.
function Fold({ title, count, open, onToggle, children }) {
  return (
    <section className={`fold ${open ? 'open' : ''}`}>
      <button className="foldhead" onClick={onToggle} aria-expanded={open}>
        <span>{title}</span>
        {count != null && <em>{count}</em>}
        <i>{open ? '▾' : '▸'}</i>
      </button>
      {open && <div className="foldbody">{children}</div>}
    </section>
  )
}

export default function App() {
  // Recomputed rather than stored: the token is the only source, and a
  // useState here would let a stale role outlive a refresh or a sign-out.
  const role = useMemo(() => roleFromClaims(claims()), [])
  const [districts, setDistricts] = useState([])
  const [states, setStates] = useState([])
  const [minerals, setMinerals] = useState([])
  const [areas, setAreas] = useState([])
  const [filters, setFilters] = useState({
    state_id: '', district_id: '', mineral_id: '', status: '', mine_type: '', area_id: '',
  })

  const [layers, setLayers] = useState({})
  const [analysisLayers, setAnalysisLayers] = useState({})
  const [opacity, setOpacity] = useState(DEFAULT_OPACITY)

  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  // Land on what needs attention. The map is where you go to look at a
  // finding, not where you start hunting for one.
  const [view, setView] = useState('work')

  const [basemap, setBasemap] = useState('osm')
  const [imagery, setImagery] = useState('esri')
  const [zoomInfo, setZoomInfo] = useState(null)
  const [localRasters, setLocalRasters] = useState([])
  const [localRaster, setLocalRaster] = useState(null)
  const [rasterError, setRasterError] = useState(null)
  // What the backend behind us can actually do. The offline basemap needs a
  // GeoServer; offering it without one gave a silently blank map.
  const [caps, setCaps] = useState({})
  const [swipe, setSwipe] = useState({ value: 50 })

  const [query, setQuery] = useState('')
  const [suggestions, setSuggestions] = useState([])
  const [analysis, setAnalysis] = useState(null)
  const [bufferDist, setBufferDist] = useState(1000)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('starting…')

  // Prospectivity
  const [scanMode, setScanMode] = useState(false)
  // Measure mode: 'off' | 'line' | 'area'. The nonce drives clearing, because
  // a boolean only fires the effect on the first press.
  const [measure, setMeasure] = useState('off')
  const [measureNonce, setMeasureNonce] = useState(0)
  const [exportNonce, setExportNonce] = useState(0)
  const [tableLayer, setTableLayer] = useState(null)
  const [tableData, setTableData] = useState(null)
  const [zoomToFeature, setZoomToFeature] = useState(null)
  const [sheet, setSheet] = useState(null)
  const [measureText, setMeasureText] = useState('')
  const [measureCount, setMeasureCount] = useState(0)
  // The open 360 panorama, and every catalogued one so the viewer can offer
  // the nearest others without another request.
  const [panorama, setPanorama] = useState(null)
  const [panoramas, setPanoramas] = useState([])
  const [scanRadius, setScanRadius] = useState(1500)
  const [sweepCell, setSweepCell] = useState(2)
  const [assessment, setAssessment] = useState(null)

  const isPhone = useIsPhone()
  const [navOpen, setNavOpen] = useState(false)
  const [openFold, setOpenFold] = useState('')
  const [flyTo, setFlyTo] = useState(null)
  const [flyZoom, setFlyZoom] = useState(14)
  const [searchOpen, setSearchOpen] = useState(false)
  const searchRef = useRef(null)

  const effectiveDistrict = role.districtId || filters.district_id || ''

  // Leaving the drawer over the map after a tool runs hides the very thing the
  // tool just drew. On a desktop the sidebar sits beside the map so this never
  // came up.
  const closeNav = useCallback(() => setNavOpen(false), [])

  useEffect(() => {
    if (!navOpen) return
    const esc = (e) => { if (e.key === 'Escape') setNavOpen(false) }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [navOpen])

  // A drawer that stays open when the phone is rotated to landscape ends up
  // covering a layout that no longer needs covering.
  useEffect(() => { if (!isPhone) { setNavOpen(false); setSearchOpen(false) } }, [isPhone])

  useEffect(() => {
    if (searchOpen) searchRef.current?.focus()
  }, [searchOpen])

  // Coming from Real data: carry its layer over, or the map shows
  // only the synthetic leases and the finding just clicked is nowhere.
  useEffect(() => {
    if (!flyTo) return
    api.realSitesLayer()
      .then((gj) => setAnalysisLayers((p) => ({ ...p, real_sites: gj })))
      .catch(() => {})
  }, [flyTo])

  // Selected a basemap the backend cannot serve? Do not sit on a dead layer.
  useEffect(() => {
    if (basemap === 'offline' && caps.wms_basemap === false) setBasemap('osm')
  }, [basemap, caps.wms_basemap])

  // ---- reference data --------------------------------------------------
  useEffect(() => {
    (async () => {
      try {
        const h = await api.health()
        setStatus(`connected — ${h.mines} mines`)
        setCaps({ ...(h.capabilities || {}), backend: h.backend })
        setDistricts(await api.districts())
        setAreas(await api.areas())
        setStates(await api.states())
        setMinerals(await api.minerals())
        try {
          const li = await api.localImagery()
          setLocalRasters(li.rasters || [])
        } catch { /* none supplied */ }
      } catch (e) {
        setStatus(`API unreachable: ${e.message}`)
      }
    })()
  }, [])

  // ---- mine layer ------------------------------------------------------
  const reloadMines = useCallback(async () => {
    try {
      const mines = await api.mineLayer({
        state_id: filters.state_id || undefined,
        district_id: effectiveDistrict || undefined,
        mineral_id: filters.mineral_id || undefined,
        area_id: filters.area_id || undefined,
        status: filters.status || undefined,
        mine_type: filters.mine_type || undefined,
      })
      setLayers((prev) => ({ ...prev, mines }))
    } catch (e) {
      setStatus(`layer load failed: ${e.message}`)
    }
  }, [effectiveDistrict, filters.state_id, filters.mineral_id,
      filters.area_id, filters.status, filters.mine_type])

  useEffect(() => { reloadMines() }, [reloadMines])

  // ---- 360 panoramas ---------------------------------------------------
  // Loaded on its own rather than added to the reference-layer batch below:
  // that batch fails as a unit, and a missing panorama folder must not take
  // the forest and habitation layers down with it.
  const [panoramaCatalogue, setPanoramaCatalogue] = useState([])
  useEffect(() => {
    api.panoramaLayer()
      .then((gj) => setPanoramaCatalogue(gj.features || []))
      .catch(() => { /* none catalogued, or an older backend */ })
  }, [])

  // Jurisdiction applies to pictures too. A field officer's mine layer is
  // already scoped to their district, so a panorama is shown only when its
  // mine is in that layer -- otherwise pins would leak the ground of mines the
  // role cannot see. Keying off the loaded layer, rather than repeating the
  // role rule here, means there is one definition of "visible to this role".
  // A panorama tied to no mine is not about a lease and is shown to everyone.
  useEffect(() => {
    const visible = new Set((layers.mines?.features || [])
      .map((f) => Number(f.properties?.id)))
    const feats = panoramaCatalogue.filter((f) => {
      const mid = f.properties?.mine_id
      return mid == null || visible.has(Number(mid))
    })
    setLayers((prev) => ({ ...prev, panoramas: { type: 'FeatureCollection', features: feats } }))
    setPanoramas(feats.map((f) => f.properties))
    setPanorama((open) => (open && open.mine_id != null && !visible.has(Number(open.mine_id))
      ? null : open))
  }, [panoramaCatalogue, layers.mines])

  // ---- static layers ---------------------------------------------------
  useEffect(() => {
    (async () => {
      const [forest, eco, water, hab, dumps, subs, pits] = await Promise.all([
        api.referenceLayer('forest'),
        api.referenceLayer('eco_sensitive'),
        api.referenceLayer('water_body'),
        api.referenceLayer('habitation'),
        api.dumpLayer(),
        api.subsidenceLayer(),
        api.pitLayer(),
      ])
      setLayers((prev) => ({
        ...prev,
        forest, eco_sensitive: eco, water_body: water, habitation: hab,
        dumps, subsidence: subs, pits,
      }))
    })().catch((e) => setStatus(`reference layers failed: ${e.message}`))
  }, [])

  useEffect(() => {
    (async () => {
      const [blocks, boreholes] = await Promise.all([
        api.blockLayer(), api.boreholeLayer(),
      ])
      setLayers((prev) => ({ ...prev, blocks, boreholes }))
    })().catch((e) => setStatus(`prospect layers failed: ${e.message}`))
  }, [])

  // Sensitive layers are hidden for roles without clearance.
  useEffect(() => {
    setOpacity((prev) => ({
      ...prev,
      eco_sensitive: role.sensitive ? 0.9 : 0,
      subsidence: role.sensitive ? 0.85 : 0,
    }))
  }, [role])

  // ---- selection -------------------------------------------------------
  useEffect(() => {
    if (!selectedId) { setDetail(null); return }
    setAssessment(null)
    api.mineDetail(selectedId).then(setDetail).catch((e) => setStatus(e.message))
  }, [selectedId])

  // ---- search ----------------------------------------------------------
  useEffect(() => {
    if (query.length < 2) { setSuggestions([]); return }
    const t = setTimeout(() => {
      api.suggest(query).then(setSuggestions).catch(() => setSuggestions([]))
    }, 180)
    return () => clearTimeout(t)
  }, [query])

  // ---- analysis tools --------------------------------------------------
  async function run(kind, fn) {
    setBusy(true)
    closeNav()
    try {
      await fn()
      setView('map')
    } catch (e) {
      setStatus(`${kind} failed: ${e.message}`)
    } finally {
      setBusy(false)
    }
  }

  const clearOverlays = {
    overlaps: null, violation: null, buffer: null, versions: null,
    scan: null, available: null, sweep: null,
    change: null, change_outside: null, real_change: null,
    imported: null, real_sites: null,
  }

  const runOverlaps = () => run('conflict detection', async () => {
    const [rows, gj] = await Promise.all([api.overlaps(), api.overlapLayer()])
    setAnalysisLayers({ ...clearOverlays, overlaps: gj })
    setAnalysis({ kind: 'overlap', rows })
  })

  const runProximity = () => run('encroachment', async () => {
    const rows = await api.proximity(true)
    setAnalysisLayers({ ...clearOverlays })
    setAnalysis({ kind: 'proximity', rows })
  })

  const runPitBeyond = () => run('pit analysis', async () => {
    const [rows, gj] = await Promise.all([api.pitBeyond(), api.pitBeyondLayer()])
    setAnalysisLayers({ ...clearOverlays, violation: gj })
    setAnalysis({ kind: 'pit', rows })
  })

  const runDumpOutside = () => run('dump analysis', async () => {
    const [rows, gj] = await Promise.all([api.dumpOutside(), api.dumpOutsideLayer()])
    setAnalysisLayers({ ...clearOverlays, violation: gj })
    setAnalysis({ kind: 'dump', rows })
  })

  const runForestViolation = () => run('forest check', async () => {
    const [rows, gj] = await Promise.all([api.forestViolation(), api.forestViolationLayer()])
    setAnalysisLayers({ ...clearOverlays, violation: gj })
    setAnalysis({ kind: 'forest', rows })
  })

  const runChangeDetection = () => run('change detection', async () => {
    const [rows, gj, out] = await Promise.all([
      api.changeAlerts(), api.changeLayer(), api.changeOutsideLayer(),
    ])
    setAnalysisLayers({ ...clearOverlays, change: gj, change_outside: out })
    setAnalysis({ kind: 'change', rows })
  })

  // The only forward-looking view on the platform: pits ranked by how soon
  // they reach the line they are not allowed to cross.
  const runPitExpansion = () => run('pit expansion', async () => {
    const rows = await api.pitExpansion()
    setAnalysisLayers({ ...clearOverlays })
    setAnalysis({ kind: 'expansion', rows })
  })

  // The only thing on this platform looking at real ground. Everything else
  // is synthetic by design; this is Sentinel-2 over places that exist.
  const runRealChange = () => run('real imagery', async () => {
    const [res, gj] = await Promise.all([api.realChange(), api.realChangeLayer()])
    setAnalysisLayers({ ...clearOverlays, real_change: gj })
    setAnalysis({ kind: 'real', rows: res.detections || [], meta: res })
  })

  // The first real geometry in the platform. Kept visibly separate from the
  // seeded leases, because a crowd-mapped outline is not a lease.
  const runImported = () => run('imported boundaries', async () => {
    const [rep, gj] = await Promise.all([api.importedReport(), api.importedLayer()])
    if (!rep.available) { setStatus('no imported boundaries yet — run data/fetch_osm.py'); return }
    setAnalysisLayers({ ...clearOverlays, imported: gj })
    setAnalysis({ kind: 'imported', rows: gj.features.map((f) => f.properties),
                  meta: rep })
  })

  const runSubsidence = () => run('subsidence exposure', async () => {
    const rows = await api.subsidenceExposure()
    setAnalysisLayers({ ...clearOverlays })
    setAnalysis({ kind: 'subsidence', rows })
  })

  const runBuffer = () => run('buffer', async () => {
    if (!selectedId) { setStatus('select a mine first'); return }
    const res = await api.buffer(selectedId, bufferDist)
    setAnalysisLayers({ ...clearOverlays, buffer: res.buffer })
    setAnalysis({ kind: 'buffer', ...res })
  })

  const showVersions = () => run('version history', async () => {
    if (!selectedId) return
    const gj = await api.boundaryVersions(selectedId)
    setAnalysisLayers({ ...clearOverlays, versions: gj })
    setAnalysis({ kind: 'versions', rows: gj.features.map((f) => f.properties) })
  })

  const showSeams = () => run('seams', async () => {
    if (!selectedId) return
    const gj = await api.seamLayer(selectedId)
    setLayers((p) => ({ ...p, seams: gj }))
    setOpacity((p) => ({ ...p, seams: 0.9 }))
  })

  // Dismissing the result list and clearing the map are different intentions.
  // Folding them together meant the moment you closed the list to actually look
  // at the violation you had just found, it vanished from the map with it.
  // --- prospectivity ----------------------------------------------------
  function showProspects() {
    setOpacity((p) => ({ ...p, blocks: 0.9 }))
  }

  const rankProspects = () => run('prospectivity', async () => {
    const rows = await api.prospectivity()
    showProspects()
    setAnalysisLayers({ ...clearOverlays })
    setAnalysis({ kind: 'prospects', rows })
  })

  const openBlock = (id) => run('block assessment', async () => {
    const a = await api.blockAssess(id)
    showProspects()
    setAnalysisLayers({ ...clearOverlays, available: a.available_geojson })
    setAssessment(a)
    setSelectedId(null)
  })

  const runSweep = () => run('sweep', async () => {
    // Defaulting to the first district alphabetically put the sweep on
    // Adilabad, which has no prospect blocks at all, so the button looked
    // broken. Fall back to a district that actually has ground to sweep.
    let district = effectiveDistrict
    if (!district) {
      const rows = await api.prospectivity()
      const counts = {}
      rows.forEach((r) => {
        const d = districts.find((x) => x.name === r.district)
        if (d) counts[d.id] = (counts[d.id] || 0) + 1
      })
      const best = Object.entries(counts).sort((a, b) => b[1] - a[1])[0]
      district = best ? Number(best[0]) : districts[0]?.id
    }
    if (!district) { setStatus('no districts loaded'); return }
    const res = await api.sweep(district, sweepCell)
    const name = (districts.find((d) => String(d.id) === String(district)) || {}).name
    if (res.detail) {
      // Say so where the results would have been, not only in the status line.
      setAnalysisLayers({ ...clearOverlays })
      setAnalysis({ kind: 'sweep', rows: [], summary: null,
                    empty: `${name}: ${res.detail}` })
      return
    }
    setAnalysisLayers({ ...clearOverlays, sweep: res.cells })
    setAssessment(null)
    setAnalysis({ kind: 'sweep', rows: res.ranked, summary: res.summary,
                  district: name })
  })

  const scanAt = (lon, lat) => run('scan', async () => {
    const a = await api.scan(lon, lat, scanRadius)
    setAnalysisLayers({
      ...clearOverlays,
      scan: a.scan_geojson,
      available: a.available_geojson,
    })
    setAssessment(a)
    setSelectedId(null)
    setScanMode(false)
  })

  // A finding is only useful if somebody can act on it. These are the
  // analysis kinds that map onto a statutory ground.
  const NOTICE_GROUND = {
    pit: 'pit_beyond', dump: 'dump_outside', forest: 'forest_violation',
    change: 'change_detection', proximity: 'encroachment',
  }

  const draftNoticeByGround = (ground, mineId) => run('notice draft', async () => {
    if (!ground || !mineId) return
    const doc = await api.notice(ground, mineId)
    if (doc.detail) { setStatus(doc.detail); return }
    showCauseNotice(doc)
    setStatus(`draft ${doc.reference} opened in a new tab`)
  })

  const draftNotice = (kind, mineId) => run('notice draft', async () => {
    const ground = NOTICE_GROUND[kind]
    if (!ground || !mineId) return
    const doc = await api.notice(ground, mineId)
    if (doc.detail) { setStatus(doc.detail); return }
    showCauseNotice(doc)
    // A status line left saying "failed" after a later run succeeded is worse
    // than no status line at all.
    setStatus(`draft ${doc.reference} opened in a new tab`)
  })

  function hideList() {
    setAnalysis((a) => (a ? { ...a, collapsed: true } : a))
  }

  // On a phone the detail sheet and the results list would occupy the same
  // bottom half of the screen. The detail sheet wins while it is open and the
  // list comes back when it closes, rather than the two fighting over z-index.
  const sheetOpen = isPhone && view === 'map' && (!!detail || !!assessment)

  function clearAnalysis() {
    setAnalysisLayers({ ...clearOverlays })
    setAnalysis(null)
  }

  return (
    <div className="app">
      <header className="topbar">
        <button
          className="burger"
          aria-label={navOpen ? 'Close controls' : 'Open controls'}
          aria-expanded={navOpen}
          onClick={() => setNavOpen((v) => !v)}
        >
          {navOpen ? '✕' : '☰'}
        </button>

        <div className="brand">
          <div className="emblem">MW</div>
          <div className="brandtext">
            <h1>
              <span className="bn">MineWatch</span>
              <span className="bt"> — Mineral Monitoring &amp; Decision Support</span>
            </h1>
            <p>Telangana · Odisha · Andhra Pradesh — synthetic demonstration data</p>
          </div>
        </div>

        <button
          className="iconbtn searchtoggle"
          aria-label="Search mines"
          onClick={() => { setSearchOpen((v) => !v); if (searchOpen) setQuery('') }}
        >
          ⌕
        </button>

        <div className={`search ${searchOpen ? 'open' : ''}`}>
          <input
            ref={searchRef}
            value={query}
            placeholder="Search mine name, code or block…"
            onChange={(e) => setQuery(e.target.value)}
          />
          {suggestions.length > 0 && (
            <ul className="suggestions">
              {suggestions.map((s) => (
                <li key={s.id} onClick={() => {
                  setSelectedId(s.id); setQuery(''); setSuggestions([])
                  setView('map'); setSearchOpen(false); closeNav()
                }}>
                  <strong>{s.mine_name}</strong>
                  <span>{s.mine_code} · {s.block_name} · {s.area}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="topright">
          <div className="tabs">
            <button className={view === 'work' ? 'on' : ''} onClick={() => setView('work')}>
              Worklist
            </button>
            <button className={view === 'queue' ? 'on' : ''}
                    onClick={() => setView('queue')}>
              Queue
            </button>
            <button className={view === 'cases' ? 'on' : ''}
                    onClick={() => setView('cases')}>
              Cases
            </button>
            {/* The write side. Last of the working tabs rather than first:
                an officer reaches it after seeing what needs attention, not
                before. */}
            <button className={view === 'filing' ? 'on' : ''}
                    onClick={() => setView('filing')}>
              File
            </button>
            <button className={view === 'real' ? 'on' : ''}
                    onClick={() => setView('real')}>
              Real data
            </button>
            <button className={view === 'map' ? 'on' : ''} onClick={() => setView('map')}>Map</button>
            <button className={view === 'dashboard' ? 'on' : ''} onClick={() => setView('dashboard')}>
              Dashboards
            </button>
          </div>
          {/* On a phone the tabs and the role select together leave the product
              name nothing to render into — it collapsed to zero width. The role
              is switched rarely, so it moves into the drawer and the name
              stays on screen. */}
          {!isPhone && (
            <div className="who">
              <span className="role" title={role.user ? `Signed in as ${role.user}` : role.label}>
                {role.label}
              </span>
              {/* Nothing to sign out of when no token was ever issued; the
                  button would bounce the preview user to a Keycloak that is
                  not running. */}
              {isAuthenticated() && (
                <button className="signout" onClick={logout}>Sign out</button>
              )}
            </div>
          )}
        </div>
      </header>

      <div className="body">
        {navOpen && <div className="scrim" onClick={closeNav} aria-hidden="true" />}
        <aside className={`sidebar ${navOpen ? 'open' : ''}`}>
          {isPhone && (
            <section>
              <h3>{isAuthenticated() ? 'Signed in as' : 'Access'}</h3>
              <p className="who-line">{role.user
                ? <><strong>{role.user}</strong> — {role.label}</>
                : <strong>{role.label}</strong>}</p>
              <p className="hint">
                {role.districtId
                  ? `Jurisdiction: district ${role.districtId}. `
                  : 'Jurisdiction: all districts. '}
                {role.sensitive
                  ? 'Cleared for subsidence and eco-sensitive layers.'
                  : 'Subsidence and eco-sensitive layers are withheld.'}
                {' '}{isAuthenticated()
                  ? 'This comes from your sign-in and is enforced by the server.'
                  : 'The preview server has no sign-in and applies no limits.'}
              </p>
              {isAuthenticated() && (
                <button className="signout" onClick={logout}>Sign out</button>
              )}
            </section>
          )}

          <Fold title="Map layers" count={LAYER_DEFS.length}
                open={openFold === 'layers'}
                onToggle={() => setOpenFold(openFold === 'layers' ? '' : 'layers')}>
            {LAYER_DEFS.map((l) => {
              const blocked = l.sensitive && !role.sensitive
              return (
                <div className={`layer ${blocked ? 'blocked' : ''}`} key={l.key}>
                  <label>
                    <input
                      type="checkbox"
                      disabled={blocked}
                      checked={(opacity[l.key] ?? 1) > 0}
                      onChange={(e) => setOpacity((p) => ({
                        ...p, [l.key]: e.target.checked ? 0.9 : 0,
                      }))}
                    />
                    <span className="swatch" style={{ background: l.swatch }} />
                    {l.label}
                  </label>
                  {blocked
                    ? <span className="norole">restricted for this role</span>
                    : (
                      <input
                        type="range" min="0" max="1" step="0.05"
                        value={opacity[l.key] ?? 1}
                        onChange={(e) => setOpacity((p) => ({
                          ...p, [l.key]: Number(e.target.value),
                        }))}
                      />
                    )}
                  {/* The rows behind the shapes. Offered only on a layer the
                      officer may see and has switched on, because a table of
                      a hidden layer invites the question of whether it is
                      showing rows the map is not. */}
                  {!blocked && (opacity[l.key] ?? 1) > 0 && (
                    <button
                      className={`attrbtn ${tableLayer === l.key ? 'on' : ''}`}
                      title={`Attributes of ${l.label}`}
                      onClick={() => { setView('map'); setTableLayer(
                        (k) => (k === l.key ? null : l.key)) }}
                    >
                      ▤
                    </button>
                  )}
                </div>
              )
            })}
          </Fold>

          <Fold title="Base map & filters"
                open={openFold === 'view'}
                onToggle={() => setOpenFold(openFold === 'view' ? '' : 'view')}>
            <h3>Base map</h3>
            <div className="seg">
              {[
                ['osm', 'Street'],
                ['sat', 'Satellite'],
                ['swipe', 'Swipe'],
                // The offline base is our own GeoServer WMS out of PostGIS.
                // Whether that exists is a property of the backend, not of
                // the build, so the server is asked rather than guessed at.
                // Offering it without a GeoServer behind it produced a blank
                // map: the tile request fell through to the SPA and returned
                // index.html with a 200, so OpenLayers parsed HTML as a PNG.
                ...(caps.wms_basemap ? [['offline', 'Offline']] : []),
              ].map(([b, lbl]) => (
                <button key={b} className={basemap === b ? 'on' : ''} onClick={() => setBasemap(b)}>
                  {lbl}
                </button>
              ))}
            </div>
            {basemap === 'swipe' && (
              <>
                <input
                  type="range" min="0" max="100"
                  value={swipe.value}
                  onChange={(e) => setSwipe({ value: Number(e.target.value) })}
                />
                <p className="hint">Drag to compare imagery dates — the change-detection workflow.</p>
              </>
            )}
            {(basemap === 'sat' || basemap === 'swipe') && (
              <>
                <select
                  value={imagery}
                  onChange={(e) => setImagery(e.target.value)}
                  style={{ marginTop: 7 }}
                >
                  {Object.entries(AVAILABLE_IMAGERY).map(([k, v]) => (
                    <option key={k} value={k}>{v.label}</option>
                  ))}
                </select>
                <p className="hint">{IMAGERY[imagery].note}</p>
                {localRasters.length > 0 && (
                  <>
                    <h3 style={{ marginTop: 16 }}>Supplied imagery</h3>
                    <select
                      value={localRaster ? localRaster.file : ''}
                      onChange={(e) => {
                        const r = localRasters.find(
                          (x) => x.file === e.target.value) || null
                        setLocalRaster(r)
                        setRasterError(null)
                        // Selecting a raster and staying put shows nothing:
                        // a drone ortho covers a few hundred metres, and the
                        // odds of already looking at it are nil. Go there.
                        if (r && r.bbox) {
                          setFlyZoom(19)
                          setFlyTo([(r.bbox[0] + r.bbox[2]) / 2,
                                    (r.bbox[1] + r.bbox[3]) / 2])
                        }
                      }}
                    >
                      <option value="">None</option>
                      {localRasters.map((r) => (
                        <option key={r.file} value={r.file}>
                          {r.label}
                          {r.resolution_m ? ` — ${r.resolution_m} m/px` : ''}
                        </option>
                      ))}
                    </select>
                    {localRaster && (
                      <>
                        <p className="hint">
                          {localRaster.source || 'source not described'}
                          {localRaster.acquired
                            ? ` · flown ${localRaster.acquired}` : ''}
                          {' · '}{localRaster.size_mb} MB
                          {!localRaster.described && (
                            <> · <b>not described in manifest.json</b>, so its
                            resolution is unknown rather than assumed</>
                          )}
                        </p>
                        {localRaster.resolution_m && (
                          <p className="hint">
                            <b>{(localRaster.resolution_m * 100).toFixed(1)} cm
                            per pixel</b>, measured from the file rather than
                            taken from its metadata
                            {localRaster.resolution_source_m
                              && Math.abs(localRaster.resolution_source_m
                                          - localRaster.resolution_m) > 0.002 && (
                              <> — the source file reads{' '}
                              {(localRaster.resolution_source_m * 100).toFixed(1)}
                              {' '}cm in its own projection; the difference is the
                              Web Mercator scale factor at this latitude, not a
                              loss of detail</>
                            )}
                            . That is about{' '}
                            <b>{Math.round(0.6 / localRaster.resolution_m)}×
                            finer</b> than the satellite basemap here.
                          </p>
                        )}
                        {localRaster.compression && (
                          <p className="hint">
                            Stored as {localRaster.compression.toUpperCase()}.
                            {localRaster.compression === 'webp'
                              || localRaster.compression === 'jpeg'
                              ? ' Colour is a lossy re-encode of the source;'
                                + ' the pixel grid is unchanged, so distances'
                                + ' measured here are unaffected.'
                              : ' Lossless.'}
                          </p>
                        )}
                        {localRaster.mining_features_within_2km > 0 && (
                          <p className="hint">
                            {localRaster.mining_features_within_2km} mining
                            feature(s) recorded in OpenStreetMap within 2 km.
                            {localRaster.note ? ` ${localRaster.note}` : ''}
                          </p>
                        )}
                        {localRaster.attribution && (
                          <p className="hint">
                            {/* CC-BY permits the reuse and requires the
                                credit. This is that credit. */}
                            © {localRaster.attribution}
                          </p>
                        )}
                        {rasterError === localRaster.file && (
                          <p className="hint bad">
                            <b>This raster did not load.</b> It is reachable but
                            the browser could not read it as a Cloud-Optimized
                            GeoTIFF. Re-run{' '}
                            <code>python data/fetch_ortho.py</code> to rebuild it.
                          </p>
                        )}
                      </>
                    )}
                  </>
                )}
              </>
            )}
            {zoomInfo && (
              <p className="hint zoomread">
                Zoom {zoomInfo.zoom} · <b>{zoomInfo.metresPerPixel} m/pixel</b>
                {zoomInfo.lat != null && (
                  <> · {zoomInfo.lat.toFixed(4)}, {zoomInfo.lon.toFixed(4)}</>
                )}
                {/* A supplied raster overrides the basemap's limit, but only
                    over the ground it actually covers. Saying "enlarged, not
                    sharper" while the screen shows genuine 10 cm drone pixels
                    would be worse than saying nothing at all. */}
                {zoomInfo.rasterNativeZoom != null ? (
                  zoomInfo.zoom > zoomInfo.rasterNativeZoom ? (
                    <>
                      {' '}· <span className="overzoom">
                        past z{zoomInfo.rasterNativeZoom}, the native
                        resolution of {zoomInfo.rasterLabel} — enlarged
                      </span>
                    </>
                  ) : (
                    <>
                      {' '}· <span className="native">
                        real drone pixels to z{zoomInfo.rasterNativeZoom} here
                        ({(zoomInfo.rasterResolution * 100).toFixed(0)} cm)
                      </span>
                    </>
                  )
                ) : (basemap === 'sat' || basemap === 'swipe')
                  && zoomInfo.nativeMaxZoom != null && (
                  zoomInfo.zoom > zoomInfo.nativeMaxZoom ? (
                    <>
                      {' '}· <span className="overzoom">
                        past z{zoomInfo.nativeMaxZoom}, the deepest imagery
                        this ground has — enlarged, not sharper
                      </span>
                    </>
                  ) : (
                    <>
                      {' '}· <span className="native">
                        real pixels to z{zoomInfo.nativeMaxZoom} here
                      </span>
                    </>
                  )
                )}
              </p>
            )}
            {basemap === 'offline' && (
              <p className="hint">
                Served by our own GeoServer WMS out of PostGIS. No external tile
                service — the portal works with the network unplugged.
              </p>
            )}

            <h3 style={{ marginTop: 16 }}>Filters</h3>
            <select
              value={filters.state_id}
              onChange={(e) => setFilters((f) => ({
                ...f, state_id: e.target.value, district_id: '', area_id: '',
              }))}
            >
              <option value="">All states</option>
              {states.map((st) => (
                <option key={st.id} value={st.id}>{st.name} ({st.mines})</option>
              ))}
            </select>
            <select
              value={filters.mineral_id}
              onChange={(e) => setFilters((f) => ({ ...f, mineral_id: e.target.value }))}
            >
              <option value="">All minerals</option>
              {minerals.map((mn) => (
                <option key={mn.id} value={mn.id}>{mn.name} ({mn.mines})</option>
              ))}
            </select>
            <select
              value={effectiveDistrict}
              disabled={!!role.districtId}
              onChange={(e) => setFilters((f) => ({ ...f, district_id: e.target.value }))}
            >
              <option value="">All districts</option>
              {districts
                .filter((d) => !filters.state_id
                  || String(d.state_id) === String(filters.state_id))
                .map((d) => (
                  <option key={d.id} value={d.id}>{d.name}</option>
                ))}
            </select>
            {role.districtId && <p className="hint">Jurisdiction-locked by role.</p>}
            <select
              value={filters.area_id}
              onChange={(e) => setFilters((f) => ({ ...f, area_id: e.target.value }))}
            >
              <option value="">All areas</option>
              {areas.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
            <select
              value={filters.mine_type}
              onChange={(e) => setFilters((f) => ({ ...f, mine_type: e.target.value }))}
            >
              <option value="">All mine types</option>
              {['Opencast', 'Underground', 'Mixed'].map((s) =>
                <option key={s} value={s}>{s}</option>)}
            </select>
            <select
              value={filters.status}
              onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value }))}
            >
              <option value="">All statuses</option>
              {['Producing', 'Developing', 'Suspended', 'Closed', 'Abandoned'].map((s) =>
                <option key={s} value={s}>{s}</option>)}
            </select>
          </Fold>

          <section>
            <h3>Compliance analysis</h3>
            <button className="tool" onClick={runPitBeyond} disabled={busy}>
              Pit beyond sanctioned boundary
            </button>
            <button className="tool" onClick={runPitExpansion} disabled={busy}>
              Pit expansion &amp; breach forecast
            </button>
            <button className="tool" onClick={runChangeDetection} disabled={busy}>
              New excavation from imagery
            </button>
            <button className="tool" onClick={runRealChange} disabled={busy}>
              Real Sentinel-2 change (live archive)
            </button>
            <button className="tool" onClick={runImported} disabled={busy}>
              Imported real boundaries (OSM)
            </button>
            <button className="tool" onClick={runForestViolation} disabled={busy}>
              Forest worked without diversion
            </button>
            <button className="tool" onClick={runDumpOutside} disabled={busy}>
              OB dump outside lease
            </button>
            <button className="tool" onClick={runOverlaps} disabled={busy}>
              Lease boundary conflicts
            </button>
            <button className="tool" onClick={runProximity} disabled={busy}>
              Protected-area encroachment
            </button>
            <button className="tool" onClick={runSubsidence} disabled={busy}>
              Subsidence over habitation
            </button>
          </section>

          <section>
            <h3>Prospectivity</h3>
            <button className="tool" onClick={rankProspects} disabled={busy}>
              Rank all prospects
            </button>
            <div className="bufrow">
              <select value={sweepCell}
                      onChange={(e) => setSweepCell(Number(e.target.value))}>
                {[1, 1.5, 2, 3, 4].map((c) => (
                  <option key={c} value={c}>{c} km</option>
                ))}
              </select>
              <button className="tool" onClick={runSweep} disabled={busy}>
                Sweep the district
              </button>
            </div>
            <div className="bufrow">
              <input
                type="number" min="200" max="8000" step="100"
                value={scanRadius}
                onChange={(e) => setScanRadius(Number(e.target.value))}
              />
              <button
                className={`tool ${scanMode ? 'armed' : ''}`}
                onClick={() => {
                  // Arming the scan and then leaving the drawer over the map
                  // means there is no map left to tap.
                  setMeasure('off')
                  setScanMode((v) => !v)
                  closeNav()
                }}
                disabled={busy}
              >
                {scanMode ? (isPhone ? 'Tap the map…' : 'Click the map…') : 'Scan a location (m)'}
              </button>
            </div>
            <p className="hint">
              Scan asks what is under any ground you click — resource, drilling
              confidence, and what legally stands in the way.
            </p>
            {/* This sits two controls below "Real Sentinel-2 change (live
                archive)", which genuinely reads the open satellite archive.
                Without saying so, the two look equally real. The arithmetic
                here is real and the boreholes under it are not, and that is
                the distinction the rest of this platform is careful about. */}
            <p className="hint disclaimer">
              <b>The boreholes are synthetic.</b> The scoring, the influence
              areas and the refusal to estimate on undrilled ground are all
              real arithmetic — but they run over 362 invented boreholes, not
              a Directorate's exploration data. Nothing here is a resource
              statement. The satellite change detection above, and the Real
              data tab, are the parts that touch real ground.
            </p>
          </section>

          <section>
            <h3>Spatial tools</h3>
            <div className="bufrow">
              {/* Any distance, because the server computes the buffer when
                  asked. The serverless build could only offer four exported
                  ones. */}
              <input
                type="number" min="100" max="25000" step="100"
                value={bufferDist}
                onChange={(e) => setBufferDist(Number(e.target.value))}
              />
              <button className="tool" onClick={runBuffer} disabled={busy || !selectedId}>
                Buffer (m)
              </button>
            </div>
            <button className="tool" onClick={showVersions} disabled={busy || !selectedId}>
              Boundary version history
            </button>
            <button className="tool" onClick={showSeams} disabled={busy || !selectedId}>
              Show coal seams
            </button>

            {/* Measure. Hectares are the unit every finding on this platform is
                expressed in, and until now there was no way to check one
                against the ground. Arming it disarms scan: both own the click,
                and leaving each other armed makes the next tap ambiguous. */}
            <div className="measrow">
              <button
                className={`tool ${measure === 'line' ? 'armed' : ''}`}
                onClick={() => {
                  setScanMode(false)
                  setMeasure((m) => (m === 'line' ? 'off' : 'line'))
                }}
              >
                {measure === 'line' ? 'Measuring…' : 'Measure distance'}
              </button>
              <button
                className={`tool ${measure === 'area' ? 'armed' : ''}`}
                onClick={() => {
                  setScanMode(false)
                  setMeasure((m) => (m === 'area' ? 'off' : 'area'))
                }}
              >
                {measure === 'area' ? 'Measuring…' : 'Measure area'}
              </button>
            </div>
            {measure !== 'off' && (
              <p className="hint">
                Click to place points, double-click to finish. Measured on the
                ellipsoid, so hectares agree with the detectors.
              </p>
            )}
            {(measure !== 'off' || measureCount > 0) && (
              <button
                className="tool ghost"
                onClick={() => { setMeasure('off'); setMeasureNonce((n) => n + 1) }}
              >
                {measureCount > 0
                  ? `Clear ${measureCount} measurement${measureCount === 1 ? '' : 's'}`
                  : 'Clear measurements'}
              </button>
            )}
            {/* A map sheet. A screenshot of a map is evidence of nothing --
                it cannot be overlaid, measured or checked against a boundary.
                This writes a PNG with a .pgw and a .prj beside it, so it
                drops into QGIS at the right place and the right scale, which
                is what a GIS cell needs when a notice has to carry a map. */}
            <button
              className="tool"
              onClick={() => { setSheet(null); setView('map'); setExportNonce((n) => n + 1) }}
            >
              Save map sheet (PNG + world file)
            </button>
            {sheet && (
              <p className="hint">
                {sheet.width}×{sheet.height} px at{' '}
                {sheet.resolution_m} m per pixel, georeferenced in EPSG:3857.
                Stamped as synthetic, in the image.
              </p>
            )}
            {analysis && <button className="tool ghost" onClick={clearAnalysis}>Clear analysis</button>}
          </section>

          <div className="status">
            {status}
            {caps.backend && (
              <div className="staticnote">
                Backend: {caps.backend}. Scan, sweep and buffer are computed
                per request, not looked up.
              </div>
            )}
          </div>
        </aside>

        <main className="stage">
          {view === 'work' ? (
            <Worklist
              onOpenMine={(id) => { setSelectedId(id); setView('map') }}
              onDraft={(ground, mineId) => draftNoticeByGround(ground, mineId)}
            />
          ) : view === 'queue' ? (
            <ReviewQueue onOpenedCase={() => setView('cases')} />
          ) : view === 'cases' ? (
            <Cases />
          ) : view === 'filing' ? (
            <Filing />
          ) : view === 'real' ? (
            <RealData onFly={(c) => { setFlyZoom(14); setFlyTo(c); setView('map') }} />
          ) : view === 'map' ? (
            <>
              <MapView
                layers={layers}
                analysisLayers={analysisLayers}
                opacity={opacity}
                selectedId={selectedId}
                onSelectMine={setSelectedId}
                swipe={swipe}
                basemap={basemap}
                scanMode={scanMode}
                onScan={scanAt}
                onSelectBlock={openBlock}
                imagery={imagery}
                onZoom={setZoomInfo}
                flyTo={flyTo}
                localRaster={localRaster}
                onRasterError={setRasterError}
                flyZoom={flyZoom}
                measure={measure}
                measureNonce={measureNonce}
                onMeasure={setMeasureText}
                onMeasureCount={setMeasureCount}
                onSelectPanorama={setPanorama}
                exportNonce={exportNonce}
                onExported={setSheet}
                tableLayer={tableLayer}
                onTableRows={setTableData}
                zoomToFeature={zoomToFeature}
              />
              {tableLayer && (
                <AttributeTable
                  data={tableData}
                  layerLabel={(LAYER_DEFS.find((l) => l.key === tableLayer)
                               || {}).label}
                  onZoom={(id) => setZoomToFeature(
                    // A new object each time, so showing the same feature
                    // twice still fires the effect in MapView.
                    typeof id === 'number' ? id : String(id))}
                  onClose={() => { setTableLayer(null); setTableData(null) }}
                />
              )}
              <Legend
                layers={layers}
                analysisLayers={analysisLayers}
                opacity={opacity}
              />
              {panorama && (
                <StreetView
                  panorama={panorama}
                  all={panoramas}
                  onOpen={setPanorama}
                  onClose={() => setPanorama(null)}
                  onShowOnMap={(p) => {
                    setFlyZoom(17)
                    setFlyTo([p.lon, p.lat])
                    setPanorama(null)
                  }}
                />
              )}
              {/* With the controls in a drawer there is nothing on screen to say
                  the scan is armed, so the tap that follows looks like it did
                  nothing until the result appears. */}
              {scanMode && (
                <div className="armedbar">
                  <span>Tap anywhere on the map to scan {scanRadius} m around it</span>
                  <button onClick={() => setScanMode(false)}>Cancel</button>
                </div>
              )}
              {/* The reading follows the cursor while the shape is being drawn.
                  Putting it over the map rather than in the sidebar matters on
                  a phone, where the sidebar is a closed drawer. */}
              {measure !== 'off' && (
                <div className="measbar">
                  <span className="measval">{measureText || (measure === 'area'
                    ? 'Click to outline an area'
                    : 'Click to start measuring')}</span>
                  <button onClick={() => setMeasure('off')}>Done</button>
                </div>
              )}
              {busy && <div className="working">Working…</div>}
              {analysis && !analysis.collapsed && !sheetOpen && (
                <ResultsPanel
                  analysis={analysis}
                  bufferDist={bufferDist}
                  onSelect={analysis.kind === 'prospects' ? openBlock : setSelectedId}
                  onScanCell={(lon, lat) => scanAt(lon, lat)}
                  onDraftNotice={draftNotice}
                  onClose={hideList}
                />
              )}
              {analysis && analysis.collapsed && !sheetOpen && (
                <button
                  className="reopen"
                  onClick={() => setAnalysis((a) => ({ ...a, collapsed: false }))}
                >
                  Show results
                </button>
              )}
            </>
          ) : (
            <Dashboard
              onDrillDown={(districtId) => {
                setFilters((f) => ({ ...f, district_id: String(districtId) }))
                setView('map')
              }}
              onSelectMine={(id) => { setSelectedId(id); setView('map') }}
              onSelectProspect={(id) => openBlock(id)}
            />
          )}
        </main>

        {detail && !assessment && view === 'map' && (
          <MinePanel detail={detail} onClose={() => setSelectedId(null)} />
        )}

        {assessment && view === 'map' && (
          <ProspectPanel
            assessment={assessment}
            onOpenBlock={openBlock}
            onClose={() => {
              setAssessment(null)
              setAnalysisLayers((p) => ({ ...p, scan: null, available: null }))
            }}
          />
        )}
      </div>
    </div>
  )
}

function ResultsPanel({ analysis, bufferDist, onSelect, onClose, onScanCell,
                        onDraftNotice }) {
  const titles = {
    overlap:  `Lease conflicts — ${analysis.rows?.length ?? 0}`,
    proximity: `Encroachments — ${analysis.rows?.length ?? 0}`,
    pit:      `Pit beyond boundary — ${analysis.rows?.length ?? 0}`,
    dump:     `Dumps outside lease — ${analysis.rows?.length ?? 0}`,
    forest:   `Forest without diversion — ${analysis.rows?.length ?? 0}`,
    subsidence: `Subsidence over habitation — ${analysis.rows?.length ?? 0}`,
    change: `New excavation outside boundary — ${analysis.rows?.length ?? 0}`,
    real: `Real satellite — ${analysis.rows?.length ?? 0} observations`,
    imported: `Imported boundaries — ${analysis.rows?.length ?? 0}`,
    // A breached pit is not "within 3 years", it is already over the line.
    // Folding the two together understates one and overstates the other.
    expansion: (() => {
      const rs = analysis.rows || []
      const over = rs.filter((r) => r.urgency === 'Breached').length
      const soon = rs.filter((r) => r.years_to_breach > 0 && r.years_to_breach <= 3).length
      return `Pit expansion — ${over} beyond the line, ${soon} within 3 years`
    })(),
    buffer:   `Buffer ${bufferDist} m`,
    versions: 'Boundary versions',
    prospects: `Prospects ranked — ${analysis.rows?.length ?? 0}`,
    sweep: analysis.empty
      ? 'Sweep — nothing to sweep'
      : `Sweep ${analysis.district || ''} — ${analysis.summary?.cells_with_data ?? 0} cells with drilling`,
  }

  return (
    <div className="results">
      <div className="results-head">
        <strong>{titles[analysis.kind]}</strong>
        <button onClick={onClose}>×</button>
      </div>
      {NOTICE_KINDS.includes(analysis.kind) && analysis.rows?.length > 0 && (
        <div className="sweepnote">
          Each row can be drawn up as a show-cause draft carrying its own
          arithmetic and the provision relied on — click <b>draft</b>.
        </div>
      )}
      <div className="results-body">
        {analysis.kind === 'overlap' && analysis.rows.map((r, i) => (
          <div className="row" key={i} onClick={() => onSelect(r.mine_a_id)}>
            <span>{r.mine_a_code} ↔ {r.mine_b_code}</span>
            <b>{r.overlap_ha} ha</b>
          </div>
        ))}
        {analysis.kind === 'proximity' && analysis.rows.map((r, i) => (
          <div className="row" key={i} onClick={() => onSelect(r.mine_id)}>
            <span>{r.mine_code} → {r.reference_name}</span>
            <b>{r.encroach_ha} ha
              <a className="draft" onClick={(e) => {
                e.stopPropagation(); onDraftNotice('proximity', r.mine_id)
              }}>draft</a></b>
          </div>
        ))}
        {analysis.kind === 'pit' && analysis.rows.map((r, i) => (
          <div className="row danger" key={i} onClick={() => onSelect(r.mine_id)}>
            <span>{r.mine_code} · pit {fmtNum(r.pit_ha, 1)} ha</span>
            <b>{r.beyond_ha} ha beyond ({r.pct_beyond}%)
              <a className="draft" onClick={(e) => {
                e.stopPropagation(); onDraftNotice('pit', r.mine_id)
              }}>draft</a></b>
          </div>
        ))}
        {analysis.kind === 'dump' && analysis.rows.map((r, i) => (
          <div className="row danger" key={i} onClick={() => onSelect(r.mine_id)}>
            <span>{r.mine_code} · {r.dump_name}</span>
            <b>{r.outside_ha} ha outside
              <a className="draft" onClick={(e) => {
                e.stopPropagation(); onDraftNotice('dump', r.mine_id)
              }}>draft</a></b>
          </div>
        ))}
        {analysis.kind === 'forest' && analysis.rows.map((r, i) => (
          <div className="row danger" key={i} onClick={() => onSelect(r.mine_id)}>
            <span>
              {r.mine_code}
              {r.no_diversion_on_record ? ' · no Stage-II on record' : ''}
            </span>
            <b>{r.undiverted_ha} ha undiverted
              <a className="draft" onClick={(e) => {
                e.stopPropagation(); onDraftNotice('forest', r.mine_id)
              }}>draft</a></b>
          </div>
        ))}
        {analysis.kind === 'change' && (
          <>
            <div className="sweepnote">
              Vegetation index differenced between two dates, corrected for the
              scene-wide seasonal shift, thresholded and vectorised. Amber is
              change inside the lease — mines expand, that is expected. Red is
              change outside it.
            </div>
            {analysis.rows.map((r, i) => (
              <div className="row danger" key={i} onClick={() => onSelect(r.mine_id)}>
                <span>{r.mine_code} · {r.change_ha} ha changed</span>
                <b>{r.outside_boundary_ha} ha outside ({r.pct_outside}%)
                  <a className="draft" onClick={(e) => {
                    e.stopPropagation(); onDraftNotice('change', r.mine_id)
                  }}>draft</a></b>
              </div>
            ))}
          </>
        )}
        {analysis.kind === 'real' && (
          <>
            <div className="sweepnote">
              <b>Real imagery, real ground.</b> Optical rows are Sentinel-2
              NDVI differenced between two dry seasons. Radar rows are
              Sentinel-1 terrain-corrected backscatter, which works through
              monsoon cloud — over Talcher there were <b>ten radar passes and
              zero usable optical scenes</b> in Jun–Sep 2025. Radar is the more
              sensitive and the less specific of the two: it responds to
              surface roughness and wetness as well as vegetation, so it finds
              more and means less per hectare. These are <b>not</b> the
              synthetic mines. New bare ground is a prompt to look at the
              lease, not by itself evidence of anything.
              {analysis.meta?.early_window && (
                <> Windows {analysis.meta.early_window} → {analysis.meta.late_window}.</>
              )}
            </div>
            {analysis.rows.map((r, i) => (
              <div className="row" key={i}
                   title={`${r.early.id} → ${r.late.id}`}>
                <span>
                  <b className="vdot" style={{ background: '#7c3aed' }} />
                  {r.name} · {r.mineral} · {r.district}, {r.state}
                  <br />
                  <small style={{ color: 'var(--muted)' }}>
                    <b>{r.sensor}</b> · {r.early.datetime} → {r.late.datetime} ·
                    {' '}{r.patches} patches · largest {r.largest_patch_ha} ha
                    {r.relative_orbit != null && (
                      <> · orbit {r.relative_orbit} {r.orbit_state} ·
                        {' '}{r.stacked_passes} passes stacked
                        {r.cross_checked_vh ? ' · VV+VH agree' : ''}</>
                    )}
                  </small>
                </span>
                <b>{r.change_ha} ha</b>
              </div>
            ))}
            {(analysis.meta?.skipped || []).map((sk, i) => (
              <div className="row muted" key={`s${i}`}>
                <span>{sk.aoi} — not detected</span><b>{sk.reason}</b>
              </div>
            ))}
          </>
        )}
        {analysis.kind === 'imported' && (
          <>
            <div className="sweepnote">
              <b>Real ground, not a lease register.</b> Crowd-mapped outlines of
              visible workings from OpenStreetMap, passed through the same
              geometry validation the seeded polygons face. They carry
              <b> no legal status</b> — a sanctioned extent may be larger or
              smaller than what a mapper traced from imagery.
              {analysis.meta?.report && (
                <> {analysis.meta.report.accepted} of{' '}
                  {analysis.meta.report.features_offered} offered features were
                  accepted ({analysis.meta.report.acceptance_pct}%).</>
              )}
            </div>
            {analysis.rows.map((r, i) => (
              <div className="row" key={i}>
                <span>
                  <b className="vdot" style={{ background: '#b45309' }} />
                  {r.name || r.source_id}
                  <br />
                  <small style={{ color: 'var(--muted)' }}>
                    {r.operator || 'operator not mapped'}
                    {r.mineral ? ` · ${r.mineral}` : (r.osm_resource ? ` · ${r.osm_resource}` : '')}
                  </small>
                </span>
                <b>{r.area_ha} ha</b>
              </div>
            ))}
          </>
        )}
        {analysis.kind === 'expansion' && (
          <>
            <div className="sweepnote">
              Growth measured across every survey of each pit, not from the last
              pair — two consecutive flights can be months apart and one of them
              in a wet season. The date is a linear extrapolation of that rate:
              a prompt to go and look, not a prediction.
            </div>
            {analysis.rows.map((r, i) => (
              <div className={`row ${['Breached', 'Imminent'].includes(r.urgency) ? 'danger' : ''}`}
                   key={i} onClick={() => onSelect(r.mine_id)}>
                <span>
                  <b className={`vdot u-${r.urgency.toLowerCase()}`} />
                  {r.mine_code} · {r.area_ha_per_year} ha/yr · edge {r.edge_advance_m_per_year} m/yr
                </span>
                <b>
                  {r.urgency}
                  {r.years_to_breach ? ` · ${r.years_to_breach} yr` : ''}
                </b>
              </div>
            ))}
          </>
        )}
        {analysis.kind === 'subsidence' && analysis.rows.map((r, i) => (
          <div className="row danger" key={i} onClick={() => onSelect(r.mine_id)}>
            <span>{r.habitation} · {r.risk_level}</span>
            <b>{fmtNum(r.population)} people</b>
          </div>
        ))}
        {analysis.kind === 'buffer' && (
          <>
            {analysis.reference_within.map((r, i) => (
              <div className="row" key={`r${i}`}>
                <span>{r.intersects ? '⚠ ' : ''}{r.name} ({r.layer_type})</span>
                <b>{r.distance_m} m</b>
              </div>
            ))}
            {analysis.mines_within.map((r, i) => (
              <div className="row" key={`m${i}`} onClick={() => onSelect(r.id)}>
                <span>{r.mine_code} · {r.mine_type}</span><b>{r.distance_m} m</b>
              </div>
            ))}
          </>
        )}
        {analysis.kind === 'sweep' && analysis.empty && (
          <div className="sweepnote">{analysis.empty}</div>
        )}
        {analysis.kind === 'sweep' && !analysis.empty && (
          <>
            <div className="sweepnote">
              {analysis.summary.cells_total} cells at {analysis.summary.cell_km} km ·
              {' '}{analysis.summary.total_recoverable_mt} Mt across drilled cells.
              Cell tonnages are indicative and sum only approximately — a hole
              near a cell edge has its area of influence clipped by the grid.
              Use this to decide where to look, then scan.
            </div>
            {analysis.rows.map((r, i) => (
              <div className="row" key={i}
                   onClick={() => onScanCell && onScanCell(r.lon, r.lat)}>
                <span>
                  <b className={`vdot v-${r.verdict.toLowerCase().replace(/ /g, '-')}`} />
                  Cell {r.cell} · {r.method} · {r.boreholes} BH
                </span>
                <b>{r.recoverable_mt} Mt</b>
              </div>
            ))}
          </>
        )}
        {analysis.kind === 'prospects' && analysis.rows.map((r, i) => (
          <div className="row" key={i} onClick={() => onSelect(r.block_id)}>
            <span>
              <b className={`vdot v-${r.verdict.toLowerCase().replace(/ /g, '-')}`} />
              {r.block_code} · {r.method.method}
            </span>
            <b>
              {r.resource.recoverable_mt === null
                ? r.verdict
                : `${r.resource.recoverable_mt} Mt`}
            </b>
          </div>
        ))}
        {analysis.kind === 'versions' && analysis.rows.map((r, i) => (
          <div className="row" key={i}>
            <span>v{r.version} · {r.source} · {r.quality}</span>
            <b>{r.is_current ? 'current' : 'superseded'}</b>
          </div>
        ))}
      </div>
    </div>
  )
}
