import { fmtNum } from './api'
import { prospectivityReport } from './reports'

/**
 * Prospectivity assessment — the answer to "can we mine here, and how much?"
 *
 * The verdict is deliberately the smallest thing on this panel. What matters
 * is the row of numbers underneath it and the reasons below that: a verdict
 * nobody can argue with is a verdict nobody can check. Every figure shown here
 * is arithmetic on borehole measurements and polygon areas, and the panel says
 * which assumptions it used rather than hiding them in a config file.
 */
export default function ProspectPanel({ assessment, onClose, onOpenBlock }) {
  const a = assessment
  if (!a) return null
  const { resource: r, method: m, land: l, value: v } = a

  const cls = {
    'Prime': 'v-prime', 'Viable': 'v-viable', 'Marginal': 'v-marginal',
    'Constrained': 'v-constrained', 'Unprospective': 'v-unprospective',
    'Insufficient data': 'v-nodata',
  }[a.verdict] || ''

  return (
    <aside className="panel">
      <div className="panel-head">
        <div>
          <h2>{a.name || a.block_code || 'Assessment'}</h2>
          <p>
            {a.block_code ? `${a.block_code} · ` : ''}
            {a.area || ''}{a.district ? ` · ${a.district}` : ''}
            {a.scan ? `scan radius ${fmtNum(a.scan.radius_m)} m` : ''}
          </p>
        </div>
        <button onClick={onClose}>×</button>
      </div>

      <button className="reportbtn" onClick={() => prospectivityReport(a)}>
        Generate assessment report
      </button>

      <div className={`verdict ${cls}`}>
        <span className="vlabel">Verdict</span>
        <span className="vvalue">{a.verdict}</span>
        <span className="vsub">
          {m.method}
          {r.confidence ? ` · ${r.confidence} confidence` : ''}
        </span>
      </div>

      <section>
        <h4>Resource</h4>
        <dl>
          <div>
            <dt>Recoverable</dt>
            <dd>{r.recoverable_mt === null ? 'not estimated' : `${fmtNum(r.recoverable_mt, 2)} Mt`}</dd>
          </div>
          <div>
            <dt>In situ</dt>
            <dd>{r.insitu_mt === null ? 'not estimated' : `${fmtNum(r.insitu_mt, 2)} Mt`}</dd>
          </div>
          <div><dt>Drilled area used</dt><dd>{fmtNum(r.resource_area_ha, 1)} ha</dd></div>
          <div><dt>Net workable seam</dt><dd>{fmtNum(r.net_thickness_m, 2)} m</dd></div>
          <div><dt>Depth to first seam</dt><dd>{r.mean_depth_m ? `${fmtNum(r.mean_depth_m, 1)} m` : '—'}</dd></div>
          <div><dt>Weighted GCV</dt><dd>{r.weighted_quality ? `${fmtNum(r.weighted_quality)} kcal/kg` : '—'}</dd></div>
          <div><dt>Grade</dt><dd>{r.grade || '—'}</dd></div>
          {m.stripping_ratio !== null && m.stripping_ratio !== undefined && (
            <div className={m.stripping_ratio > m.sr_threshold_viable ? 'due' : ''}>
              <dt>Stripping ratio</dt>
              <dd>{fmtNum(m.stripping_ratio, 2)} cum/t</dd>
            </div>
          )}
          {v.indicative_gross_value_cr && (
            <div>
              <dt>Gross in-situ value</dt>
              <dd>₹{fmtNum(v.indicative_gross_value_cr, 0)} Cr</dd>
            </div>
          )}
        </dl>
        <p className="hint">
          Recoverable = <b>drilled area</b> ({fmtNum(r.resource_area_ha, 1)} ha) ×
          net seam × {r.density_assumed} t/m³ × {r.recovery_factor} recovery.
          The drilled area is each borehole's {fmtNum(r.influence_radius_m)} m
          radius of influence, clipped to what is legally available — not the
          whole outline. Density is assumed, not measured on core.
        </p>
        {v.indicative_gross_value_cr && (
          <p className="hint warnhint">
            Gross value is recoverable tonnes × the notified price of the grade.
            <strong> No cost is deducted</strong> — not stripping, not capital,
            not land, not closure. It ranks blocks against each other; it is not
            a margin and must never be read as one.
          </p>
        )}
        {l.forest_conditional_ha > 0.01 && (
          <p className="hint warnhint">
            This tonnage counts {fmtNum(l.forest_conditional_ha, 1)} ha of forest
            land as available. It only is if a Stage-II diversion is granted.
          </p>
        )}
      </section>

      <section>
        <h4>Evidence</h4>
        <dl>
          <div><dt>Boreholes in ground</dt><dd>{fmtNum(r.boreholes)}</dd></div>
          <div><dt>Coal-bearing</dt><dd>{fmtNum(r.mineralised_boreholes)}</dd></div>
          <div><dt>Mean spacing</dt><dd>{r.mean_spacing_m ? `${fmtNum(r.mean_spacing_m)} m` : '—'}</dd></div>
          <div><dt>Confidence</dt><dd>{r.confidence}</dd></div>
        </dl>
        <p className="hint">
          Spacing is the mean nearest-neighbour distance between the boreholes
          actually drilled here — it is what caps the confidence category, not
          the quality of the intercepts.
        </p>
      </section>

      <section>
        <h4>Land availability</h4>
        <dl>
          <div><dt>Gross area</dt><dd>{fmtNum(l.gross_ha, 1)} ha</dd></div>
          <div className={l.available_pct < 50 ? 'due' : ''}>
            <dt>Legally available</dt>
            <dd>{fmtNum(l.available_ha, 1)} ha ({l.available_pct}%)</dd>
          </div>
          <div><dt>Excluded outright</dt><dd>{fmtNum(l.hard_excluded_ha, 1)} ha</dd></div>
          <div><dt>Forest (conditional)</dt><dd>{fmtNum(l.forest_conditional_ha, 1)} ha</dd></div>
        </dl>
        {Object.keys(l.constraints || {}).length > 0 && (
          <ul className="mini">
            {Object.entries(l.constraints).map(([k, val]) => (
              <li key={k} className={k === 'forest' ? '' : 'danger'}>
                <span>{LABELS[k] || k}</span>
                <b>{fmtNum(val, 1)} ha</b>
              </li>
            ))}
          </ul>
        )}
        <p className="hint">
          Forest is listed separately because it is conditional, not excluded —
          a Stage-II diversion can be obtained. Everything else here cannot.
        </p>
      </section>

      <section>
        <h4>Why this verdict</h4>
        <ul className="reasons">
          {a.reasons.map((x, i) => <li key={i}>{x}</li>)}
        </ul>
      </section>

      {a.blocks_touched && a.blocks_touched.length > 0 && (
        <section>
          <h4>Delineated blocks in this scan</h4>
          <ul className="mini">
            {a.blocks_touched.map((b) => (
              <li key={b.block_id} className="linkrow"
                  onClick={() => onOpenBlock && onOpenBlock(b.block_id)}>
                <span>{b.name}</span><b>{b.block_code}</b>
              </li>
            ))}
          </ul>
        </section>
      )}

      {a.boreholes && a.boreholes.length > 0 && (
        <section>
          <h4>Boreholes ({a.boreholes.length})</h4>
          <ul className="mini">
            {a.boreholes.slice(0, 14).map((b) => (
              <li key={b.bh_code} className={b.mineralised ? '' : 'muted'}>
                <span>
                  {b.bh_code} · {fmtNum(b.total_depth_m, 0)} m
                  {b.mineralised ? ` · ${b.seams} seam(s)` : ' · barren'}
                </span>
                <b>{b.mineralised ? `${fmtNum(b.net_thickness_m, 2)} m coal` : '—'}</b>
              </li>
            ))}
          </ul>
          {a.boreholes.length > 14 && (
            <p className="hint">{a.boreholes.length - 14} more not shown.</p>
          )}
        </section>
      )}

      <p className="hint disclaimer">
        Screening estimate for deciding where to drill next. Not a resource
        statement: that needs a competent person, QA/QC on the assays, and
        density measured on core.
      </p>
    </aside>
  )
}

const LABELS = {
  lease: 'Inside a granted mining lease',
  forest: 'Forest land',
  eco_sensitive: 'Eco-sensitive zone',
  water_body: 'Water body / stream reserve',
  habitation: 'Habitation (+200 m standoff)',
}
