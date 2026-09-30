import { useEffect, useState } from 'react'
import { api } from './api'

/**
 * What needs attention, in one order.
 *
 * This is the landing view, and that is the whole point of it. The platform
 * previously opened on a bare map of 140 polygons behind fifty sidebar
 * controls, and answered "what do I do first?" only if you already knew which
 * of seventeen analyses to run. An officer should not have to know the shape
 * of the software to use it.
 *
 * Rows are deliberately tall and text-heavy. A dense table would fit more on
 * screen and would be the wrong trade: each of these is a decision about
 * somebody's licence, and the measurement, the threshold it crossed and the
 * finding in its own terms all have to be legible without a second click.
 */

const BAND_ORDER = ['Critical', 'High', 'Medium', 'Low']

/**
 * Raising a case from a finding.
 *
 * The evidence sent here is what the row already states -- the measurement,
 * its unit, the threshold it crossed, and the sentence explaining why that
 * band. Those are frozen server-side at open and never recomputed, so the
 * figure an officer acts on is the figure they will be asked about later.
 *
 * It reports the outcome in place rather than navigating away. An officer
 * working down a list of findings is doing exactly that, and taking them to a
 * different view after every one would make the list unusable.
 */
function RaiseCase({ finding: a }) {
  const [state, setState] = useState('idle')
  const [msg, setMsg] = useState(null)

  async function raise() {
    setState('busy'); setMsg(null)
    try {
      const c = await api.openCase({
        actor: 'field.officer',
        subject_type: 'mine',
        subject_id: a.mine_code,
        finding_kind: a.kind,
        severity: (a.band || '').toLowerCase() || undefined,
        note: a.reason,
        evidence: {
          measure: a.measure,
          measure_value: a.measure_value,
          measure_unit: a.measure_unit,
          threshold: a.threshold,
          detail: a.detail,
          reason: a.reason,
          mine_name: a.mine_name,
          operator: a.operator,
          district: a.district,
          state: a.state,
          mineral: a.mineral,
          // Which backend computed it, so a case opened against the
          // demonstration seed is never mistaken for one raised on real ground.
          source: 'worklist',
        },
      })
      setState('done'); setMsg(c.case_id)
    } catch (e) {
      setState('idle'); setMsg(e.message)
    }
  }

  if (state === 'done') {
    return <span className="wr-raised">Case {msg}</span>
  }
  return (
    <>
      <button className="wr-case" disabled={state === 'busy'} onClick={raise}>
        {state === 'busy' ? 'Opening…' : 'Open case'}
      </button>
      {msg && <span className="wr-raiseerr">{msg}</span>}
    </>
  )
}

export default function Worklist({ onOpenMine, onDraft }) {
  const [data, setData] = useState(null)
  const [err, setErr] = useState(null)
  const [band, setBand] = useState('')
  const [kind, setKind] = useState('')

  useEffect(() => {
    let live = true
    api.worklist({ band: band || undefined, kind: kind || undefined })
      .then((d) => { if (live) setData(d) })
      .catch((e) => { if (live) setErr(e.message) })
    return () => { live = false }
  }, [band, kind])

  if (err) return <div className="work"><p className="hint">Worklist failed: {err}</p></div>
  if (!data) return <div className="work"><p className="hint">Loading…</p></div>

  const s = data.summary
  const kinds = Object.entries(s.by_kind).sort((a, b) => b[1] - a[1])

  return (
    <div className="work">
      <header className="workhead">
        <div>
          <h2>What needs attention</h2>
          <p>
            {s.total} open findings across {s.mines_affected} mines ·{' '}
            {s.actionable} carry a statutory ground
            {s.needs_inspection_first > 0 && (
              <> · {s.needs_inspection_first} need ground verification first</>
            )}
          </p>
        </div>
        <div className="bandrow">
          {BAND_ORDER.map((b) => (
            <button
              key={b}
              className={`bandchip b-${b.toLowerCase()} ${band === b ? 'on' : ''}`}
              onClick={() => setBand(band === b ? '' : b)}
              disabled={!s.by_band[b]}
            >
              <b>{s.by_band[b]}</b>
              <span>{b}</span>
            </button>
          ))}
        </div>
      </header>

      <div className="workfilters">
        <button className={`kindchip ${kind === '' ? 'on' : ''}`}
                onClick={() => setKind('')}>
          All kinds
        </button>
        {kinds.map(([k, n]) => (
          <button key={k} className={`kindchip ${kind === k ? 'on' : ''}`}
                  onClick={() => setKind(kind === k ? '' : k)}>
            {k.replace(/_/g, ' ')} <b>{n}</b>
          </button>
        ))}
      </div>

      {data.items.length === 0 && (
        <p className="hint">Nothing matches that filter.</p>
      )}

      <ol className="worklist">
        {/* Keyed by the finding, not by position. With an index key React
            reuses the row component when the filter changes, and the "Case
            raised" confirmation stays with the slot rather than the finding --
            which put a case id for one mine on another mine's row. */}
        {data.items.map((a) => (
          <li key={`${a.mine_code}:${a.kind}:${a.detail}`}
              className={`workrow b-${a.band.toLowerCase()}`}>
            <div className="wr-band">
              <span className={`bandtag b-${a.band.toLowerCase()}`}>{a.band}</span>
            </div>
            <div className="wr-body">
              <div className="wr-title">
                <button className="linkish" onClick={() => onOpenMine(a.mine_id)}>
                  {a.mine_code}
                </button>
                <span className="wr-label">{a.label}</span>
              </div>
              <div className="wr-reason">{a.reason}</div>
              <div className="wr-detail">{a.detail}</div>
              <div className="wr-meta">
                {a.mine_name} · {a.operator} · {a.district}, {a.state} · {a.mineral}
              </div>
              {a.inspection_first && (
                <div className="wr-warn">
                  Imagery indicates a change of surface condition. Verify on the
                  ground before issuing anything.
                </div>
              )}
            </div>
            <div className="wr-act">
              <button className="wr-open" onClick={() => onOpenMine(a.mine_id)}>
                Open
              </button>
              {a.ground && (
                <button className="wr-draft"
                        onClick={() => onDraft(a.ground, a.mine_id)}>
                  Draft notice
                </button>
              )}
              <RaiseCase finding={a} />
            </div>
          </li>
        ))}
      </ol>

      <p className="hint workfoot">
        Ordered by {data.ordering}. Bands are thresholds, not a score — every
        row states the measurement and the threshold it crossed, because an
        officer has to justify acting on it and an operator is entitled to
        contest it.
      </p>
    </div>
  )
}
