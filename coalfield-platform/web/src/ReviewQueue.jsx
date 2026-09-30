import { useEffect, useState } from 'react'
import { api, fmtDate, fmtNum } from './api'

/**
 * What the watcher found, before anybody has looked at it.
 *
 * WHY THIS SCREEN EXISTS. `data/monitor.py` closes the loop: new imagery
 * lands, the leases it covers are re-examined, and what it found is written
 * to a review queue. Until now nothing read that file. The automation ran,
 * wrote its findings to disk, and no officer could see them — which is the
 * exact failure this platform was built against, reproduced inside it.
 *
 * WHY IT STOPS SHORT OF OPENING CASES ITSELF. The monitor deliberately does
 * not open cases: doing so names an operator, freezes evidence and starts a
 * clock, and an automated pipeline should not assert a breach nobody has
 * looked at. So the last step is a person, here. The entry already carries
 * the evidence that would be frozen, so opening a case is a decision rather
 * than a re-derivation — the figures in the case are the figures on screen.
 *
 * THE DISTINCTION THIS SCREEN HAS TO KEEP. An empty queue means the monitor
 * ran and nothing crossed the threshold. A queue that was never built means
 * nothing has looked at all. Those are opposite facts and they must not
 * render the same way.
 */
export default function ReviewQueue({ onOpenedCase }) {
  const [data, setData] = useState(null)
  const [err, setErr] = useState(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let live = true
    api.reviewQueue()
      .then((d) => { if (live) { setData(d); setErr(null) } })
      .catch((e) => { if (live) setErr(e.message) })
    return () => { live = false }
  }, [reload])

  if (err) return <div className="work"><p className="hint">Review queue failed: {err}</p></div>
  if (!data) return <div className="work"><p className="hint">Loading…</p></div>

  // Never run is not the same as found nothing.
  if (!data.ran) {
    return (
      <div className="work">
        <header className="workhead">
          <div>
            <h2>Review queue</h2>
            <p>Nothing has looked yet.</p>
          </div>
        </header>
        <p className="hint warnhint">{data.note}</p>
      </div>
    )
  }

  const run = data.last_run

  return (
    <div className="work">
      <header className="workhead">
        <div>
          <h2>Review queue</h2>
          <p>
            {data.awaiting_review} awaiting review of {data.total} queued
            {run && <> · last run {fmtDate(run.started)}</>}
          </p>
        </div>
        {run && (
          <div className="chainchip ok">
            <b>{run.examined} lease(s) examined</b>
            <span>
              {run.usable_scenes} usable new scene(s) · {run.skipped} skipped
            </span>
          </div>
        )}
      </header>

      {run && run.skipped_reasons && Object.keys(run.skipped_reasons).length > 0 && (
        <p className="hint">
          Not examined this run:{' '}
          {Object.entries(run.skipped_reasons)
            .map(([why, n]) => `${n} ${why}`)
            .join(' · ')}
          . A lease that was skipped has not been cleared — it has not been
          looked at.
        </p>
      )}

      {data.entries.length === 0 && (
        <p className="hint">
          The monitor ran and nothing crossed the{' '}
          {run ? `${run.alert_threshold_ha} ha` : 'alert'} threshold. That is a
          result, not an absence of one.
        </p>
      )}

      <ol className="worklist">
        {data.entries.map((e, i) => (
          <QueueRow key={`${e.lease_id}:${e.to_date}:${i}`} e={e}
                    onOpened={() => { setReload((n) => n + 1); onOpenedCase?.() }} />
        ))}
      </ol>

      {data.entries.length > 0 && (
        <p className="hint workfoot">
          Queued by <code>data/monitor.py</code>, which re-examines a lease
          only when a scene newer than its last look covers it. Opening a case
          freezes the evidence shown here; it is never recomputed afterwards.
        </p>
      )}
    </div>
  )
}

function QueueRow({ e, onOpened }) {
  const [state, setState] = useState('idle')
  const [msg, setMsg] = useState(null)

  const beyond = e.beyond_boundary_ha
  const authoritative = e.authoritative_boundary

  async function raise() {
    setState('busy'); setMsg(null)
    try {
      const c = await api.openCase({
        actor: 'field.officer',
        subject_type: 'lease',
        subject_id: e.lease_id,
        finding_kind: authoritative
          ? 'change_outside_sanctioned_boundary'
          : 'change_beyond_mapped_outline',
        note: `Queued by the archive watch on ${e.queued_at}`,
        // The evidence the monitor already froze. Sending it verbatim is the
        // point: the case must carry the figures the officer was shown, not
        // a fresh run that may disagree.
        evidence: { ...e.evidence, lessee: e.lessee, district: e.district },
      })
      setState('done'); setMsg(c.case_id)
      onOpened()
    } catch (err) {
      setState('idle'); setMsg(err.message)
    }
  }

  return (
    <li className="workrow">
      <div className="wr-band">
        <span className={`statetag ${authoritative ? 's-open' : 's-dismissed'}`}>
          {authoritative ? 'Beyond lease' : 'Beyond outline'}
        </span>
      </div>
      <div className="wr-body">
        <div className="wr-title">
          <span className="linkish">{e.lease_id}</span>
          <span className="wr-label">
            {fmtNum(beyond, 2)} ha beyond the{' '}
            {authoritative ? 'sanctioned boundary' : 'mapped outline'}
          </span>
        </div>
        <div className="wr-reason">
          {fmtNum(e.inside_ha, 2)} ha of change inside it as well ·{' '}
          {e.from_date} → {e.to_date}
        </div>
        <div className="wr-detail">
          {e.early_scene} → {e.late_scene}
        </div>
        <div className="wr-meta">
          {e.lessee || 'lessee not recorded'}
          {e.district ? ` · ${e.district}` : ''} · threshold {e.threshold}
        </div>
        {!authoritative && (
          <div className="wr-warn">
            The boundary behind this is not a sanctioned extent. It says what
            changed, not that a lease was breached.
          </div>
        )}
      </div>
      <div className="wr-act">
        {state === 'done'
          ? <span className="wr-raised">Case {msg}</span>
          : (
            <>
              <button className="wr-case" disabled={state === 'busy'}
                      onClick={raise}>
                {state === 'busy' ? 'Opening…' : 'Open case'}
              </button>
              {msg && <span className="wr-raiseerr">{msg}</span>}
            </>
          )}
      </div>
    </li>
  )
}
