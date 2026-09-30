import { useEffect, useState } from 'react'
import { api, fmtDate, fmtNum } from './api'

/**
 * What was done about it.
 *
 * The Worklist answers "what needs attention". Until now nothing answered the
 * question after it -- whether anybody acted, and what they did. That is the
 * gap this platform was written against: India's Mining Surveillance System
 * raises hundreds of triggers and roughly half sit unactioned, and nobody can
 * say which half because nothing recorded the acting.
 *
 * THREE THINGS THIS VIEW REFUSES TO DO, each deliberate:
 *
 * 1. It never offers a button for a transition the rules forbid. The allowed
 *    next states come from GET /enforcement/transitions rather than a list
 *    copied into this file, so a rule changed in api/cases.py and
 *    db/05_enforcement.sql cannot leave a stale button here that produces a
 *    400 the officer has to interpret.
 *
 * 2. It never re-derives the evidence. What is shown is what was frozen when
 *    the case was opened, scene identifiers included, because that is what
 *    the officer will be asked to defend. A figure that quietly changed
 *    between the notice and the hearing is the one thing the operator's
 *    counsel needs.
 *
 * 3. It never presents an unverified actor as an identity. When the backend
 *    reports actor_is_unverified -- the preview server has no Keycloak and
 *    believes whatever the request claims -- every name on screen is marked
 *    as a claim.
 */

const TERMINAL = ['closed', 'dismissed']

const LABEL = {
  open: 'Open',
  assigned: 'Assigned',
  field_verification: 'Field verification',
  notice_served: 'Notice served',
  response_received: 'Response received',
  closed: 'Closed',
  dismissed: 'Dismissed',
}

// Which evidence keys are worth showing first, and how to read them. Anything
// not listed is still shown, below, as it was stored.
const EVIDENCE_ORDER = [
  ['change_outside_sanctioned_boundary_ha', 'Beyond the sanctioned boundary', 'ha'],
  ['change_beyond_mapped_outline_ha', 'Beyond the mapped outline', 'ha'],
  ['change_inside_ha', 'Inside the boundary', 'ha'],
  ['from_date', 'Earlier scene', ''],
  ['to_date', 'Later scene', ''],
  ['early_scene', 'Earlier scene id', ''],
  ['late_scene', 'Later scene id', ''],
  ['sensor', 'Sensor', ''],
  ['index_used', 'Index', ''],
  ['threshold', 'Threshold', ''],
  ['scene_shift', 'Scene-wide shift removed', ''],
  ['pixel_m', 'Pixel', 'm'],
  ['valid_coverage_pct', 'Valid coverage', '%'],
]

