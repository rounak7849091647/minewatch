import { useEffect, useState } from 'react'
import { api, fmtNum, fmtCurrency, fmtTonnes, fmtDate } from './api'
import { mineComplianceReport } from './reports'

/**
 * The consolidated mine view: click any mine on the map and get master data,
 * grades worked, production against overburden, revenue, spatial record,
 * compliance and documents in one panel — without leaving the map.
 *
 * This single screen is what "single source of truth" means in practice, and
 * it is the most persuasive thing in the demonstration. Everything shown here
 * is one API call.
 */
export default function MinePanel({ detail, onClose }) {
  const {
    mine, grades, production, revenue, boundaries, seams, dumps, conflicts,
    protected_proximity, forest, diversions, subsidence, pit, grade_slippage,
    incidents, documents, penalties, volumetrics, change_detection,
    document_discrepancies,
  } = detail

  const recent = production.slice(-12)
  const peakCoal = Math.max(...recent.map((p) => Number(p.rom_tonne)), 1)
  const peakOb = Math.max(...recent.map((p) => Number(p.ob_removed_cum)), 1)
  const expirySoon = mine.days_to_expiry !== null && mine.days_to_expiry < 730
  const encroaching = protected_proximity.filter((p) => p.intersects)
  const dumpsOutside = dumps.filter((d) => Number(d.outside_ha) > 0)
  const primary = grades.find((g) => g.is_primary)

  // Median stripping ratio from the mine's own history — the reference every
  // stripping-ratio judgement is made against.
  const ratios = production.map((p) => Number(p.stripping_ratio)).filter((r) => r > 0)
  const medianSr = ratios.length
    ? [...ratios].sort((a, b) => a - b)[Math.floor(ratios.length / 2)]
    : null

  return (
    <aside className="panel">
      <div className="panel-head">
        <div>
          <h2>{mine.mine_name}</h2>
          <p>{mine.mine_code} · {mine.block_name}</p>
        </div>
        <button onClick={onClose}>×</button>
      </div>

      <button className="reportbtn" onClick={() => mineComplianceReport(detail)}>
        Generate compliance report
      </button>

      <div className="chips">
        <span className={`chip s-${mine.status.toLowerCase()}`}>{mine.status}</span>
        <span className="chip">{mine.mine_type}</span>
        {primary && <span className="chip">{primary.code}</span>}
        {expirySoon && <span className="chip warn">Lease {mine.days_to_expiry} d</span>}
        {conflicts.length > 0 && <span className="chip danger">{conflicts.length} boundary conflict</span>}
        {pit && Number(pit.beyond_ha) > 0 && <span className="chip danger">Pit beyond boundary</span>}
        {forest && Number(forest.undiverted_ha) > 0 && <span className="chip danger">Undiverted forest</span>}
        {dumpsOutside.length > 0 && <span className="chip danger">Dump outside lease</span>}
        {subsidence.length > 0 && <span className="chip danger">Subsidence over habitation</span>}
        {grade_slippage.length > 0 && <span className="chip warn">Grade slippage</span>}
        {volumetrics && Number(volumetrics.ratio_surveyed_to_accounted) > 1.35 && (
          <span className="chip danger">Void exceeds returns</span>
        )}
        {change_detection && <span className="chip danger">New ground from imagery</span>}
        {document_discrepancies && document_discrepancies.length > 0 && (
          <span className="chip danger">Document contradicts record</span>
        )}
      </div>

      <section>
        <h4>Master data</h4>
        <dl>
          <div><dt>Operator</dt><dd>{mine.company}</dd></div>
          <div><dt>Type</dt><dd>{mine.company_type}</dd></div>
          <div><dt>Area / coalfield</dt><dd>{mine.area} · {mine.coalfield}</dd></div>
          <div><dt>Location</dt><dd>{mine.village || '—'}, {mine.mandal || '—'}, {mine.district}</dd></div>
          <div><dt>Method</dt><dd>{mine.mining_method}</dd></div>
          <div><dt>Lease area</dt><dd>{fmtNum(mine.lease_area_ha, 2)} ha</dd></div>
          <div><dt>Rated capacity</dt><dd>{fmtNum(mine.rated_capacity_mtpa, 3)} MTPA</dd></div>
          {mine.peak_ob_capacity_mcum && (
            <div><dt>Peak OB capacity</dt><dd>{fmtNum(mine.peak_ob_capacity_mcum, 3)} Mcum</dd></div>
          )}
          <div><dt>Granted</dt><dd>{fmtDate(mine.grant_date)}</dd></div>
          <div><dt>Valid until</dt><dd>{fmtDate(mine.expiry_date)}</dd></div>
        </dl>
      </section>

      <PitHistory mineId={mine.id} />

      <section>
        <h4>Grades worked</h4>
        <ul className="mini">
          {grades.map((g) => (
            <li key={g.id}>
              <span>
                {g.code} · {g.quality_min}–{g.quality_max} {g.quality_unit}
                {g.is_primary ? ' · declared' : ''}
              </span>
              <b>{g.share_pct}% · ₹{fmtNum(g.basic_price)}/t</b>
            </li>
          ))}
        </ul>
        <p className="hint">
          A mine works several seams of differing grade. Royalty is charged ad
          valorem on the notified price of the declared band, which is what makes
          the declared grade a revenue field rather than a label.
        </p>
      </section>

      <section>
        <h4>Production — last 12 months</h4>
        <div className="dualspark">
          {recent.map((p, i) => (
            <div key={i} className="dbar" title={`${p.period_start}: ${fmtNum(p.rom_tonne)} t coal, ${fmtNum(p.ob_removed_cum)} cum OB`}>
              <div className="dcoal" style={{ height: `${(Number(p.rom_tonne) / peakCoal) * 100}%` }} />
              <div className="dob" style={{ height: `${(Number(p.ob_removed_cum) / peakOb) * 100}%` }} />
            </div>
          ))}
        </div>
        <div className="legend2">
          <span><i className="sw coal" /> ROM output</span>
          <span><i className="sw ob" /> Overburden</span>
        </div>
        <p className="hint">
          Peak {fmtTonnes(peakCoal)} · monthly rated capacity{' '}
          {fmtTonnes(mine.rated_capacity_mtpa * 1e6 / 12)}
          {medianSr ? ` · median stripping ratio ${medianSr.toFixed(2)} cum/t` : ''}
        </p>
        {medianSr && (
          <ul className="mini">
            {recent.filter((p) => p.stripping_ratio && Number(p.stripping_ratio) < medianSr * 0.55)
              .map((p, i) => (
                <li key={i} className="danger">
                  <span>{fmtDate(p.period_start)} · ratio {p.stripping_ratio}</span>
                  <b>vs median {medianSr.toFixed(2)}</b>
                </li>
              ))}
          </ul>
        )}
      </section>

      {change_detection && (
        <section>
          <h4>Detected change — imagery</h4>
          <dl>
            <div><dt>Compared</dt>
              <dd>{fmtDate(change_detection.from_date)} → {fmtDate(change_detection.to_date)}</dd></div>
            <div><dt>Interval</dt><dd>{fmtNum(change_detection.interval_days)} days</dd></div>
            <div><dt>Sensor / index</dt>
              <dd>{change_detection.sensor} · {change_detection.index_used}</dd></div>
            <div><dt>Threshold</dt><dd>{change_detection.threshold} index fall</dd></div>
            <div><dt>Scene shift removed</dt><dd>{change_detection.scene_shift}</dd></div>
            <div><dt>New bare ground</dt><dd>{fmtNum(change_detection.change_ha, 2)} ha</dd></div>
            <div className="due">
              <dt>Outside boundary</dt>
              <dd>{fmtNum(change_detection.outside_boundary_ha, 2)} ha
                {' '}({change_detection.pct_outside}%)</dd>
            </div>
          </dl>
          <p className="hint">
            Two dates of a vegetation index, differenced. The scene-wide
            seasonal offset is removed first — scenes months apart differ
            everywhere, and that shift is usually larger than the change being
            looked for, so a raw difference flags the whole scene. What remains
            below the threshold is new bare ground.
          </p>
        </section>
      )}

      {volumetrics && (
        <section>
          <h4>Volumetric reconciliation</h4>
          <dl>
            <div><dt>Surveyed pit</dt>
              <dd>{fmtNum(volumetrics.pit_ha, 1)} ha · {fmtNum(volumetrics.mean_depth_m, 1)} m mean depth</dd></div>
            <div><dt>Surveyed void</dt><dd>{fmtNum(volumetrics.surveyed_mcum, 2)} Mcum</dd></div>
            <div><dt>Overburden reported</dt><dd>{fmtNum(volumetrics.reported_ob_mcum, 2)} Mcum</dd></div>
            <div><dt>Coal void</dt><dd>{fmtNum(volumetrics.material_void_mcum, 2)} Mcum</dd></div>
            <div><dt>Accounted for</dt><dd>{fmtNum(volumetrics.accounted_mcum, 2)} Mcum</dd></div>
            <div className={Number(volumetrics.ratio_surveyed_to_accounted) > 1.35 ? 'due' : ''}>
              <dt>Unaccounted</dt>
              <dd>{fmtNum(volumetrics.unaccounted_mcum, 2)} Mcum
                {' '}({volumetrics.ratio_surveyed_to_accounted}×)</dd>
            </div>
          </dl>
          <p className="hint">
            Everything taken out of the pit was either coal or overburden, so the
            surveyed void should equal the overburden reported plus the coal
            tonnage divided by its density. This checks the returns against the
            ground rather than against themselves — a return can be written to be
            self-consistent, but it still has to agree with a survey the mine
            office does not produce. Normal range here is 0.9–1.3×.
          </p>
        </section>
      )}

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

      {grade_slippage.length > 0 && (
        <section>
          <h4>Grade slippage ({grade_slippage.length})</h4>
          <ul className="mini">
            {grade_slippage.slice(0, 5).map((s, i) => (
              <li key={i} className="danger">
                <span>
                  {fmtDate(s.sampled_on)} · declared {s.declared_grade}, assayed{' '}
                  {s.assayed_value} = {s.analysed_grade}
                </span>
                <b>₹{fmtNum(s.price_gap_per_t)}/t gap</b>
              </li>
            ))}
          </ul>
          <p className="hint">
            Third-party analysis lands in a higher band than the grade declared
            for royalty. The shortfall is arithmetic, not inference — price gap
            × tonnes × the royalty rate.
          </p>
        </section>
      )}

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
          recorded {fmtNum(mine.lease_area_ha, 2)} ha. Superseded versions are retained permanently.
        </p>
        {pit && (
          <ul className="mini">
            <li className={Number(pit.beyond_ha) > 0 ? 'danger' : ''}>
              <span>Surveyed pit ({pit.source}, {fmtDate(pit.survey_date)})</span>
              <b>{fmtNum(pit.pit_ha, 2)} ha · {fmtNum(pit.beyond_ha, 2)} ha beyond</b>
            </li>
          </ul>
        )}
      </section>

      {seams.length > 0 && (
        <section>
          <h4>Seams ({seams.length})</h4>
          <ul className="mini">
            {seams.map((s) => (
              <li key={s.id} className={s.workable ? '' : 'muted'}>
                <span>{s.seam_name} · {s.grade || '—'} · {fmtNum(s.depth_m, 0)} m deep</span>
                <b>{fmtNum(s.thickness_m, 2)} m{s.workable ? '' : ' · unworkable'}</b>
              </li>
            ))}
          </ul>
        </section>
      )}

      {dumps.length > 0 && (
        <section>
          <h4>Overburden dumps ({dumps.length})</h4>
          <ul className="mini">
            {dumps.map((d) => (
              <li key={d.id} className={Number(d.outside_ha) > 0 ? 'danger' : ''}>
                <span>
                  {d.dump_name} · {d.dump_type} · {d.stability}
                  {d.reclaimed ? ' · reclaimed' : ''}
                </span>
                <b>
                  {fmtNum(d.dump_ha, 2)} ha
                  {Number(d.outside_ha) > 0 ? ` · ${fmtNum(d.outside_ha, 2)} ha outside` : ''}
                </b>
              </li>
            ))}
          </ul>
        </section>
      )}

      {(conflicts.length > 0 || encroaching.length > 0
        || (forest && Number(forest.forest_in_lease_ha) > 0) || subsidence.length > 0) && (
        <section>
          <h4>Compliance</h4>
          <ul className="mini">
            {conflicts.map((c, i) => (
              <li key={`c${i}`} className="danger">
                <span>Overlaps {c.other_mine_code}</span><b>{c.overlap_ha} ha</b>
              </li>
            ))}
            {forest && Number(forest.forest_in_lease_ha) > 0 && (
              <li className={Number(forest.undiverted_ha) > 0.01 ? 'danger' : ''}>
                <span>
                  Forest inside lease {fmtNum(forest.forest_in_lease_ha, 2)} ha ·
                  diverted {fmtNum(forest.diverted_ha, 2)} ha
                </span>
                <b>
                  {Number(forest.undiverted_ha) > 0.01
                    ? `${fmtNum(forest.undiverted_ha, 2)} ha undiverted`
                    : 'covered'}
                </b>
              </li>
            )}
            {subsidence.map((s, i) => (
              <li key={`s${i}`} className="danger">
                <span>Subsidence over {s.habitation} ({s.risk_level})</span>
                <b>{fmtNum(s.population)} people · {fmtNum(s.exposed_ha, 2)} ha</b>
              </li>
            ))}
            {protected_proximity.slice(0, 6).map((p, i) => (
              <li key={`p${i}`} className={p.intersects ? 'danger' : ''}>
                <span>{p.reference_name} ({p.layer_type})</span>
                <b>{p.intersects ? `${p.encroach_ha} ha inside` : `${p.distance_m} m away`}</b>
              </li>
            ))}
          </ul>
          {diversions.length > 0 && (
            <p className="hint">
              Diversion orders on record: {diversions.map((d) =>
                `${d.proposal_no} (${d.stage}, ${fmtNum(d.diverted_ha, 1)} ha)`).join('; ')}
            </p>
          )}
        </section>
      )}

      {incidents.length > 0 && (
        <section>
          <h4>Safety incidents ({incidents.length})</h4>
          <ul className="mini">
            {incidents.slice(0, 5).map((n, i) => (
              <li key={i} className={n.severity === 'Fatal' ? 'danger' : ''}>
                <span>{fmtDate(n.occurred_on)} · {n.category}</span>
                <b>{n.severity}{n.closed ? ' · closed' : ' · open'}</b>
              </li>
            ))}
          </ul>
        </section>
      )}

      {document_discrepancies && document_discrepancies.length > 0 && (
        <section>
          <h4>Document contradicts the record</h4>
          <ul className="mini">
            {document_discrepancies.map((d, i) => (
              <li key={i} className="danger">
                <span>{d.category} · {d.label}</span>
                <b>{fmtNum(d.document_value, 2)} vs {fmtNum(d.master_value, 2)}</b>
              </li>
            ))}
          </ul>
          <p className="hint">
            {document_discrepancies[0].note}. Nothing here decides which side is
            right — that is a question for whoever holds the file.
          </p>
        </section>
      )}

      <section>
        <h4>Documents ({documents.length})</h4>
        {documents.length === 0
          ? <p className="hint">No documents on record.</p>
          : (
            <ul className="mini">
              {documents.map((d) => (
                <li key={d.id} className={d.expired ? 'danger' : (d.ocr_status === 'ocr_required' ? 'muted' : '')}>
                  <span>
                    {d.category}
                    {d.ocr_status === 'ocr_required'
                      ? ' · awaiting OCR'
                      : (d.fields ? ` · ${d.fields} fields read` : '')}
                  </span>
                  <b>
                    v{d.version} · {d.status}
                    {d.valid_until ? (d.expired ? ' · EXPIRED' : ` · to ${fmtDate(d.valid_until)}`) : ''}
                  </b>
                </li>
              ))}
            </ul>
          )}
      </section>
    </aside>
  )
}

