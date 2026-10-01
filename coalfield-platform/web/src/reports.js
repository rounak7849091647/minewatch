/**
 * Report generation — CSV extracts and print-ready documents.
 *
 * Everything here runs in the browser. That is deliberate rather than lazy:
 * the same code produces reports against the live API and against the
 * serverless build, so a demonstration cannot show a document that the
 * deployed version turns out not to produce.
 *
 * TWO RULES THROUGHOUT.
 *
 * 1. A report repeats the arithmetic, not just the conclusion. The whole
 *    platform refuses to emit a bare score; a document that drops the workings
 *    on its way to the printer would undo that at the last step, and the
 *    printed page is the artefact that actually reaches a hearing.
 *
 * 2. Every document is stamped as synthetic and non-statutory, in the header,
 *    in a watermark and in the footer. These templates are shaped like the
 *    notices a regulator really serves, which is exactly why a demo copy must
 *    be impossible to mistake for one.
 */

const PRODUCT = 'MineWatch'
const SUBTITLE = 'Mineral Monitoring & Decision Support Platform'

const nf = (n, d = 0) =>
  n === null || n === undefined || n === ''
    ? '—'
    : Number(n).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d })

// Crore for coalfield-level totals. Raw rupees are correct on a single demand
// and unreadable across 96 mines: nobody parses Rs 94,08,75,97,475.26 at a
// glance, and a figure nobody can read is a figure nobody checks.
const cr = (n) =>
  n === null || n === undefined ? '—' : `₹${nf(Number(n) / 1e7, 2)} Cr`

const dt = (s) =>
  s ? new Date(s).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : '—'

