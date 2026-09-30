import { useEffect, useState } from 'react'
import { api, fmtNum, fmtCurrency, fmtDate } from './api'

/**
 * Executive dashboard with GIS-linked drill-down (Module 4). Clicking a
 * district row filters the map — the bidirectional synchronisation the bid
 * commits to.
 *
 * Charts are hand-rolled CSS rather than a charting library, deliberately: it
 * keeps the offline fallback working and the bundle small. Apache Superset is
 * the delivery answer for configurable dashboards; this is the demo surface.
 */
export default function Dashboard({ onDrillDown, onSelectLease }) {
  const [data, setData] = useState(null)
  const [anomalies, setAnomalies] = useState([])
  const [watchlist, setWatchlist] = useState([])
  const [expiring, setExpiring] = useState([])
  const [err, setErr] = useState(null)

  useEffect(() => {
    Promise.all([api.summary(), api.anomalies(3.5), api.watchlist(), api.expiring(365)])
      .then(([s, a, w, e]) => { setData(s); setAnomalies(a); setWatchlist(w); setExpiring(e) })
      .catch((e) => setErr(e.message))
  }, [])

  if (err) return <div className="dash"><p className="hint">Dashboard failed: {err}</p></div>
  if (!data) return <div className="dash"><p className="hint">Loading…</p></div>

  const { totals, revenue, by_district, by_mineral, by_status, production_trend } = data
  const maxProd = Math.max(...production_trend.map((p) => Number(p.quantity)), 1)
  const maxDistrict = Math.max(...by_district.map((d) => d.leases), 1)

  return (
    <div className="dash">
      <div className="kpis">
        <Kpi label="Total leases" value={fmtNum(totals.total_leases)}
             sub={`${fmtNum(totals.active_leases)} active`} />
        <Kpi label="Area under lease" value={`${fmtNum(totals.total_area_ha)} ha`} />
        <Kpi label="Revenue demanded" value={fmtCurrency(revenue.demanded)}
             sub={`${revenue.collection_efficiency_pct}% collected`} />
        <Kpi label="Outstanding" value={fmtCurrency(revenue.outstanding)} tone="warn" />
        <Kpi label="Boundary conflicts" value={fmtNum(totals.overlap_conflicts)} tone="danger" />
        <Kpi label="Protected encroachments" value={fmtNum(totals.protected_encroachments)} tone="danger" />
        <Kpi label="Expiring in 180 d" value={fmtNum(totals.expiring_180d)} tone="warn" />
      </div>

      <div className="grid">
        <Card title="Leases by district" hint="Click a row to filter the map">
          {by_district.map((d) => (
            <div className="brow" key={d.district_id} onClick={() => onDrillDown(d.district_id)}>
              <span className="blabel">{d.district}</span>
              <div className="btrack">
                <div className="bfill" style={{ width: `${(d.leases / maxDistrict) * 100}%` }} />
              </div>
              <span className="bval">{d.leases}</span>
              <span className="bval muted">{fmtCurrency(d.outstanding)}</span>
            </div>
          ))}
        </Card>

        <Card title="Production trend" hint="Monthly, all leases">
          <div className="trend">
            {production_trend.map((p, i) => (
              <div key={i} className="tbar"
                   style={{ height: `${(Number(p.quantity) / maxProd) * 100}%` }}
                   title={`${p.month}: ${fmtNum(p.quantity)}`} />
            ))}
          </div>
        </Card>

        <Card title="Leases by mineral">
          {by_mineral.slice(0, 8).map((m) => (
            <div className="brow" key={m.mineral}>
              <span className="blabel">{m.mineral}</span>
              <div className="btrack">
                <div className="bfill alt"
                     style={{ width: `${(m.leases / by_mineral[0].leases) * 100}%` }} />
              </div>
              <span className="bval">{m.leases}</span>
            </div>
          ))}
        </Card>

        <Card title="Status distribution">
          {by_status.map((s) => (
            <div className="brow" key={s.status}>
              <span className="blabel">{s.status}</span>
              <div className="btrack">
                <div className={`bfill st-${s.status.toLowerCase()}`}
                     style={{ width: `${(s.leases / totals.total_leases) * 100}%` }} />
              </div>
              <span className="bval">{s.leases}</span>
            </div>
          ))}
        </Card>

        <Card title="Unauthorized-mining risk watchlist"
              hint="Spatial conflict × operational anomaly — every score decomposes">
          <table className="tbl">
            <thead>
              <tr><th>Lease</th><th>District</th><th>Overlap</th><th>Encroach</th><th>Score</th></tr>
            </thead>
            <tbody>
              {watchlist.slice(0, 10).map((r) => (
                <tr key={r.lease_id} onClick={() => onSelectLease(r.lease_id)}>
                  <td>{r.lease_no}</td>
                  <td>{r.district}</td>
                  <td>{r.overlap_ha} ha</td>
                  <td>{r.encroach_ha} ha</td>
                  <td><b className="score">{r.risk_score}</b></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="Production anomalies"
              hint="Robust z-score ≥ 3.5, with the deviation stated">
          <table className="tbl">
            <thead>
              <tr><th>Lease</th><th>Month</th><th>Observed</th><th>vs median</th><th>z</th></tr>
            </thead>
            <tbody>
              {anomalies.slice(0, 10).map((a, i) => (
                <tr key={i} onClick={() => onSelectLease(a.lease_id)}>
                  <td>{a.lease_no}</td>
                  <td>{fmtDate(a.period_start)}</td>
                  <td>{fmtNum(a.quantity)}</td>
                  <td><b>{a.times_median}×</b></td>
                  <td>{a.robust_z}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="Leases expiring within 12 months">
          <table className="tbl">
            <thead><tr><th>Lease</th><th>District</th><th>Expiry</th><th>Days</th></tr></thead>
            <tbody>
              {expiring.slice(0, 10).map((e) => (
                <tr key={e.id} onClick={() => onSelectLease(e.id)}>
                  <td>{e.lease_no}</td>
                  <td>{e.district}</td>
                  <td>{fmtDate(e.expiry_date)}</td>
                  <td><b>{e.days_to_expiry}</b></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>
    </div>
  )
}

function Kpi({ label, value, sub, tone }) {
  return (
    <div className={`kpi ${tone || ''}`}>
      <span className="klabel">{label}</span>
      <span className="kvalue">{value}</span>
      {sub && <span className="ksub">{sub}</span>}
    </div>
  )
}

function Card({ title, hint, children }) {
  return (
    <section className="card">
      <header>
        <h3>{title}</h3>
        {hint && <span className="hint">{hint}</span>}
      </header>
      <div className="cardbody">{children}</div>
    </section>
  )
}
