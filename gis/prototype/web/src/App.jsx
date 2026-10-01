import { useEffect, useState, useCallback } from 'react'
import MapView from './MapView'
import LeasePanel from './LeasePanel'
import Dashboard from './Dashboard'
import { api } from './api'

// Role-based views (Module 5). Field and district officers are scoped to their
// jurisdiction; the executive sees the whole State. This is the RBAC evidence
// the demo run sheet calls for.
const ROLES = [
  { key: 'field_officer',    label: 'Field Officer',    districtId: 5, sensitive: false },
  { key: 'district_officer', label: 'District Officer', districtId: 5, sensitive: true },
  { key: 'executive',        label: 'Executive',        districtId: null, sensitive: true },
]

const LAYER_DEFS = [
  { key: 'leases',        label: 'Mining lease boundaries', swatch: '#1d7a49' },
  { key: 'forest',        label: 'Reserved forest',         swatch: '#15803d' },
  { key: 'eco_sensitive', label: 'Eco-sensitive zones',     swatch: '#be185d', sensitive: true },
  { key: 'water_body',    label: 'Water bodies & tanks',    swatch: '#0284c7' },
]

export default function App() {
  const [role, setRole] = useState(ROLES[2])
  const [districts, setDistricts] = useState([])
  const [filters, setFilters] = useState({ district_id: '', status: '', mineral_id: '' })
  const [minerals, setMinerals] = useState([])

  const [layers, setLayers] = useState({})
  const [analysisLayers, setAnalysisLayers] = useState({})
  const [opacity, setOpacity] = useState({
    leases: 1, forest: 0.9, eco_sensitive: 0.9, water_body: 0.9,
    overlaps: 1, buffer: 1, versions: 1, dgps: 1,
  })

  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [view, setView] = useState('map')

  const [basemap, setBasemap] = useState('osm')
  const [swipe, setSwipe] = useState({ value: 50 })

  const [query, setQuery] = useState('')
  const [suggestions, setSuggestions] = useState([])
  const [analysis, setAnalysis] = useState(null)
  const [bufferDist, setBufferDist] = useState(500)
  const [status, setStatus] = useState('starting…')

  const effectiveDistrict = role.districtId || filters.district_id || ''

  // ---- reference data --------------------------------------------------
  useEffect(() => {
    (async () => {
      try {
        const h = await api.health()
        setStatus(`connected — ${h.leases} leases`)
        setDistricts(await api.districts())
        setMinerals(await api.minerals())
      } catch (e) {
        setStatus(`API unreachable: ${e.message}`)
      }
    })()
  }, [])

  // ---- base layers -----------------------------------------------------
  const reloadLeases = useCallback(async () => {
    try {
      const leases = await api.leaseLayer({
        district_id: effectiveDistrict || undefined,
        status: filters.status || undefined,
      })
      setLayers((prev) => ({ ...prev, leases }))
    } catch (e) {
      setStatus(`layer load failed: ${e.message}`)
    }
  }, [effectiveDistrict, filters.status])

  useEffect(() => { reloadLeases() }, [reloadLeases])

  useEffect(() => {
    (async () => {
      const [forest, eco, water] = await Promise.all([
        api.referenceLayer('forest'),
        api.referenceLayer('eco_sensitive'),
        api.referenceLayer('water_body'),
      ])
      setLayers((prev) => ({ ...prev, forest, eco_sensitive: eco, water_body: water }))
    })().catch((e) => setStatus(`reference layers failed: ${e.message}`))
  }, [])

  // Sensitive layers are hidden for roles without clearance — role-based
  // access to sensitive layers is an explicit Module 1 requirement.
  useEffect(() => {
    setOpacity((prev) => ({ ...prev, eco_sensitive: role.sensitive ? 0.9 : 0 }))
  }, [role])

  // ---- selection -------------------------------------------------------
  useEffect(() => {
    if (!selectedId) { setDetail(null); return }
    api.leaseDetail(selectedId).then(setDetail).catch((e) => setStatus(e.message))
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
  async function runOverlaps() {
    const [rows, gj] = await Promise.all([api.overlaps(), api.overlapLayer()])
    setAnalysisLayers((p) => ({ ...p, overlaps: gj, buffer: null, versions: null }))
    setAnalysis({ kind: 'overlap', rows })
    setView('map')
  }

  async function runProximity() {
    const rows = await api.proximity(true)
    setAnalysis({ kind: 'proximity', rows })
    setView('map')
  }

  async function runBuffer() {
    if (!selectedId) { setStatus('select a lease first'); return }
    const res = await api.buffer(selectedId, bufferDist)
    setAnalysisLayers((p) => ({ ...p, buffer: res.buffer, overlaps: null }))
    setAnalysis({ kind: 'buffer', ...res })
    setView('map')
  }

  async function showVersions() {
    if (!selectedId) return
    const gj = await api.boundaryVersions(selectedId)
    setAnalysisLayers((p) => ({ ...p, versions: gj }))
    setAnalysis({ kind: 'versions', rows: gj.features.map((f) => f.properties) })
  }

  function clearAnalysis() {
    setAnalysisLayers({ overlaps: null, buffer: null, versions: null, dgps: null })
    setAnalysis(null)
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <div className="emblem">DMG</div>
          <div>
            <h1>Mine Monitoring &amp; Decision Support System</h1>
            <p>Department of Mines &amp; Geology, Government of Telangana</p>
          </div>
        </div>

        <div className="search">
          <input
            value={query}
            placeholder="Search lease no., mine name, leaseholder…"
            onChange={(e) => setQuery(e.target.value)}
          />
          {suggestions.length > 0 && (
            <ul className="suggestions">
              {suggestions.map((s) => (
                <li key={s.id} onClick={() => {
                  setSelectedId(s.id); setQuery(''); setSuggestions([]); setView('map')
                }}>
                  <strong>{s.mine_name}</strong>
                  <span>{s.lease_no} · {s.district}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="topright">
          <div className="tabs">
            <button className={view === 'map' ? 'on' : ''} onClick={() => setView('map')}>Map</button>
            <button className={view === 'dashboard' ? 'on' : ''} onClick={() => setView('dashboard')}>
              Dashboards
            </button>
          </div>
          <select
            className="role"
            value={role.key}
            onChange={(e) => setRole(ROLES.find((r) => r.key === e.target.value))}
          >
            {ROLES.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}
          </select>
        </div>
      </header>

      <div className="body">
        <aside className="sidebar">
          <section>
            <h3>Layers</h3>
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
                </div>
              )
            })}
          </section>

          <section>
            <h3>Imagery</h3>
            <div className="seg">
              {['osm', 'sat', 'swipe'].map((b) => (
                <button key={b} className={basemap === b ? 'on' : ''} onClick={() => setBasemap(b)}>
                  {b === 'osm' ? 'Base map' : b === 'sat' ? 'Satellite' : 'Swipe'}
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
                <p className="hint">Drag to compare imagery — the change-detection workflow.</p>
              </>
            )}
          </section>

          <section>
            <h3>Filters</h3>
            <select
              value={effectiveDistrict}
              disabled={!!role.districtId}
              onChange={(e) => setFilters((f) => ({ ...f, district_id: e.target.value }))}
            >
              <option value="">All districts</option>
              {districts.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </select>
            {role.districtId && <p className="hint">Jurisdiction-locked by role.</p>}
            <select
              value={filters.status}
              onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value }))}
            >
              <option value="">All statuses</option>
              {['Active', 'Inactive', 'Closed', 'Abandoned'].map((s) =>
                <option key={s} value={s}>{s}</option>)}
            </select>
          </section>

          <section>
            <h3>Spatial analysis</h3>
            <button className="tool" onClick={runOverlaps}>Detect lease conflicts</button>
            <button className="tool" onClick={runProximity}>Protected-area encroachment</button>
            <div className="bufrow">
              <input
                type="number" min="50" max="20000" step="50"
                value={bufferDist}
                onChange={(e) => setBufferDist(Number(e.target.value))}
              />
              <button className="tool" onClick={runBuffer}>Buffer (m)</button>
            </div>
            <button className="tool" onClick={showVersions} disabled={!selectedId}>
              Boundary version history
            </button>
            {analysis && <button className="tool ghost" onClick={clearAnalysis}>Clear analysis</button>}
          </section>

          <div className="status">{status}</div>
        </aside>

        <main className="stage">
          {view === 'map' ? (
            <>
              <MapView
                layers={layers}
                analysisLayers={analysisLayers}
                opacity={opacity}
                selectedId={selectedId}
                onSelectLease={setSelectedId}
                swipe={swipe}
                basemap={basemap}
              />
              {analysis && (
                <div className="results">
                  <div className="results-head">
                    <strong>
                      {analysis.kind === 'overlap' && `Lease conflicts — ${analysis.rows.length} found`}
                      {analysis.kind === 'proximity' && `Encroachments — ${analysis.rows.length} found`}
                      {analysis.kind === 'buffer' && `Buffer ${bufferDist} m`}
                      {analysis.kind === 'versions' && 'Boundary versions'}
                    </strong>
                    <button onClick={clearAnalysis}>×</button>
                  </div>
                  <div className="results-body">
                    {analysis.kind === 'overlap' && analysis.rows.map((r, i) => (
                      <div className="row" key={i} onClick={() => setSelectedId(r.lease_a_id)}>
                        <span>{r.lease_a_no} ↔ {r.lease_b_no}</span>
                        <b>{r.overlap_ha} ha</b>
                      </div>
                    ))}
                    {analysis.kind === 'proximity' && analysis.rows.map((r, i) => (
                      <div className="row" key={i} onClick={() => setSelectedId(r.lease_id)}>
                        <span>{r.lease_no} → {r.reference_name}</span>
                        <b>{r.encroach_ha} ha</b>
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
                        {analysis.leases_within.map((r, i) => (
                          <div className="row" key={`l${i}`} onClick={() => setSelectedId(r.id)}>
                            <span>{r.lease_no}</span><b>{r.distance_m} m</b>
                          </div>
                        ))}
                      </>
                    )}
                    {analysis.kind === 'versions' && analysis.rows.map((r, i) => (
                      <div className="row" key={i}>
                        <span>v{r.version} · {r.source} · {r.quality}</span>
                        <b>{r.is_current ? 'current' : 'superseded'}</b>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : (
            <Dashboard
              onDrillDown={(districtId) => {
                setFilters((f) => ({ ...f, district_id: String(districtId) }))
                setView('map')
              }}
              onSelectLease={(id) => { setSelectedId(id); setView('map') }}
            />
          )}
        </main>

        {detail && view === 'map' && (
          <LeasePanel detail={detail} onClose={() => setSelectedId(null)} />
        )}
      </div>
    </div>
  )
}
