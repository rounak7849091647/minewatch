import { useEffect, useState } from 'react'
import { api, fmtNum, fmtCurrency, fmtTonnes, fmtDate } from './api'
import { misReport, downloadCSV } from './reports'

/**
 * Executive dashboard with GIS-linked drill-down. Clicking a district row
 * filters the map; clicking any table row opens that mine.
 *
 * Charts are hand-rolled CSS rather than a charting library, deliberately: it
 * keeps the offline fallback working and the bundle small. A production build
 * would put Apache Superset behind the same aggregates.
 */
export default function Dashboard({ onDrillDown, onSelectMine, onSelectProspect }) {
  const [data, setData] = useState(null)
  const [stripping, setStripping] = useState([])
  const [slippage, setSlippage] = useState([])
  const [watchlist, setWatchlist] = useState([])
  const [anomalies, setAnomalies] = useState([])
  const [expiring, setExpiring] = useState([])
  const [prospects, setProspects] = useState([])
  const [volumetrics, setVolumetrics] = useState([])
  const [changes, setChanges] = useState([])
  const [docIssues, setDocIssues] = useState([])
  const [docCoverage, setDocCoverage] = useState(null)
  const [err, setErr] = useState(null)

  useEffect(() => {
    Promise.all([
      api.summary(), api.strippingAnomalies(), api.gradeSlippage(),
      api.watchlist(), api.prodAnomalies(3.5), api.expiring(730),
      api.prospectivity(), api.volumetrics(), api.changeAlerts(),
      api.docDiscrepancies(), api.docCoverage(),
    ])
      .then(([s, st, sl, w, a, e, pr, vo, ch, di, dc]) => {
        setChanges(ch); setDocIssues(di); setDocCoverage(dc)
        setData(s); setStripping(st); setSlippage(sl)
        setWatchlist(w); setAnomalies(a); setExpiring(e); setProspects(pr)
        setVolumetrics(vo.filter((v) => Number(v.ratio_surveyed_to_accounted) > 1.35))
      })
      .catch((e) => setErr(e.message))
  }, [])

  if (err) return <div className="dash"><p className="hint">Dashboard failed: {err}</p></div>
  if (!data) return <div className="dash"><p className="hint">Loading…</p></div>

  const {
    totals, revenue, by_district, by_area, by_grade, by_type, by_status,
    production_trend, despatch_mix,
  } = data

  const maxCoal = Math.max(...production_trend.map((p) => Number(p.coal_t)), 1)
  const maxOb = Math.max(...production_trend.map((p) => Number(p.ob_cum)), 1)
  const maxDistrict = Math.max(...by_district.map((d) => d.mines), 1)
  const maxArea = Math.max(...by_area.map((a) => Number(a.mtpa) || 0), 1)
  const maxDespatch = Math.max(...despatch_mix.map((d) => Number(d.quantity_t)), 1)

  return (
    <div className="dash">
      <div className="reportbar">
        <button
          className="reportbtn wide"
          onClick={() => misReport({
            summary: data, watchlist, stripping, slippage, prospects, volumetrics,
            changes, docIssues, docCoverage,
          })}
        >
          Generate MIS report
        </button>
        <span className="hint">
          Opens a print-ready document. Every table below also exports as CSV.
        </span>
      </div>

      <div className="kpis">
        <Kpi label="Mines" value={fmtNum(totals.total_mines)}
             sub={`${fmtNum(totals.producing_mines)} producing`} />
        <Kpi label="Rated capacity" value={`${fmtNum(totals.rated_mtpa, 1)} MTPA`}
             sub={`${fmtNum(totals.underground_mines)} underground`} />
        <Kpi label="Area under lease" value={`${fmtNum(totals.total_area_ha)} ha`} />
        <Kpi label="Revenue demanded" value={fmtCurrency(revenue.demanded)}
             sub={`${revenue.collection_efficiency_pct}% collected`} />
        <Kpi label="Outstanding" value={fmtCurrency(revenue.outstanding)} tone="warn" />
        <Kpi label="Pits beyond boundary" value={fmtNum(totals.pits_beyond)} tone="danger" />
        <Kpi label="Undiverted forest" value={fmtNum(totals.forest_violations)} tone="danger" />
        <Kpi label="Dumps outside lease" value={fmtNum(totals.dumps_outside)} tone="danger" />
        <Kpi label="Subsidence exposures" value={fmtNum(totals.subsidence_exposures)} tone="danger" />
        <Kpi label="Void exceeds returns" value={fmtNum(volumetrics.length)} tone="danger" />
        <Kpi label="Imagery change alerts" value={fmtNum(changes.length)} tone="danger" />
        <Kpi label="Document contradictions" value={fmtNum(docIssues.length)} tone="danger" />
        {docCoverage && (
          <Kpi label="Repository searchable"
               value={`${docCoverage.searchable_pct}%`}
               sub={`${fmtNum(docCoverage.pages_awaiting_ocr)} pages awaiting OCR`}
               tone="warn" />
        )}
        <Kpi label="Leases expiring 24 mo" value={fmtNum(totals.expiring_365d)} tone="warn" />
      </div>

      <div className="grid">
        <Card title="Mines by district" hint="Click a row to filter the map">
          {by_district.map((d) => (
            <div className="brow" key={d.district_id} onClick={() => onDrillDown(d.district_id)}>
              <span className="blabel">{d.district}</span>
              <div className="btrack">
                <div className="bfill" style={{ width: `${(d.mines / maxDistrict) * 100}%` }} />
              </div>
              <span className="bval">{d.mines}</span>
              <span className="bval muted">{fmtCurrency(d.outstanding)}</span>
            </div>
          ))}
        </Card>

        <Card title="Output vs overburden" hint="Monthly, all mines — the ratio is the physical constraint">
          <div className="trend">
            {production_trend.map((p, i) => (
              <div key={i} className="tstack"
                   title={`${p.month}: ${fmtNum(p.coal_t)} t coal · ${fmtNum(p.ob_cum)} cum OB · SR ${p.stripping_ratio}`}>
                <div className="tob" style={{ height: `${(Number(p.ob_cum) / maxOb) * 100}%` }} />
                <div className="tcoal" style={{ height: `${(Number(p.coal_t) / maxCoal) * 100}%` }} />
              </div>
            ))}
          </div>
          <div className="legend2">
            <span><i className="sw coal" /> ROM output</span>
            <span><i className="sw ob" /> Overburden</span>
          </div>
        </Card>

        <Card title="Capacity by area">
          {by_area.map((a) => (
            <div className="brow" key={a.area_id}>
              <span className="blabel">{a.area}</span>
              <div className="btrack">
                <div className="bfill alt"
                     style={{ width: `${((Number(a.mtpa) || 0) / maxArea) * 100}%` }} />
              </div>
              <span className="bval">{fmtNum(a.mtpa, 1)}</span>
            </div>
          ))}
        </Card>

        <Card title="Grade profile" hint="The grade band drives the notified price, and the price drives royalty">
          {by_grade.map((g) => (
            <div className="brow" key={g.grade}>
              <span className="blabel">
                {g.grade} · {g.quality_min}–{g.quality_max}
                {g.quality_unit ? ` ${g.quality_unit}` : ''}
              </span>
              <div className="btrack">
                <div className="bfill alt"
                     style={{ width: `${(g.mines / Math.max(...by_grade.map((x) => x.mines), 1)) * 100}%` }} />
              </div>
              <span className="bval">{g.mines}</span>
              <span className="bval muted">₹{fmtNum(g.basic_price)}</span>
            </div>
          ))}
        </Card>

        <Card title="Mine type">
          {by_type.map((t) => (
            <div className="brow" key={t.mine_type}>
              <span className="blabel">{t.mine_type}</span>
              <div className="btrack">
                <div className="bfill"
                     style={{ width: `${(t.mines / totals.total_mines) * 100}%` }} />
              </div>
              <span className="bval">{t.mines}</span>
            </div>
          ))}
        </Card>

        <Card title="Status distribution">
          {by_status.map((s) => (
            <div className="brow" key={s.status}>
              <span className="blabel">{s.status}</span>
              <div className="btrack">
                <div className={`bfill st-${s.status.toLowerCase()}`}
                     style={{ width: `${(s.mines / totals.total_mines) * 100}%` }} />
              </div>
              <span className="bval">{s.mines}</span>
            </div>
          ))}
        </Card>

        <Card title="Despatch by mode">
          {despatch_mix.map((d) => (
            <div className="brow" key={d.mode}>
              <span className="blabel">{d.mode}</span>
              <div className="btrack">
                <div className="bfill alt"
                     style={{ width: `${(Number(d.quantity_t) / maxDespatch) * 100}%` }} />
              </div>
              <span className="bval muted">{fmtTonnes(d.quantity_t)}</span>
            </div>
          ))}
        </Card>

        <Card title="Unauthorised-mining risk watchlist"
              hint="Spatial signals fused with operational ones — every score decomposes into its inputs"
              csv={{ filename: 'minewatch-risk-watchlist', rows: watchlist, columns: [
                { label: 'Mine code', key: 'mine_code' },
                { label: 'Mine name', key: 'mine_name' },
                { label: 'District', key: 'district' },
                { label: 'Area', key: 'area' },
                { label: 'Pit beyond (% of lease)', key: 'pit_beyond_pct' },
                { label: 'Pit beyond (ha)', key: 'pit_beyond_ha' },
                { label: 'Undiverted forest (ha)', key: 'undiverted_forest_ha' },
                { label: 'Dump outside lease (ha)', key: 'dump_outside_ha' },
                { label: 'Boundary overlap (ha)', key: 'overlap_ha' },
                { label: 'Protected encroachment (ha)', key: 'encroach_ha' },
                { label: 'Stripping events', key: 'stripping_events' },
                { label: 'Unexplained coal (t)', key: 'unexplained_output_t' },
                { label: 'Slippage events', key: 'slippage_events' },
                { label: 'Risk score', key: 'risk_score' },
              ] }}>
          <table className="tbl">
            <thead>
              <tr>
                <th>Mine</th><th>Pit beyond</th><th>Forest</th>
                <th>Dump out</th><th>Strip</th><th>Slip</th><th>Score</th>
              </tr>
            </thead>
            <tbody>
              {watchlist.slice(0, 12).map((r) => (
                <tr key={r.mine_id} onClick={() => onSelectMine(r.mine_id)}>
                  <td>{r.mine_code}</td>
                  {/* percentage, not hectares: it is what the score uses, and
                      "30% beyond the boundary" is the statement an officer makes */}
                  <td>{r.pit_beyond_pct ? `${r.pit_beyond_pct}%` : '—'}</td>
                  <td>{Number(r.undiverted_forest_ha) ? `${fmtNum(r.undiverted_forest_ha)} ha` : '—'}</td>
                  <td>{Number(r.dump_outside_ha) ? `${fmtNum(r.dump_outside_ha)} ha` : '—'}</td>
                  <td>{r.stripping_events || '—'}</td>
                  <td>{r.slippage_events || '—'}</td>
                  <td><b className="score">{r.risk_score}</b></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="Stripping-ratio collapse"
              hint="Coal reported that the overburden moved does not support"
              csv={{ filename: 'minewatch-stripping-collapse', rows: stripping, columns: [
                { label: 'Mine code', key: 'mine_code' },
                { label: 'Mine name', key: 'mine_name' },
                { label: 'District', key: 'district' },
                { label: 'Month', key: 'period_start' },
                { label: 'Stripping ratio (cum/t)', key: 'stripping_ratio' },
                { label: 'Mine median ratio (cum/t)', key: 'median_ratio' },
                { label: 'Ratio of median', key: 'ratio_of_median' },
                { label: 'Coal reported (t)', key: 'rom_tonne' },
                { label: 'Overburden removed (cum)', key: 'ob_removed_cum' },
                { label: 'Coal supported by OB (t)', key: 'implied_output_t' },
                { label: 'Unexplained coal (t)', key: 'unexplained_output_t' },
              ] }}>
          <table className="tbl">
            <thead>
              <tr>
                <th>Mine</th><th>Month</th><th>Ratio</th>
                <th>Median</th><th>Unexplained</th>
              </tr>
            </thead>
            <tbody>
              {stripping.slice(0, 12).map((r, i) => (
                <tr key={i} onClick={() => onSelectMine(r.mine_id)}>
                  <td>{r.mine_code}</td>
                  <td>{fmtDate(r.period_start)}</td>
                  <td><b>{r.stripping_ratio}</b></td>
                  <td>{r.median_ratio}</td>
                  <td className="score">{fmtTonnes(r.unexplained_output_t)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">
            Read a row as: at this mine's own median ratio, the overburden it
            moved that month supports a certain tonnage of coal. It reported
            more. The difference is the last column — and it is arithmetic the
            operator can check, not a score they have to take on trust.
          </p>
        </Card>

        <Card title="New excavation detected from imagery"
              hint="Vegetation index differenced between two dates, seasonal shift removed — the automated form of the swipe tool"
              csv={{ filename: 'minewatch-change-alerts', rows: changes, columns: [
                { label: 'Mine code', key: 'mine_code' },
                { label: 'Mine name', key: 'mine_name' },
                { label: 'District', key: 'district' },
                { label: 'From date', key: 'from_date' },
                { label: 'To date', key: 'to_date' },
                { label: 'Interval (days)', key: 'interval_days' },
                { label: 'Sensor', key: 'sensor' },
                { label: 'Index', key: 'index_used' },
                { label: 'Threshold', key: 'threshold' },
                { label: 'Scene shift removed', key: 'scene_shift' },
                { label: 'Change (ha)', key: 'change_ha' },
                { label: 'Outside boundary (ha)', key: 'outside_boundary_ha' },
                { label: 'Outside (%)', key: 'pct_outside' },
              ] }}>
          <table className="tbl">
            <thead>
              <tr><th>Mine</th><th>Window</th><th>Changed</th>
                <th>Outside</th><th>%</th></tr>
            </thead>
            <tbody>
              {changes.slice(0, 12).map((c) => (
                <tr key={c.detection_id} onClick={() => onSelectMine(c.mine_id)}>
                  <td>{c.mine_code}</td>
                  <td>{fmtNum(c.interval_days)} d</td>
                  <td>{fmtNum(c.change_ha, 1)} ha</td>
                  <td className="score">{fmtNum(c.outside_boundary_ha, 1)} ha</td>
                  <td><b className="score">{c.pct_outside}%</b></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">
            Detections are cross-checked against the surveyed pit: a mine
            appearing on both this list and "pit beyond boundary" has been
            found by imagery and by ground survey independently.
          </p>
        </Card>

        <Card title="Volumetric reconciliation"
              hint="Surveyed void against what the monthly returns account for — the returns checked against the ground, not against themselves"
              csv={{ filename: 'minewatch-volumetrics', rows: volumetrics, columns: [
                { label: 'Mine code', key: 'mine_code' },
                { label: 'Mine name', key: 'mine_name' },
                { label: 'District', key: 'district' },
                { label: 'Survey date', key: 'survey_date' },
                { label: 'Survey source', key: 'source' },
                { label: 'Pit area (ha)', key: 'pit_ha' },
                { label: 'Mean depth (m)', key: 'mean_depth_m' },
                { label: 'Surveyed void (Mcum)', key: 'surveyed_mcum' },
                { label: 'Overburden reported (Mcum)', key: 'reported_ob_mcum' },
                { label: 'Coal void (Mcum)', key: 'material_void_mcum' },
                { label: 'Accounted (Mcum)', key: 'accounted_mcum' },
                { label: 'Unaccounted (Mcum)', key: 'unaccounted_mcum' },
                { label: 'Ratio surveyed:accounted', key: 'ratio_surveyed_to_accounted' },
              ] }}>
          <table className="tbl">
            <thead>
              <tr><th>Mine</th><th>Surveyed</th><th>Accounted</th>
                <th>Unaccounted</th><th>Ratio</th></tr>
            </thead>
            <tbody>
              {volumetrics.slice(0, 12).map((v) => (
                <tr key={v.mine_id} onClick={() => onSelectMine(v.mine_id)}>
                  <td>{v.mine_code}</td>
                  <td>{fmtNum(v.surveyed_mcum, 2)}</td>
                  <td>{fmtNum(v.accounted_mcum, 2)}</td>
                  <td className="score">{fmtNum(v.unaccounted_mcum, 2)} Mcum</td>
                  <td><b className="score">{v.ratio_surveyed_to_accounted}×</b></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">
            Read a row as: the hole in the ground holds this many million cubic
            metres, and the monthly returns explain this many. The difference
            left the site without a return behind it. Independent of the
            stripping-ratio check — different source, same question.
          </p>
        </Card>

        <Card title="Documents contradicting the master record"
              hint="Figures stated in the file against figures held in the database — when they disagree, one of them is wrong"
              csv={{ filename: 'minewatch-document-discrepancies', rows: docIssues, columns: [
                { label: 'Mine code', key: 'mine_code' },
                { label: 'Mine name', key: 'mine_name' },
                { label: 'District', key: 'district' },
                { label: 'Document', key: 'category' },
                { label: 'Page', key: 'page_no' },
                { label: 'Field', key: 'label' },
                { label: 'Document states', key: 'document_value' },
                { label: 'Master record holds', key: 'master_value' },
                { label: 'Difference (%)', key: 'difference_pct' },
                { label: 'Tolerance (%)', key: 'tolerance_pct' },
                { label: 'Snippet', key: 'snippet' },
              ] }}>
          <table className="tbl">
            <thead>
              <tr><th>Mine</th><th>Document</th><th>Field</th>
                <th>Document</th><th>Master</th><th>Diff</th></tr>
            </thead>
            <tbody>
              {docIssues.slice(0, 12).map((d, i) => (
                <tr key={i} onClick={() => onSelectMine(d.mine_id)}>
                  <td>{d.mine_code}</td>
                  <td>{d.category}</td>
                  <td>{d.label}</td>
                  <td>{fmtNum(d.document_value, 2)}</td>
                  <td>{fmtNum(d.master_value, 2)}</td>
                  <td><b className="score">{d.difference_pct}%</b></td>
                </tr>
              ))}
            </tbody>
          </table>
          {docCoverage && (
            <p className="hint">
              Extraction covers the {fmtNum(docCoverage.pages_searchable)} pages
              that carry text. {fmtNum(docCoverage.pages_awaiting_ocr)} pages are
              still awaiting OCR and cannot be checked — findings hide in those.
            </p>
          )}
        </Card>

        <Card title="Grade slippage"
              hint="Declared band below third-party assay — royalty short-levied per tonne"
              csv={{ filename: 'minewatch-grade-slippage', rows: slippage, columns: [
                { label: 'Mine code', key: 'mine_code' },
                { label: 'Mine name', key: 'mine_name' },
                { label: 'District', key: 'district' },
                { label: 'Sampled on', key: 'sampled_on' },
                { label: 'Declared grade', key: 'declared_grade' },
                { label: 'Declared band (kcal/kg)', key: 'declared_band' },
                { label: 'Assayed GCV (kcal/kg)', key: 'assayed_value' },
                { label: 'Assayed grade', key: 'analysed_grade' },
                { label: 'Declared price (INR/t)', key: 'declared_price' },
                { label: 'Assayed price (INR/t)', key: 'analysed_price' },
                { label: 'Price gap (INR/t)', key: 'price_gap_per_t' },
                { label: 'Royalty short (INR/t)', key: 'royalty_short_per_t' },
                { label: 'Laboratory', key: 'lab' },
              ] }}>
          <table className="tbl">
            <thead>
              <tr>
                <th>Mine</th><th>Sampled</th><th>Declared</th>
                <th>Assayed</th><th>Royalty short</th>
              </tr>
            </thead>
            <tbody>
              {slippage.slice(0, 12).map((r, i) => (
                <tr key={i} onClick={() => onSelectMine(r.mine_id)}>
                  <td>{r.mine_code}</td>
                  <td>{fmtDate(r.sampled_on)}</td>
                  <td>{r.declared_grade}</td>
                  <td><b>{r.analysed_grade}</b> ({r.assayed_value})</td>
                  <td className="score">₹{fmtNum(r.royalty_short_per_t, 2)}/t</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="Production anomalies"
              hint="Robust z-score ≥ 3.5, with the deviation stated">
          <table className="tbl">
            <thead>
              <tr><th>Mine</th><th>Month</th><th>Observed</th><th>vs median</th><th>% capacity</th></tr>
            </thead>
            <tbody>
              {anomalies.slice(0, 10).map((a, i) => (
                <tr key={i} onClick={() => onSelectMine(a.mine_id)}>
                  <td>{a.mine_code}</td>
                  <td>{fmtDate(a.period_start)}</td>
                  <td>{fmtTonnes(a.rom_tonne)}</td>
                  <td><b>{a.times_median}×</b></td>
                  <td>{a.pct_of_monthly_capacity}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="Prospect blocks — ranked"
              hint="Undeveloped ground, scored on resource and what legally stands in the way"
              csv={{ filename: 'minewatch-prospects', rows: prospects, columns: [
                { label: 'Block code', key: 'block_code' },
                { label: 'Name', key: 'name' },
                { label: 'Area', key: 'area' },
                { label: 'District', key: 'district' },
                { label: 'Verdict', key: 'verdict' },
                { label: 'Method', get: (r) => r.method.method },
                { label: 'Confidence', get: (r) => r.resource.confidence },
                { label: 'Boreholes', get: (r) => r.resource.boreholes },
                { label: 'Coal-bearing boreholes', get: (r) => r.resource.mineralised_boreholes },
                { label: 'Mean spacing (m)', get: (r) => r.resource.mean_spacing_m },
                { label: 'Net seam (m)', get: (r) => r.resource.net_thickness_m },
                { label: 'Depth to first seam (m)', get: (r) => r.resource.mean_depth_m },
                { label: 'Weighted GCV', get: (r) => r.resource.weighted_quality },
                { label: 'Grade', get: (r) => r.resource.grade },
                { label: 'Stripping ratio (cum/t)', get: (r) => r.method.stripping_ratio },
                { label: 'In situ (Mt)', get: (r) => r.resource.insitu_mt },
                { label: 'Recoverable (Mt)', get: (r) => r.resource.recoverable_mt },
                { label: 'Gross area (ha)', get: (r) => r.land.gross_ha },
                { label: 'Available (ha)', get: (r) => r.land.available_ha },
                { label: 'Available (%)', get: (r) => r.land.available_pct },
                { label: 'Forest conditional (ha)', get: (r) => r.land.forest_conditional_ha },
                { label: 'Reasons', get: (r) => r.reasons.join(' | ') },
              ] }}>
          <table className="tbl">
            <thead>
              <tr>
                <th>Block</th><th>Verdict</th><th>Method</th>
                <th>Recoverable</th><th>Available</th>
              </tr>
            </thead>
            <tbody>
              {prospects.slice(0, 12).map((p) => (
                <tr key={p.block_id} onClick={() => onSelectProspect && onSelectProspect(p.block_id)}>
                  <td>{p.block_code}</td>
                  <td>
                    <b className={`vdot v-${p.verdict.toLowerCase().replace(/ /g, '-')}`} />
                    {p.verdict}
                  </td>
                  <td>{p.method.method}</td>
                  <td>
                    {p.resource.recoverable_mt === null
                      ? '—'
                      : <b>{fmtNum(p.resource.recoverable_mt, 1)} Mt</b>}
                  </td>
                  <td>{p.land.available_pct}%</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">
            Recoverable tonnage assumes forest diversions are granted where the
            block contains forest. Nothing here nets off mining cost.
          </p>
        </Card>

        <Card title="Leases expiring within 24 months">
          <table className="tbl">
            <thead><tr><th>Mine</th><th>District</th><th>Expiry</th><th>Days</th></tr></thead>
            <tbody>
              {expiring.slice(0, 10).map((e) => (
                <tr key={e.id} onClick={() => onSelectMine(e.id)}>
                  <td>{e.mine_code}</td>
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

function Card({ title, hint, csv, children }) {
  return (
    <section className="card">
      <header>
        <div className="cardhead">
          <h3>{title}</h3>
          {csv && (
            <button
              className="csvbtn"
              title="Download this table as CSV"
              onClick={() => downloadCSV(csv.filename, csv.rows, csv.columns)}
            >
              CSV
            </button>
          )}
        </div>
        {hint && <span className="hint">{hint}</span>}
      </header>
      <div className="cardbody">{children}</div>
    </section>
  )
}