const esc = (s) =>
  String(s === null || s === undefined ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')

// ===========================================================================
// CSV
// ===========================================================================

/**
 * RFC 4180 quoting. Naive join-with-commas breaks the moment a mine name
 * contains one, and every downstream column silently shifts by one.
 */
function csvCell(v) {
  if (v === null || v === undefined) return ''
  const s = String(v)
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

export function toCSV(rows, columns) {
  const head = columns.map((c) => csvCell(c.label)).join(',')
  const body = rows.map((r) =>
    columns.map((c) => csvCell(typeof c.get === 'function' ? c.get(r) : r[c.key])).join(','))
  return [head, ...body].join('\r\n')
}

export function downloadCSV(filename, rows, columns) {
  // The BOM is what makes Excel open UTF-8 correctly on Windows. Without it,
  // every rupee sign and en-dash arrives as mojibake and someone assumes the
  // data is corrupt.
  const blob = new Blob(['﻿' + toCSV(rows, columns)],
    { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename.endsWith('.csv') ? filename : `${filename}.csv`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

// ===========================================================================
// Print-ready documents
// ===========================================================================

const DOC_CSS = `
  @page { size: A4; margin: 18mm 16mm; }
  * { box-sizing: border-box; }
  body {
    font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
    color: #0f172a; font-size: 11.5px; line-height: 1.5; margin: 0;
    -webkit-print-color-adjust: exact; print-color-adjust: exact;
  }
  .sheet { max-width: 190mm; margin: 0 auto; padding: 14px; position: relative; }
  .wm {
    position: fixed; inset: 0; display: grid; place-items: center;
    font-size: 68px; font-weight: 800; color: rgba(15,23,42,.06);
    transform: rotate(-28deg); pointer-events: none; z-index: 0;
    letter-spacing: .06em; text-align: center;
  }
  .content { position: relative; z-index: 1; }
  header.doc { border-bottom: 3px solid #0f766e; padding-bottom: 10px; margin-bottom: 4px; }
  .brandrow { display: flex; align-items: center; gap: 12px; }
  .mark {
    width: 38px; height: 38px; border-radius: 7px; background: #0b1220; color: #f59e0b;
    display: grid; place-items: center; font-weight: 800; font-size: 13px; flex: none;
  }
  .brandrow h1 { font-size: 14px; margin: 0; letter-spacing: .01em; }
  .brandrow p { font-size: 10px; margin: 2px 0 0; color: #64748b; }
  h2.title { font-size: 17px; margin: 14px 0 2px; }
  .meta { display: flex; flex-wrap: wrap; gap: 4px 22px; font-size: 10.5px; color: #475569; }
  .meta b { color: #0f172a; font-weight: 600; }
  .banner {
    margin: 12px 0 16px; padding: 8px 11px; border-radius: 5px;
    background: #fffbeb; border-left: 4px solid #d97706; color: #78350f; font-size: 10.5px;
  }
  section { margin-top: 16px; break-inside: avoid; }
  h3 {
    font-size: 11px; text-transform: uppercase; letter-spacing: .08em; color: #475569;
    margin: 0 0 7px; padding-bottom: 4px; border-bottom: 1px solid #e2e8f0;
  }
  table { width: 100%; border-collapse: collapse; font-size: 10.5px; }
  th {
    text-align: left; font-size: 9.5px; text-transform: uppercase; letter-spacing: .04em;
    color: #475569; padding: 5px 6px; border-bottom: 1px solid #cbd5e1; background: #f8fafc;
  }
  td { padding: 5px 6px; border-bottom: 1px solid #eef2f6; vertical-align: top; }
  td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .kv { display: grid; grid-template-columns: 1fr 1fr; gap: 3px 26px; }
  .kv > div { display: flex; justify-content: space-between; gap: 12px;
              border-bottom: 1px dotted #e2e8f0; padding: 3px 0; }
  .kv dt { color: #64748b; }
  .kv dd { margin: 0; font-weight: 600; }
  .flag { color: #b91c1c; font-weight: 700; }
  .ok { color: #15803d; font-weight: 600; }
  ul.reasons { margin: 0; padding-left: 16px; }
  ul.reasons li { margin-bottom: 5px; }
  .workings {
    background: #f8fafc; border-left: 3px solid #0f766e; padding: 8px 11px;
    border-radius: 0 4px 4px 0; font-size: 10.5px; margin-top: 9px;
  }
  .workings b { display: block; margin-bottom: 3px; }
  footer.doc {
    margin-top: 22px; padding-top: 9px; border-top: 1px solid #e2e8f0;
    font-size: 9.5px; color: #64748b; line-height: 1.6;
  }
  .sign { margin-top: 26px; display: flex; justify-content: space-between; gap: 40px; }
  .sign div { flex: 1; border-top: 1px solid #94a3b8; padding-top: 5px;
              font-size: 10px; color: #475569; }
  @media print { .noprint { display: none !important; } }
  .toolbar {
    position: sticky; top: 0; background: #0b1220; color: #fff; padding: 9px 14px;
    display: flex; gap: 10px; align-items: center; font-size: 12px; z-index: 5;
  }
  .toolbar button {
    background: #f59e0b; color: #0b1220; border: 0; padding: 6px 14px;
    border-radius: 5px; font-weight: 600; cursor: pointer; font-size: 12px;
  }
  .toolbar span { color: #94a3b8; }
`

function reference(prefix, key) {
  // Deterministic per subject per day: reopening the same report on the same
  // day reproduces the same reference, which is what makes it quotable.
  const d = new Date()
  const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`
  let h = 0
  for (let i = 0; i < String(key).length; i += 1) {
    h = (h * 31 + String(key).charCodeAt(i)) >>> 0
  }
  return `${prefix}/${stamp}/${String(h % 100000).padStart(5, '0')}`
}

function shell({ title, subject, ref, banner, body }) {
  const now = new Date().toLocaleString('en-IN',
    { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>${esc(title)} — ${esc(subject)}</title><style>${DOC_CSS}</style></head><body>
<div class="toolbar noprint">
  <button onclick="window.print()">Print / Save as PDF</button>
  <span>Use your browser's print dialog and choose "Save as PDF".</span>
</div>
<div class="wm">SYNTHETIC DEMONSTRATION DATA</div>
<div class="sheet"><div class="content">
  <header class="doc">
    <div class="brandrow">
      <div class="mark">CW</div>
      <div><h1>${PRODUCT}</h1><p>${SUBTITLE}</p></div>
    </div>
    <h2 class="title">${esc(title)}</h2>
    <div class="meta">
      <span>Subject: <b>${esc(subject)}</b></span>
      <span>Reference: <b>${esc(ref)}</b></span>
      <span>Generated: <b>${esc(now)}</b></span>
    </div>
  </header>
  <div class="banner">${banner}</div>
  ${body}
  <footer class="doc">
    Generated by ${PRODUCT} from synthetic demonstration data. Every figure above
    is fabricated for demonstration and no part of this document is a statutory
    notice, a demand, a resource statement or a certificate. Mine names, operator
    names and all quantities are invented. Grade prices are indicative and are not
    a notified price schedule.
  </footer>
</div></div></body></html>`
}

function openDoc(html) {
  const w = window.open('', '_blank')
  if (!w) {
    alert('Your browser blocked the report window. Allow pop-ups for this site and try again.')
    return
  }
  w.document.open()
  w.document.write(html)
  w.document.close()
}

const NOT_A_NOTICE =
  '<b>This is not a served notice.</b> It is a demonstration document produced ' +
  'from synthetic data. Before anything of this shape is issued, the findings ' +
  'must be verified on the ground and the figures re-derived from the ' +
  'authoritative record.'

// ---------------------------------------------------------------------------
// Mine compliance report
// ---------------------------------------------------------------------------

export function mineComplianceReport(detail) {
  const { mine, grades, production, revenue, boundaries, dumps, conflicts,
    protected_proximity, forest, subsidence, pit, grade_slippage,
    incidents, documents, penalties, volumetrics, change_detection,
    document_discrepancies } = detail

  const current = boundaries.find((b) => b.is_current) || {}
  const recent = production.slice(-12)
  const ratios = production.map((p) => Number(p.stripping_ratio)).filter((r) => r > 0)
  const medianSr = ratios.length
    ? [...ratios].sort((a, b) => a - b)[Math.floor(ratios.length / 2)] : null
  const collapses = recent.filter((p) =>
    medianSr && p.stripping_ratio && Number(p.stripping_ratio) < medianSr * 0.55)
  const dumpsOut = dumps.filter((d) => Number(d.outside_ha) > 0)
  const expiredDocs = documents.filter((d) => d.expired)

  const findings = []
  if (pit && Number(pit.beyond_ha) > 0) {
    findings.push(['Excavation beyond the sanctioned boundary',
      `${nf(pit.beyond_ha, 2)} ha`,
      `Surveyed pit ${nf(pit.pit_ha, 2)} ha (${esc(pit.source)}, ${dt(pit.survey_date)}) against a sanctioned boundary of ${nf(current.computed_ha, 2)} ha.`])
  }
  if (forest && Number(forest.undiverted_ha) > 0.01) {
    findings.push(['Forest land without a Stage-II diversion',
      `${nf(forest.undiverted_ha, 2)} ha`,
      `${nf(forest.forest_in_lease_ha, 2)} ha of forest lies inside the lease; ${nf(forest.diverted_ha, 2)} ha is covered by a diversion order.${forest.no_diversion_on_record ? ' No Stage-II order is on record.' : ''}`])
  }
  dumpsOut.forEach((d) => {
    findings.push(['Overburden dump outside the lease',
      `${nf(d.outside_ha, 2)} ha`,
      `${esc(d.dump_name)} (${esc(d.dump_type)}, stability ${esc(d.stability)}) covers ${nf(d.dump_ha, 2)} ha, of which ${nf(d.outside_ha, 2)} ha lies outside the sanctioned boundary.`])
  })
  conflicts.forEach((c) => {
    findings.push(['Boundary conflict with an adjoining lease',
      `${nf(c.overlap_ha, 3)} ha`,
      `Sanctioned boundary overlaps ${esc(c.other_mine_code)} (${esc(c.other_mine)}).`])
  })
  subsidence.forEach((s) => {
    findings.push(['Subsidence over habitation',
      `${nf(s.exposed_ha, 2)} ha`,
      `${esc(s.habitation)}, population ${nf(s.population)}, within a ${esc(s.risk_level)}-risk subsidence zone.`])
  })
  protected_proximity.filter((p) => p.intersects && p.layer_type !== 'forest').forEach((p) => {
    findings.push([`Encroachment — ${esc(p.layer_type.replace(/_/g, ' '))}`,
      `${nf(p.encroach_ha, 2)} ha`, esc(p.reference_name)])
  })
  collapses.forEach((p) => {
    findings.push(['Stripping-ratio collapse',
      `${nf(p.stripping_ratio, 2)} cum/t`,
      `Month beginning ${dt(p.period_start)}: overburden ${nf(p.ob_removed_cum)} cum against coal ${nf(p.rom_tonne)} t, a ratio of ${nf(p.stripping_ratio, 2)} against this mine's own median of ${nf(medianSr, 2)}.`])
  })
  if (change_detection) {
    findings.push(['New excavation detected from imagery',
      `${nf(change_detection.outside_boundary_ha, 2)} ha`,
      `${nf(change_detection.change_ha, 2)} ha of new bare ground between ${dt(change_detection.from_date)} and ${dt(change_detection.to_date)} (${esc(change_detection.sensor)}, ${esc(change_detection.index_used)}, threshold ${change_detection.threshold}, scene shift ${change_detection.scene_shift} removed), of which ${nf(change_detection.outside_boundary_ha, 2)} ha lies outside the sanctioned boundary.`])
  }
  if (volumetrics && Number(volumetrics.ratio_surveyed_to_accounted) > 1.35) {
    findings.push(['Surveyed void exceeds the returns',
      `${nf(volumetrics.unaccounted_mcum, 2)} Mcum`,
      `Surveyed pit ${nf(volumetrics.pit_ha, 1)} ha at ${nf(volumetrics.mean_depth_m, 1)} m mean depth holds ${nf(volumetrics.surveyed_mcum, 2)} Mcum. Returns account for ${nf(volumetrics.accounted_mcum, 2)} Mcum (${nf(volumetrics.reported_ob_mcum, 2)} overburden + ${nf(volumetrics.material_void_mcum, 2)} coal void) — a ratio of ${volumetrics.ratio_surveyed_to_accounted}.`])
  }
  if (grade_slippage.length) {
    const worst = grade_slippage[0]
    findings.push(['Declared grade below third-party assay',
      `₹${nf(worst.price_gap_per_t, 2)}/t`,
      `${grade_slippage.length} sample(s). Latest: declared ${esc(worst.declared_grade)} (${esc(worst.declared_band)} kcal/kg), assayed ${nf(worst.assayed_value)} = ${esc(worst.analysed_grade)}.`])
  }
  ;(document_discrepancies || []).forEach((d) => {
    findings.push(['Document contradicts the master record',
      `${nf(d.difference_pct, 1)}%`,
      `${esc(d.category)}, page ${d.page_no}: ${esc(d.note)}. Text read: "${esc(d.snippet)}"`])
  })
  expiredDocs.forEach((d) => {
    findings.push(['Statutory clearance lapsed', dt(d.valid_until), esc(d.category)])
  })

  const body = `
  <section>
    <h3>Mine particulars</h3>
    <div class="kv">
      <div><dt>Mine</dt><dd>${esc(mine.mine_name)}</dd></div>
      <div><dt>Code</dt><dd>${esc(mine.mine_code)}</dd></div>
      <div><dt>Block</dt><dd>${esc(mine.block_name)}</dd></div>
      <div><dt>Operator</dt><dd>${esc(mine.company)} (${esc(mine.company_type)})</dd></div>
      <div><dt>Area / coalfield</dt><dd>${esc(mine.area)} · ${esc(mine.coalfield)}</dd></div>
      <div><dt>District</dt><dd>${esc(mine.district)}</dd></div>
      <div><dt>Type / method</dt><dd>${esc(mine.mine_type)} · ${esc(mine.mining_method)}</dd></div>
      <div><dt>Status</dt><dd>${esc(mine.status)}</dd></div>
      <div><dt>Lease area (recorded)</dt><dd>${nf(mine.lease_area_ha, 2)} ha</dd></div>
      <div><dt>Lease area (surveyed)</dt><dd>${nf(current.computed_ha, 2)} ha</dd></div>
      <div><dt>Rated capacity</dt><dd>${nf(mine.rated_capacity_mtpa, 3)} MTPA</dd></div>
      <div><dt>Lease valid to</dt><dd>${dt(mine.expiry_date)}</dd></div>
    </div>
  </section>

  <section>
    <h3>Findings (${findings.length})</h3>
    ${findings.length === 0
      ? '<p class="ok">No compliance findings recorded against this mine on the current data.</p>'
      : `<table><thead><tr><th>Finding</th><th class="num">Extent</th><th>Basis</th></tr></thead><tbody>
        ${findings.map(([f, x, b]) =>
          `<tr><td class="flag">${f}</td><td class="num">${x}</td><td>${b}</td></tr>`).join('')}
      </tbody></table>`}
  </section>

  <section>
    <h3>Production and overburden — last 12 returns</h3>
    <table><thead><tr>
      <th>Period</th><th class="num">ROM output (t)</th><th class="num">Overburden (cum)</th>
      <th class="num">Stripping ratio</th><th class="num">Closing stock (t)</th><th>Entry</th>
    </tr></thead><tbody>
      ${recent.map((p) => `<tr>
        <td>${dt(p.period_start)}</td>
        <td class="num">${nf(p.rom_tonne)}</td>
        <td class="num">${nf(p.ob_removed_cum)}</td>
        <td class="num${medianSr && p.stripping_ratio && Number(p.stripping_ratio) < medianSr * 0.55 ? ' flag' : ''}">${nf(p.stripping_ratio, 2)}</td>
        <td class="num">${nf(p.closing_stock_t)}</td>
        <td>${esc(p.entry_mode)}</td></tr>`).join('')}
    </tbody></table>
    ${medianSr ? `<div class="workings"><b>How the stripping ratio is read</b>
      Overburden moved divided by coal produced, in cubic metres per tonne. It is a
      physical property of the pit and moves slowly. This mine's median over the
      period on record is ${nf(medianSr, 2)} cum/t; a month below
      ${nf(medianSr * 0.55, 2)} cum/t is flagged, because the coal reported is then
      not supported by the rock actually moved.</div>` : ''}
  </section>

  ${volumetrics ? `<section>
    <h3>Volumetric reconciliation</h3>
    <table><thead><tr><th>Quantity</th><th class="num">Mcum</th><th>Source</th></tr></thead><tbody>
      <tr><td>Surveyed void</td><td class="num">${nf(volumetrics.surveyed_mcum, 3)}</td>
        <td>${esc(volumetrics.source)} survey, ${dt(volumetrics.survey_date)} — ${nf(volumetrics.pit_ha, 1)} ha at ${nf(volumetrics.mean_depth_m, 1)} m mean depth</td></tr>
      <tr><td>Overburden reported</td><td class="num">${nf(volumetrics.reported_ob_mcum, 3)}</td><td>Monthly returns</td></tr>
      <tr><td>Coal void</td><td class="num">${nf(volumetrics.material_void_mcum, 3)}</td><td>Coal tonnage / 1.35 t per cubic metre</td></tr>
      <tr><td><b>Accounted for</b></td><td class="num"><b>${nf(volumetrics.accounted_mcum, 3)}</b></td><td>Overburden + coal void</td></tr>
      <tr><td><b>Unaccounted</b></td>
        <td class="num ${Number(volumetrics.ratio_surveyed_to_accounted) > 1.35 ? 'flag' : ''}"><b>${nf(volumetrics.unaccounted_mcum, 3)}</b></td>
        <td><b>ratio ${volumetrics.ratio_surveyed_to_accounted}</b></td></tr>
    </tbody></table>
    <div class="workings"><b>Why the two figures should agree</b>
      Everything removed from the pit was either coal or overburden, so the
      surveyed void must equal the overburden reported plus the coal tonnage
      divided by its in-situ density. This tests the returns against the ground
      rather than against themselves: a return can be written to be internally
      consistent, but it still has to agree with a survey the mine office does
      not produce. Ratios between 0.9 and 1.3 are ordinary survey and reporting
      variance.</div>
  </section>` : ''}

  <section>
    <h3>Grades worked</h3>
    <table><thead><tr><th>Grade</th><th class="num">Grade band${
      grades[0] && grades[0].quality_unit ? ` (${esc(grades[0].quality_unit)})` : ''}</th>
      <th class="num">Share</th><th class="num">Notified price (₹/t)</th><th>Declared</th>
    </tr></thead><tbody>
      ${grades.map((g) => `<tr><td>${esc(g.code)}</td>
        <td class="num">${nf(g.quality_min)}–${nf(g.quality_max)}</td>
        <td class="num">${nf(g.share_pct, 2)}%</td>
        <td class="num">${nf(g.basic_price, 2)}</td>
        <td>${g.is_primary ? 'yes' : ''}</td></tr>`).join('')}
    </tbody></table>
  </section>

  <section>
    <h3>Revenue position</h3>
    <div class="kv">
      <div><dt>Demanded</dt><dd>${cr(revenue.total_demanded)}</dd></div>
      <div><dt>Collected</dt><dd>${cr(revenue.total_paid)}</dd></div>
      <div><dt>Outstanding</dt><dd class="${Number(revenue.outstanding) > 0 ? 'flag' : ''}">${cr(revenue.outstanding)}</dd></div>
      <div><dt>Outstanding (rupees)</dt><dd>₹${nf(revenue.outstanding, 2)}</dd></div>
      <div><dt>Oldest unpaid demand</dt><dd>${dt(revenue.oldest_unpaid_due)}</dd></div>
    </div>
    ${penalties.length ? `<table style="margin-top:9px"><thead><tr>
        <th>Penalty</th><th class="num">Amount (₹)</th><th>Levied</th><th>Paid</th>
      </tr></thead><tbody>
      ${penalties.map((p) => `<tr><td>${esc(p.reason)}</td>
        <td class="num">${nf(p.amount, 2)}</td><td>${dt(p.levied_on)}</td>
        <td>${p.paid ? 'yes' : '<span class="flag">no</span>'}</td></tr>`).join('')}
      </tbody></table>` : ''}
  </section>

  ${incidents.length ? `<section>
    <h3>Reportable safety incidents</h3>
    <table><thead><tr><th>Date</th><th>Category</th><th>Severity</th>
      <th>DGMS reference</th><th>Status</th></tr></thead><tbody>
      ${incidents.map((i) => `<tr><td>${dt(i.occurred_on)}</td><td>${esc(i.category)}</td>
        <td class="${i.severity === 'Fatal' ? 'flag' : ''}">${esc(i.severity)}</td>
        <td>${esc(i.dgms_ref)}</td>
        <td>${i.closed ? 'closed' : '<span class="flag">open</span>'}</td></tr>`).join('')}
    </tbody></table></section>` : ''}

  <section>
    <h3>Documents on record</h3>
    <table><thead><tr><th>Category</th><th>Version</th><th>Status</th>
      <th>Valid until</th></tr></thead><tbody>
      ${documents.map((d) => `<tr><td>${esc(d.category)}</td><td>v${esc(d.version)}</td>
        <td>${esc(d.status)}</td>
        <td class="${d.expired ? 'flag' : ''}">${d.valid_until ? dt(d.valid_until) + (d.expired ? ' — EXPIRED' : '') : '—'}</td>
      </tr>`).join('')}
    </tbody></table>
  </section>

  <div class="sign">
    <div>Prepared by</div><div>Verified by</div><div>Date</div>
  </div>`

  openDoc(shell({
    title: 'Mine Compliance Report',
    subject: `${mine.mine_code} — ${mine.mine_name}`,
    ref: reference('CW/MCR', mine.mine_code),
    banner: NOT_A_NOTICE,
    body,
  }))
}

// ---------------------------------------------------------------------------
// Prospectivity assessment report
// ---------------------------------------------------------------------------

export function prospectivityReport(a) {
  const r = a.resource
  const m = a.method
  const l = a.land

  const body = `
  <section>
    <h3>Verdict</h3>
    <div class="kv">
      <div><dt>Assessment</dt><dd>${esc(a.verdict)}</dd></div>
      <div><dt>Indicated method</dt><dd>${esc(m.method)}</dd></div>
      <div><dt>Resource confidence</dt><dd>${esc(r.confidence)}</dd></div>
      <div><dt>Grade</dt><dd>${esc(r.grade || '—')}</dd></div>
    </div>
  </section>

  <section>
    <h3>Resource</h3>
    <div class="kv">
      <div><dt>Recoverable</dt><dd>${r.recoverable_mt === null ? 'not estimated' : nf(r.recoverable_mt, 2) + ' Mt'}</dd></div>
      <div><dt>In situ</dt><dd>${r.insitu_mt === null ? 'not estimated' : nf(r.insitu_mt, 2) + ' Mt'}</dd></div>
      <div><dt>Net workable seam</dt><dd>${nf(r.net_thickness_m, 2)} m</dd></div>
      <div><dt>Depth to first seam</dt><dd>${r.mean_depth_m ? nf(r.mean_depth_m, 1) + ' m' : '—'}</dd></div>
      <div><dt>Thickness-weighted GCV</dt><dd>${r.weighted_quality ? nf(r.weighted_quality) + ' kcal/kg' : '—'}</dd></div>
      <div><dt>Stripping ratio</dt><dd>${m.stripping_ratio ? nf(m.stripping_ratio, 2) + ' cum/t' : 'n/a'}</dd></div>
    </div>
    <div class="workings"><b>How the tonnage was derived</b>
      Recoverable = legally available area (${nf(l.available_ha, 2)} ha) × net workable
      seam (${nf(r.net_thickness_m, 2)} m) × assumed in-situ density
      ${r.density_assumed} t/m³ × ${r.recovery_factor} recovery for
      ${esc(m.method.toLowerCase())} working. Density is <b>assumed, not measured on
      core</b>. ${l.forest_conditional_ha > 0.01
        ? `This figure counts ${nf(l.forest_conditional_ha, 2)} ha of forest land as available, which it is only if a Stage-II diversion is granted.`
        : ''}
    </div>
  </section>

  <section>
    <h3>Evidence</h3>
    <div class="kv">
      <div><dt>Boreholes in ground</dt><dd>${nf(r.boreholes)}</dd></div>
      <div><dt>Coal-bearing</dt><dd>${nf(r.mineralised_boreholes)}</dd></div>
      <div><dt>Mean nearest-neighbour spacing</dt><dd>${r.mean_spacing_m ? nf(r.mean_spacing_m) + ' m' : '—'}</dd></div>
      <div><dt>Confidence category</dt><dd>${esc(r.confidence)}</dd></div>
    </div>
    <div class="workings"><b>Why the confidence category is what it is</b>
      Spacing is measured between the boreholes actually drilled, not the grid that
      was planned. Drill spacing caps the category regardless of how good the
      individual intercepts are.</div>
  </section>

  <section>
    <h3>Land availability</h3>
    <table><thead><tr><th>Constraint</th><th class="num">Area (ha)</th><th>Effect</th></tr></thead><tbody>
      <tr><td>Gross area assessed</td><td class="num">${nf(l.gross_ha, 2)}</td><td>—</td></tr>
      ${Object.entries(l.constraints || {}).map(([k, v]) => `<tr>
        <td>${esc(LABEL[k] || k)}</td><td class="num">${nf(v, 2)}</td>
        <td class="${k === 'forest' ? '' : 'flag'}">${k === 'forest'
          ? 'Conditional — needs a Stage-II diversion' : 'Excluded outright'}</td></tr>`).join('')}
      <tr><td><b>Legally available</b></td>
        <td class="num"><b>${nf(l.available_ha, 2)}</b></td>
        <td><b>${nf(l.available_pct, 1)}% of gross</b></td></tr>
    </tbody></table>
  </section>

  <section>
    <h3>Reasons for this assessment</h3>
    <ul class="reasons">${a.reasons.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
  </section>

  ${a.boreholes && a.boreholes.length ? `<section>
    <h3>Borehole log summary (${a.boreholes.length})</h3>
    <table><thead><tr><th>Borehole</th><th class="num">Total depth (m)</th>
      <th class="num">Seams</th><th class="num">Net coal (m)</th>
      <th class="num">First seam (m)</th><th class="num">GCV</th></tr></thead><tbody>
      ${a.boreholes.map((b) => `<tr><td>${esc(b.bh_code)}</td>
        <td class="num">${nf(b.total_depth_m, 1)}</td>
        <td class="num">${b.mineralised ? nf(b.seams) : '—'}</td>
        <td class="num">${b.mineralised ? nf(b.net_thickness_m, 2) : 'barren'}</td>
        <td class="num">${b.first_seam_depth_m ? nf(b.first_seam_depth_m, 1) : '—'}</td>
        <td class="num">${b.weighted_quality ? nf(b.weighted_quality) : '—'}</td></tr>`).join('')}
    </tbody></table></section>` : ''}

  <div class="sign"><div>Assessed by</div><div>Reviewed by</div><div>Date</div></div>`

  openDoc(shell({
    title: 'Prospectivity Assessment',
    subject: a.block_code ? `${a.block_code} — ${a.name}` : a.name,
    ref: reference('CW/PA', a.block_code || a.name),
    banner: '<b>Screening estimate, not a resource statement.</b> Reporting under ' +
      'UNFC or JORC requires a competent person, QA/QC on the assays, and density ' +
      'measured on core rather than assumed. This document is produced from ' +
      'synthetic data for demonstration.',
    body,
  }))
}

const LABEL = {
  lease: 'Inside a granted mining lease',
  forest: 'Forest land',
  eco_sensitive: 'Eco-sensitive zone',
  water_body: 'Water body / stream reserve',
  habitation: 'Habitation (with 200 m standoff)',
}

// ---------------------------------------------------------------------------
// Coalfield MIS summary
// ---------------------------------------------------------------------------

export function misReport({ summary, watchlist, stripping, slippage, prospects, volumetrics, changes, docIssues, docCoverage }) {
  const t = summary.totals
  const rev = summary.revenue

  const body = `
  <section>
    <h3>Position at a glance</h3>
    <div class="kv">
      <div><dt>Mines on record</dt><dd>${nf(t.total_mines)}</dd></div>
      <div><dt>Producing</dt><dd>${nf(t.producing_mines)}</dd></div>
      <div><dt>Underground</dt><dd>${nf(t.underground_mines)}</dd></div>
      <div><dt>Rated capacity</dt><dd>${nf(t.rated_mtpa, 2)} MTPA</dd></div>
      <div><dt>Area under lease</dt><dd>${nf(t.total_area_ha)} ha</dd></div>
      <div><dt>Leases expiring in 12 months</dt><dd>${nf(t.expiring_365d)}</dd></div>
      <div><dt>Revenue demanded</dt><dd>${cr(rev.demanded)}</dd></div>
      <div><dt>Collected</dt><dd>${cr(rev.collected)} (${nf(rev.collection_efficiency_pct, 1)}%)</dd></div>
      <div><dt>Outstanding</dt><dd class="flag">${cr(rev.outstanding)}</dd></div>
    </div>
  </section>

  <section>
    <h3>Compliance exceptions</h3>
    <table><thead><tr><th>Exception</th><th class="num">Count</th></tr></thead><tbody>
      <tr><td>Excavation beyond the sanctioned boundary</td><td class="num flag">${nf(t.pits_beyond)}</td></tr>
      <tr><td>Forest worked without a Stage-II diversion</td><td class="num flag">${nf(t.forest_violations)}</td></tr>
      <tr><td>Overburden dumps outside the lease</td><td class="num flag">${nf(t.dumps_outside)}</td></tr>
      <tr><td>Lease boundary conflicts</td><td class="num flag">${nf(t.overlap_conflicts)}</td></tr>
      <tr><td>Protected-area encroachments</td><td class="num flag">${nf(t.protected_encroachments)}</td></tr>
      <tr><td>Subsidence zones over habitation</td><td class="num flag">${nf(t.subsidence_exposures)}</td></tr>
    </tbody></table>
  </section>

  <section>
    <h3>Production by month</h3>
    <table><thead><tr><th>Month</th><th class="num">ROM output (t)</th>
      <th class="num">Overburden (cum)</th><th class="num">Stripping ratio</th>
    </tr></thead><tbody>
      ${summary.production_trend.map((p) => `<tr><td>${dt(p.month)}</td>
        <td class="num">${nf(p.coal_t)}</td><td class="num">${nf(p.ob_cum)}</td>
        <td class="num">${nf(p.stripping_ratio, 2)}</td></tr>`).join('')}
    </tbody></table>
  </section>

  <section>
    <h3>Unauthorised-mining risk watchlist (top ${Math.min(15, watchlist.length)})</h3>
    <table><thead><tr><th>Mine</th><th>District</th><th class="num">Pit beyond</th>
      <th class="num">Undiverted forest</th><th class="num">Dump outside</th>
      <th class="num">Stripping events</th><th class="num">Score</th>
    </tr></thead><tbody>
      ${watchlist.slice(0, 15).map((w) => `<tr><td>${esc(w.mine_code)}</td>
        <td>${esc(w.district)}</td>
        <td class="num">${w.pit_beyond_pct ? nf(w.pit_beyond_pct, 1) + '%' : '—'}</td>
        <td class="num">${Number(w.undiverted_forest_ha) ? nf(w.undiverted_forest_ha, 2) + ' ha' : '—'}</td>
        <td class="num">${Number(w.dump_outside_ha) ? nf(w.dump_outside_ha, 2) + ' ha' : '—'}</td>
        <td class="num">${w.stripping_events || '—'}</td>
        <td class="num flag">${nf(w.risk_score, 1)}</td></tr>`).join('')}
    </tbody></table>
    <div class="workings"><b>How the score is built</b>
      Seven signals, each capped, with weights that are configurable rather than
      learned: excavation beyond boundary (as a percentage of the lease),
      stripping-ratio collapse, undiverted forest, dump outside lease, grade
      slippage, boundary conflict and protected-area encroachment. Every score
      decomposes into the columns above.</div>
  </section>

  <section>
    <h3>Stripping-ratio collapses (${stripping.length})</h3>
    <table><thead><tr><th>Mine</th><th>Month</th><th class="num">Ratio</th>
      <th class="num">Mine median</th><th class="num">Coal reported (t)</th>
      <th class="num">Supported by OB (t)</th><th class="num">Unexplained (t)</th>
    </tr></thead><tbody>
      ${stripping.map((s) => `<tr><td>${esc(s.mine_code)}</td><td>${dt(s.period_start)}</td>
        <td class="num flag">${nf(s.stripping_ratio, 2)}</td>
        <td class="num">${nf(s.median_ratio, 2)}</td>
        <td class="num">${nf(s.rom_tonne)}</td>
        <td class="num">${nf(s.implied_output_t)}</td>
        <td class="num flag">${nf(s.unexplained_output_t)}</td></tr>`).join('')}
    </tbody></table>
  </section>

  ${changes && changes.length ? `<section>
    <h3>New excavation detected from imagery (${changes.length})</h3>
    <table><thead><tr><th>Mine</th><th>District</th><th>Window</th>
      <th class="num">Changed (ha)</th><th class="num">Outside (ha)</th>
      <th class="num">%</th><th>Method</th></tr></thead><tbody>
      ${changes.map((c) => `<tr><td>${esc(c.mine_code)}</td><td>${esc(c.district)}</td>
        <td>${dt(c.from_date)} to ${dt(c.to_date)}</td>
        <td class="num">${nf(c.change_ha, 2)}</td>
        <td class="num flag">${nf(c.outside_boundary_ha, 2)}</td>
        <td class="num flag">${c.pct_outside}</td>
        <td>${esc(c.index_used)} &lt; ${c.threshold}, shift ${c.scene_shift}</td></tr>`).join('')}
    </tbody></table>
    <div class="workings"><b>How the imagery finding is made</b>
      Two dates of a vegetation index are differenced. The scene-wide median
      difference is removed first, because scenes months apart differ
      everywhere and that seasonal offset is usually larger than the change
      being looked for. What remains below the threshold is new bare ground;
      it is vectorised and intersected with the sanctioned boundary. No model
      is involved, so the threshold and the correction can both be disputed.</div>
  </section>` : ''}

  ${volumetrics && volumetrics.length ? `<section>
    <h3>Volumetric reconciliation — void exceeding the returns (${volumetrics.length})</h3>
    <table><thead><tr><th>Mine</th><th>District</th><th>Survey</th>
      <th class="num">Surveyed (Mcum)</th><th class="num">Accounted (Mcum)</th>
      <th class="num">Unaccounted</th><th class="num">Ratio</th>
    </tr></thead><tbody>
      ${volumetrics.map((v) => `<tr><td>${esc(v.mine_code)}</td><td>${esc(v.district)}</td>
        <td>${dt(v.survey_date)}</td>
        <td class="num">${nf(v.surveyed_mcum, 2)}</td>
        <td class="num">${nf(v.accounted_mcum, 2)}</td>
        <td class="num flag">${nf(v.unaccounted_mcum, 2)}</td>
        <td class="num flag">${v.ratio_surveyed_to_accounted}</td></tr>`).join('')}
    </tbody></table>
    <div class="workings"><b>An independent line of evidence</b>
      The stripping-ratio check tests the monthly returns for internal
      consistency. This one tests them against a survey nobody in the mine
      office controls. A mine appearing on both lists is being told about by
      two sources that cannot have been coordinated.</div>
  </section>` : ''}

  <section>
    <h3>Grade slippage (top ${Math.min(15, slippage.length)} of ${slippage.length})</h3>
    <table><thead><tr><th>Mine</th><th>Sampled</th><th>Declared</th>
      <th class="num">Assayed GCV</th><th>Assayed grade</th>
      <th class="num">Price gap (₹/t)</th><th class="num">Royalty short (₹/t)</th>
    </tr></thead><tbody>
      ${slippage.slice(0, 15).map((s) => `<tr><td>${esc(s.mine_code)}</td>
        <td>${dt(s.sampled_on)}</td><td>${esc(s.declared_grade)}</td>
        <td class="num">${nf(s.assayed_value)}</td><td>${esc(s.analysed_grade)}</td>
        <td class="num">${nf(s.price_gap_per_t, 2)}</td>
        <td class="num flag">${nf(s.royalty_short_per_t, 2)}</td></tr>`).join('')}
    </tbody></table>
    <div class="workings"><b>Why this is arithmetic, not inference</b>
      Royalty is charged ad valorem on the notified price of the <i>declared</i>
      grade band. Where third-party analysis places the coal in a higher band, the
      shortfall per tonne is the price difference multiplied by the royalty rate.
      No model is involved.</div>
  </section>

  ${prospects && prospects.length ? `<section>
    <h3>Prospect blocks (${prospects.length})</h3>
    <table><thead><tr><th>Block</th><th>Verdict</th><th>Method</th>
      <th>Confidence</th><th class="num">Recoverable (Mt)</th>
      <th class="num">Available</th></tr></thead><tbody>
      ${prospects.map((p) => `<tr><td>${esc(p.block_code)}</td><td>${esc(p.verdict)}</td>
        <td>${esc(p.method.method)}</td><td>${esc(p.resource.confidence)}</td>
        <td class="num">${p.resource.recoverable_mt === null ? '—' : nf(p.resource.recoverable_mt, 2)}</td>
        <td class="num">${nf(p.land.available_pct, 1)}%</td></tr>`).join('')}
    </tbody></table></section>` : ''}

  ${docIssues && docIssues.length ? `<section>
    <h3>Documents contradicting the master record (${docIssues.length})</h3>
    <table><thead><tr><th>Mine</th><th>Document</th><th>Field</th>
      <th class="num">Document states</th><th class="num">Master holds</th>
      <th class="num">Difference</th></tr></thead><tbody>
      ${docIssues.map((d) => `<tr><td>${esc(d.mine_code)}</td><td>${esc(d.category)}</td>
        <td>${esc(d.label)}</td><td class="num">${nf(d.document_value, 2)}</td>
        <td class="num">${nf(d.master_value, 2)}</td>
        <td class="num flag">${nf(d.difference_pct, 1)}%</td></tr>`).join('')}
    </tbody></table>
    ${docCoverage ? `<div class="workings"><b>Coverage of this check</b>
      Fields were read from the ${nf(docCoverage.pages_searchable)} pages that
      carry text, out of ${nf(docCoverage.pages_total)} in the repository.
      ${nf(docCoverage.pages_awaiting_ocr)} pages have not been through OCR and
      could not be checked at all — this list is a floor, not a total.</div>` : ''}
  </section>` : ''}

  <div class="sign"><div>Prepared by</div><div>Approved by</div><div>Date</div></div>`

  openDoc(shell({
    title: 'Mineral Sector MIS Summary',
    subject: 'Three states — all mines',
    ref: reference('CW/MIS', 'coalfield'),
    banner: NOT_A_NOTICE,
    body,
  }))
}


// ---------------------------------------------------------------------------
// Show-cause draft
//
// The last mile. A monitoring platform that stops at "this mine is flagged"
// leaves an officer with nothing to serve and nothing to defend when asked how
// the figure was reached — which is why, on the public record, roughly half of
// India's mining surveillance triggers sit unactioned.
//
// Every number here comes from the detector that produced the finding. None is
// recomputed for the document, because a notice that restates a figure in its
// own way invites an argument about which version is right.
// ---------------------------------------------------------------------------
export function showCauseNotice(doc) {
  const a = doc.addressee || {}
  const esc = (v) => String(v ?? '—')
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

  const provisions = (doc.provisions || []).map((p) => `
    <div class="prov">
      <div class="provhead">${esc(p.instrument)} — <b>${esc(p.provision)}</b>${
        p.needs_confirmation
          ? ' <span class="confirm">rule number to be confirmed against the '
            + 'current amendment</span>'
          : ''}</div>
      <div class="provtext">${esc(p.text)}</div>
    </div>`).join('')

  const evidence = (doc.evidence || []).map((e) => `
    <tr><td>${esc(e.label)}</td>
        <td class="num"><b>${esc(e.value)}</b> ${esc(e.unit)}</td></tr>`).join('')

  const caveats = (doc.caveats || [])
    .map((c) => `<li>${esc(c)}</li>`).join('')

  openDoc(shell({
    title: 'Show-cause draft',
    subject: esc(doc.title),
    ref: esc(doc.reference),
    banner: NOT_A_NOTICE,
    body: `
      <style>
        .prov { margin: 0 0 10px; padding: 8px 11px; background: #f8fafc;
                border-radius: 5px; }
        .provhead { font-size: 12.5px; }
        .provtext { font-size: 12px; color: #475569; margin-top: 3px;
                    font-style: italic; }
        .confirm { color: #b45309; font-weight: 600; font-style: normal;
                   font-size: 11px; }
        .addr td { padding: 2px 0; font-size: 13px; }
        .addr td:first-child { color: #64748b; padding-right: 18px;
                               white-space: nowrap; }
        ul.caveat { font-size: 11.5px; color: #7c2d12; line-height: 1.55; }
        .direction { padding: 11px 13px; background: #fffbeb;
                     border-radius: 5px; font-size: 13px; line-height: 1.6; }
      </style>

      <h3>To</h3>
      <table class="addr">
        <tr><td>Operator</td><td><b>${esc(a.operator)}</b></td></tr>
        <tr><td>Mine</td><td>${esc(a.mine_name)} (${esc(a.mine_code)})</td></tr>
        <tr><td>Mineral</td><td>${esc(a.mineral)}</td></tr>
        <tr><td>Location</td><td>${esc(a.village)}, ${esc(a.district)},
            ${esc(a.state)}</td></tr>
        <tr><td>Sanctioned lease</td><td>${esc(a.lease_area_ha)} ha</td></tr>
      </table>

      <h3>Provisions relied upon</h3>
      ${provisions}

      <h3>Findings, and the arithmetic behind them</h3>
      <table class="tbl">
        <thead><tr><th>Measure</th><th class="num">Value</th></tr></thead>
        <tbody>${evidence}</tbody>
      </table>

      ${doc.terrain_uncertainty ? `
      <h3>Uncertainty on the surveyed void</h3>
      <div class="prov">
        The void is measured between the surveyed floor and a horizontal datum
        at the recorded surface RL. Real ground is not horizontal. Terrain
        relief across a one-kilometre footprint in
        <b>${esc(doc.terrain_uncertainty.district || 'this district')}</b>
        is <b>${esc(doc.terrain_uncertainty.relief_m)} m</b>, which bounds the
        figure above at roughly
        <b>&plusmn;${esc(doc.terrain_uncertainty.uncertainty_pct)}%</b>.
        <div class="provtext">${esc(doc.terrain_uncertainty.basis)}</div>
      </div>` : ''}

      <h3>Direction</h3>
      <div class="direction">
        ${doc.inspection_first
          ? 'Ground verification is to be carried out before this draft is '
            + 'issued. Subject to that verification, the '
          : 'The '}operator is called upon to show cause, within
        <b>${esc(doc.response_days)} days</b> of service, ${esc(doc.must_show)}.
        <br><br>
        Failing which, action may be initiated under the provisions cited
        above, including recovery under Section 21(5) of the
        ${esc('Mines and Minerals (Development and Regulation) Act, 1957')}
        where applicable.
      </div>

      <h3>Before this is issued</h3>
      <ul class="caveat">${caveats}</ul>

      <p class="meta">Reference ${esc(doc.reference)} · drawn ${esc(doc.dated)}
         · issuing authority: ${esc(doc.authority)}</p>
    `,
  }))
}
