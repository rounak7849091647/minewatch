import { fmtNum, fmtCurrency, fmtDate } from './api'

/**
 * The consolidated lease view (Module 1): click any lease on the map and get
 * spatial attributes, operational status, financial summary, compliance
 * indicators, survey data and documents in one panel — without leaving the map.
 *
 * This single screen is what the bid means by "lease-centric single source of
 * truth", and it is the most persuasive thing in the demonstration.
 */
export default function LeasePanel({ detail, onClose }) {
  const { lease, production, revenue, boundaries, conflicts, protected_proximity, documents, penalties } = detail

  const recent = production.slice(-12)
  const peak = Math.max(...recent.map((p) => Number(p.quantity)), 1)
  const expirySoon = lease.days_to_expiry !== null && lease.days_to_expiry < 365
  const encroaching = protected_proximity.filter((p) => p.intersects)

  return (
    <aside className="panel">
      <div className="panel-head">
        <div>
          <h2>{lease.mine_name}</h2>
          <p>{lease.lease_no} · {lease.system_id}</p>
        </div>
        <button onClick={onClose}>×</button>
      </div>

      <div className="chips">
        <span className={`chip s-${lease.status.toLowerCase()}`}>{lease.status}</span>
        <span className="chip">{lease.mineral}</span>
        <span className="chip">{lease.mine_type}</span>
        {expirySoon && <span className="chip warn">Expires in {lease.days_to_expiry} d</span>}
        {conflicts.length > 0 && <span className="chip danger">{conflicts.length} boundary conflict</span>}
        {encroaching.length > 0 && <span className="chip danger">Protected-area encroachment</span>}
      </div>

      <section>
        <h4>Master data</h4>
        <dl>
          <div><dt>Leaseholder</dt><dd>{lease.leaseholder}</dd></div>
          <div><dt>Location</dt><dd>{lease.village || '—'}, {lease.mandal || '—'}, {lease.district}</dd></div>
          <div><dt>Area</dt><dd>{fmtNum(lease.area_ha, 2)} ha</dd></div>
          <div><dt>Approved capacity</dt><dd>{fmtNum(lease.approved_capacity)} {lease.unit}/yr</dd></div>
          <div><dt>Granted</dt><dd>{fmtDate(lease.grant_date)}</dd></div>
          <div><dt>Valid until</dt><dd>{fmtDate(lease.expiry_date)}</dd></div>
        </dl>
      </section>

      <section>
        <h4>Production — last 12 months</h4>
        <div className="spark">
          {recent.map((p, i) => (
            <div
              key={i}
              className="bar"
              style={{ height: `${(Number(p.quantity) / peak) * 100}%` }}
              title={`${p.period_start}: ${fmtNum(p.quantity)} ${p.unit}`}
            />
          ))}
        </div>
        <p className="hint">
          Peak {fmtNum(peak)} {lease.unit} · monthly approved capacity{' '}
          {fmtNum(lease.approved_capacity / 12)} {lease.unit}
        </p>
      </section>

      <section>
        <h4>Revenue</h4>
        <dl>
          <div><dt>Demanded</dt><dd>{fmtCurrency(revenue.total_demanded)}</dd></div>
          <div><dt>Collected</dt><dd>{fmtCurrency(revenue.total_paid)}</dd></div>
          <div className={Number(revenue.outstanding) > 0 ? 'due' : ''}>
            <dt>Outstanding</dt><dd>{fmtCurrency(revenue.outstanding)}</dd>
          </div>
          {revenue.oldest_unpaid_due && (
            <div><dt>Oldest unpaid</dt><dd>{fmtDate(revenue.oldest_unpaid_due)}</dd></div>
          )}
        </dl>
        {penalties.length > 0 && (
          <ul className="mini">
            {penalties.map((p, i) => (
              <li key={i}>
                <span>{p.reason}</span>
                <b>{fmtCurrency(p.amount)} {p.paid ? '· paid' : '· unpaid'}</b>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h4>Spatial record</h4>
        <ul className="mini">
          {boundaries.map((b) => (
            <li key={b.id}>
              <span>v{b.version} · {b.source} · ±{b.accuracy_m} m · {b.quality}</span>
              <b>{b.is_current ? 'current' : 'superseded'}</b>
            </li>
          ))}
        </ul>
        <p className="hint">
          Computed area {fmtNum(boundaries.find((b) => b.is_current)?.computed_ha, 2)} ha vs
          recorded {fmtNum(lease.area_ha, 2)} ha. Superseded versions are retained permanently.
        </p>
      </section>

      {(conflicts.length > 0 || protected_proximity.length > 0) && (
        <section>
          <h4>Compliance</h4>
          <ul className="mini">
            {conflicts.map((c, i) => (
              <li key={`c${i}`} className="danger">
                <span>Overlaps {c.other_lease_no}</span><b>{c.overlap_ha} ha</b>
              </li>
            ))}
            {protected_proximity.slice(0, 5).map((p, i) => (
              <li key={`p${i}`} className={p.intersects ? 'danger' : ''}>
                <span>{p.reference_name} ({p.layer_type})</span>
                <b>{p.intersects ? `${p.encroach_ha} ha inside` : `${p.distance_m} m away`}</b>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section>
        <h4>Documents ({documents.length})</h4>
        {documents.length === 0
          ? <p className="hint">No documents on record.</p>
          : (
            <ul className="mini">
              {documents.map((d) => (
                <li key={d.id}>
                  <span>{d.category}</span><b>v{d.version} · {d.status}</b>
                </li>
              ))}
            </ul>
          )}
      </section>
    </aside>
  )
}