export default function Cases() {
  const [data, setData] = useState(null)
  const [transitions, setTransitions] = useState(null)
  const [chain, setChain] = useState(null)
  const [err, setErr] = useState(null)
  const [state, setState] = useState('')
  const [selected, setSelected] = useState(null)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let live = true
    Promise.all([
      api.cases({ state: state || undefined }),
      api.caseTransitions(),
      api.auditVerify(),
    ])
      .then(([d, t, v]) => {
        if (!live) return
        setData(d); setTransitions(t); setChain(v); setErr(null)
      })
      .catch((e) => { if (live) setErr(e.message) })
    return () => { live = false }
  }, [state, reload])

  if (err) return <div className="work"><p className="hint">Cases failed: {err}</p></div>
  if (!data) return <div className="work"><p className="hint">Loading…</p></div>

  const s = data.summary
  const unverified = data.actor_is_unverified

  return (
    <div className="work">
      <header className="workhead">
        <div>
          <h2>Cases</h2>
          <p>
            {s.total === 0
              ? 'No case has been opened yet.'
              : <>{s.open_total} open of {s.total} · every change is recorded</>}
          </p>
        </div>
        {chain && (
          <div className={`chainchip ${chain.intact ? 'ok' : 'broken'}`}>
            <b>{chain.intact ? 'Audit chain intact' : 'Audit chain BROKEN'}</b>
            <span>
              {chain.entries} {chain.entries === 1 ? 'entry' : 'entries'}
              {!chain.intact && chain.problems?.[0] &&
                ` · ${chain.problems[0].problem}`}
            </span>
          </div>
        )}
      </header>

      {unverified && (
        <p className="hint warnhint">
          This backend has no sign-in, so the name recorded against each action
          is whatever the request claimed — a claim, not an identity. The audit
          chain still proves the record was not edited afterwards, which is a
          different question. On the PostGIS backend the actor comes from the
          validated token instead.
        </p>
      )}

      <div className="workfilters">
        <button className={`kindchip ${state === '' ? 'on' : ''}`}
                onClick={() => setState('')}>
          All states
        </button>
        {Object.entries(s.by_state)
          .filter(([, n]) => n > 0)
          .map(([k, n]) => (
            <button key={k} className={`kindchip ${state === k ? 'on' : ''}`}
                    onClick={() => setState(state === k ? '' : k)}>
              {LABEL[k] || k} <b>{n}</b>
            </button>
          ))}
      </div>

      {data.cases.length === 0 && (
        <p className="hint">
          {s.total === 0
            ? 'Cases are opened from a finding. Nothing has been raised yet.'
            : 'No case is in that state.'}
        </p>
      )}

      <ol className="worklist">
        {data.cases.map((c) => (
          <CaseRow
            key={c.case_id}
            c={c}
            open={selected === c.case_id}
            unverified={unverified}
            transitions={transitions}
            onToggle={() => setSelected(selected === c.case_id ? null : c.case_id)}
            onChanged={() => setReload((n) => n + 1)}
          />
        ))}
      </ol>

      <p className="hint workfoot">
        Evidence is frozen when a case is opened and is never recomputed. A
        re-run of the detector that disagrees opens a new case against the same
        finding; both stay visible. A closed case cannot be reopened, because
        the record of it having been closed is itself evidence.
      </p>
    </div>
  )
}