/**
 * How this pit got to its present size, and where that is heading.
 *
 * The bars are surveyed volume, not plan area: a pit can stop widening and
 * keep deepening, and an area-only chart would show that as a mine standing
 * still. Volume is computed from the surveyed floor levels of each survey
 * rather than from a stored mean depth.
 */
function PitHistory({ mineId }) {
  const [h, setH] = useState(null)
  const [err, setErr] = useState(null)

  useEffect(() => {
    let live = true
    setH(null); setErr(null)
    api.pitHistory(mineId)
      .then((d) => live && setH(d))
      .catch((e) => live && setErr(e.message))
    return () => { live = false }
  }, [mineId])

  if (err) return null
  if (!h || !h.surveys || h.surveys.length === 0) return null

  const vols = h.surveys.map((s) => s.surveyed_mcum)
  const peak = Math.max(...vols, 0.0001)
  const t = h.trajectory
  const last = h.surveys[h.surveys.length - 1]

  return (
    <section>
      <h4>Pit history &amp; expansion</h4>
      <div className="pithist">
        {h.surveys.map((s, i) => (
          <i key={i} style={{ height: `${Math.max(3, (s.surveyed_mcum / peak) * 100)}%` }}
             title={`${s.survey_date} — ${s.surveyed_mcum} Mm³, ${s.plan_area_ha} ha, ${s.mean_depth_m} m mean depth (${s.source})`} />
        ))}
      </div>
      <p className="hint">
        {h.surveys.length} surveys, {h.surveys[0].survey_date} to {last.survey_date}.
        Bars are surveyed void; the last one is current.
      </p>

      <dl>
        <div><dt>Surveyed void</dt><dd>{last.surveyed_mcum} Mm³</dd></div>
        <div><dt>Flat-floor estimate</dt><dd>{last.flat_floor_mcum} Mm³</dd></div>
        <div><dt>Plan area</dt><dd>{fmtNum(last.plan_area_ha, 2)} ha</dd></div>
        <div><dt>Mean / max depth</dt><dd>{last.mean_depth_m} / {last.max_depth_m} m</dd></div>
        {t && <div><dt>Growing</dt><dd>{t.area_ha_per_year} ha/yr · {t.depth_m_per_year} m/yr</dd></div>}
        {t && <div><dt>Edge advance</dt><dd>{t.edge_advance_m_per_year} m/yr</dd></div>}
        {t && t.boundary_clearance_m !== undefined && (
          <div className={h.urgency === 'Breached' || h.urgency === 'Imminent' ? 'due' : ''}>
            <dt>Boundary clearance</dt><dd>{t.boundary_clearance_m} m</dd>
          </div>
        )}
      </dl>

      {h.urgency && (
        <div className={`verdict v-${h.urgency.toLowerCase()}`}>
          <span className="vlabel">Boundary outlook</span>
          <span className="vvalue">{h.urgency}</span>
          <span className="vsub">{h.reason}</span>
        </div>
      )}
      <p className="hint">
        Void is a TIN prism between the surveyed floor and the recorded
        pre-mining surface RL — not plan area times mean depth, which is exact
        only if the floor is flat. The reference surface is a plane at that RL,
        not a pre-mining DEM.
      </p>
    </section>
  )
}
