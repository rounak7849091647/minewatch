import { useEffect, useState } from 'react'
import { api } from './api'
import WatchPanel from './WatchPanel'

/**
 * The findings with nothing invented in them.
 *
 * Given a view of its own rather than a layer among the others, because the
 * distinction between these and the 140 seeded mines is the single most
 * important thing a viewer of this platform has to hold on to. Everything on
 * this page can be checked against a public archive by somebody who does not
 * trust it. Almost nothing on the Worklist page can.
 */
export default function RealData({ onFly }) {
  const [d, setD] = useState(null)
  const [err, setErr] = useState(null)

  useEffect(() => {
    let live = true
    api.realSites()
      .then((x) => { if (live) setD(x) })
      .catch((e) => { if (live) setErr(e.message) })
    return () => { live = false }
  }, [])

  if (err) return <div className="work"><p className="hint">Failed: {err}</p></div>
  if (!d) return <div className="work"><p className="hint">Loading…</p></div>

  if (!d.available || !d.findings.length) {
    return (
      <div className="work">
        <h2>Real observations</h2>
        <p className="hint">
          Nothing yet. Run <code>data/detect_real.py --sar</code>, then{' '}
          <code>data/fetch_osm.py</code>, then{' '}
          <code>data/detect_real_sites.py</code>.
        </p>
      </div>
    )
  }

  const s = d.summary
  return (
    <div className="work">
      <header className="workhead">
        <div>
          <h2>Real observations</h2>
          <p>
            {s.total} findings on {s.named_workings} named workings ·{' '}
            {s.total_changed_ha} ha · {s.both_sensors} sites seen independently
            by both optical and radar
          </p>
        </div>
      </header>

      <WatchPanel />

      <div className="realnote">
        <b>Nothing on this page is generated.</b> {d.what_this_is} Every scene
        identifier below can be pulled from the open archive and checked.
        <div className="realnot">
          <b>What it is not:</b> {d.what_this_is_not}
        </div>
      </div>

      <ol className="worklist">
        {d.findings.map((f, i) => (
          <li key={i} className="workrow">
            <div className="wr-band">
              <span className="bandtag b-real">
                {String(f.sensor).includes('SAR') ? 'Radar' : 'Optical'}
              </span>
            </div>
            <div className="wr-body">
              <div className="wr-title">
                <button className="linkish"
                        onClick={() => onFly && onFly(f.centroid)}>
                  {f.site_name}
                </button>
                <span className="wr-label">
                  {f.changed_ha} ha of new bare ground
                  {f.pct_of_site != null && (
                    <> · {f.pct_of_site}% of the mapped working</>
                  )}
                </span>
              </div>
              <div className="wr-reason">
                {f.from_date} → {f.to_date} · {f.sensor} · {f.index_used}
              </div>
              <div className="wr-detail">
                {f.early_scene} → {f.late_scene}
              </div>
              <div className="wr-meta">
                {f.site_operator || 'operator not mapped'}
                {f.site_mineral ? ` · ${f.site_mineral}` : ''} ·{' '}
                {f.district}, {f.state} · outline {f.site_area_ha} ha from{' '}
                {f.site_source}
              </div>
            </div>
          </li>
        ))}
      </ol>
    </div>
  )
}