function CaseRow({ c, open, unverified, transitions, onToggle, onChanged }) {
  const [detail, setDetail] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [note, setNote] = useState('')
  const [assignee, setAssignee] = useState('')
  const [pending, setPending] = useState(null)

  // `c.state` is in the dependencies on purpose. Recording a step refreshes the
  // list, which changes the state on this row while the panel is still open --
  // and without it the history below kept showing the steps as they stood
  // before the one just taken, which is the one thing this panel exists to get
  // right.
  useEffect(() => {
    if (!open) return
    let live = true
    api.caseDetail(c.case_id)
      .then((d) => { if (live) { setDetail(d); setErr(null) } })
      .catch((e) => { if (live) setErr(e.message) })
    return () => { live = false }
  }, [open, c.case_id, c.state])

  const terminal = TERMINAL.includes(c.state)
  const next = (transitions?.transitions?.[c.state]) || []
  const needsReason = transitions?.reason_required || []

  async function advance(to) {
    setBusy(true); setErr(null)
    try {
      await api.advanceCase(c.case_id, {
        // The preview server reads this; the PostGIS backend ignores it and
        // uses the token's subject. Sending it either way keeps one client.
        actor: 'field.officer',
        to_state: to,
        note: note.trim() || undefined,
        assigned_to: assignee.trim() || undefined,
      })
      setNote(''); setAssignee(''); setPending(null)
      onChanged()
    } catch (e) {
      setErr(e.message)
    } finally {
      setBusy(false)
    }
  }

  const evidence = detail?.evidence || {}
  const listed = EVIDENCE_ORDER.filter(([k]) => evidence[k] !== undefined)
  const extra = Object.keys(evidence)
    .filter((k) => !EVIDENCE_ORDER.some(([e]) => e === k))

  return (
    <li className={`workrow caserow s-${c.state}`}>
      <div className="wr-band">
        <span className={`statetag s-${c.state}`}>{LABEL[c.state] || c.state}</span>
      </div>
      <div className="wr-body">
        <div className="wr-title">
          <button className="linkish" onClick={onToggle}>{c.case_id}</button>
          <span className="wr-label">
            {(c.finding_kind || '').replace(/_/g, ' ')}
          </span>
        </div>
        <div className="wr-detail">
          {c.subject_type} {c.subject_id}
          {c.assigned_to && <> · assigned to {c.assigned_to}</>}
        </div>
        <div className="wr-meta">
          opened {fmtDate(c.opened_at)} by {c.opened_by}
          {unverified && <span className="claimed"> (claimed)</span>}
          {c.closed_at && <> · closed {fmtDate(c.closed_at)}</>}
        </div>

        {open && (
          <div className="casedetail">
            {!detail && !err && <p className="hint">Loading…</p>}

            {detail && (
              <>
                <h4>Evidence, as frozen when the case was opened</h4>
                <dl className="caseev">
                  {listed.map(([k, label, unit]) => (
                    <div key={k}>
                      <dt>{label}</dt>
                      <dd>
                        {typeof evidence[k] === 'number'
                          ? `${fmtNum(evidence[k], unit === 'ha' ? 2 : 2)}${unit ? ` ${unit}` : ''}`
                          : String(evidence[k])}
                      </dd>
                    </div>
                  ))}
                  {extra.map((k) => (
                    <div key={k}>
                      <dt>{k.replace(/_/g, ' ')}</dt>
                      <dd>{String(evidence[k])}</dd>
                    </div>
                  ))}
                </dl>
                {evidence.authoritative_boundary === false && (
                  <p className="hint warnhint">
                    The boundary behind this case is not a sanctioned extent.
                    It states what changed, not that a lease was breached.
                  </p>
                )}

                <h4>What happened, in order</h4>
                <ol className="casehistory">
                  {(detail.history || []).map((h, i) => (
                    <li key={i}>
                      <b>{LABEL[h.state] || h.state}</b>
                      <span> — {h.actor}
                        {unverified && <span className="claimed"> (claimed)</span>}
                        , {fmtDate(h.at)}</span>
                      {h.note && <div className="casenote">{h.note}</div>}
                    </li>
                  ))}
                </ol>
              </>
            )}

            {terminal ? (
              <p className="hint">
                This case is {LABEL[c.state].toLowerCase()} and cannot be
                changed. Open a new case against the same finding instead.
              </p>
            ) : (
              <div className="caseact">
                <h4>Next step</h4>
                <div className="casebtns">
                  {next.map((to) => (
                    <button
                      key={to}
                      className={`kindchip ${pending === to ? 'on' : ''}`}
                      disabled={busy}
                      onClick={() => setPending(pending === to ? null : to)}
                    >
                      {LABEL[to] || to}
                    </button>
                  ))}
                </div>

                {pending && (
                  <div className="caseform">
                    {pending === 'assigned' && (
                      <label>
                        Assign to
                        <input value={assignee}
                               placeholder="username"
                               onChange={(e) => setAssignee(e.target.value)} />
                      </label>
                    )}
                    <label>
                      Note{needsReason.includes(pending) ? ' (required)' : ''}
                      <input value={note}
                             placeholder={needsReason.includes(pending)
                               ? 'why this case is being closed without a finding'
                               : 'optional'}
                             onChange={(e) => setNote(e.target.value)} />
                    </label>
                    <button className="wr-draft" disabled={busy}
                            onClick={() => advance(pending)}>
                      {busy ? 'Recording…' : `Record ${LABEL[pending] || pending}`}
                    </button>
                  </div>
                )}
              </div>
            )}

            {err && <p className="hint warnhint">{err}</p>}
          </div>
        )}
      </div>
      <div className="wr-act">
        <button className="wr-open" onClick={onToggle}>
          {open ? 'Close' : 'Open'}
        </button>
      </div>
    </li>
  )
}
