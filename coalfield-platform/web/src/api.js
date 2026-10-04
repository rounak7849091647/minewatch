/**
 * API client. One backend: the live service over /api/v1.
 *
 * There used to be a second one. A serverless build read precomputed JSON
 * files, because Cloudflare Pages cannot run PostGIS -- Workers are V8
 * isolates with no PostgreSQL and no spatial extension anywhere. Keeping two
 * clients in step turned out to be the most reliable source of defects in this
 * project: the same request went through different code depending on a build
 * flag, each path was internally consistent, and the two disagreed. The scan
 * in particular existed twice, once here in JavaScript and once in Python, and
 * they drifted on which mineral to score against.
 *
 * The static path is gone. Every call goes to the server, which computes it
 * once.
 */

import { token } from './auth'

const BASE = '/api/v1'

async function get(path, params) {
  const url = new URL(BASE + path, window.location.origin)
  if (params) {
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v)
    })
  }
  // Every call carries the officer's token. /api/ is proxied to the gateway,
  // which refuses anything without one -- and the API sets the token's
  // jurisdiction claims on the database connection, so what comes back is
  // already only what this officer may see. There is no client-side filtering
  // left to forget.
  const t = token()
  const res = await fetch(url, t ? { headers: { Authorization: `Bearer ${t}` } } : undefined)
  if (res.status === 401) {
    // Distinguishable from a network failure on purpose: a blank map with
    // "0 mines" is what an expired session used to look like.
    throw new Error(`401 — your session has expired; sign in again (${url.pathname})`)
  }
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} — ${url.pathname}`)
  return res.json()
}

/**
 * The write side. Kept separate from get() because the failure it has to
 * handle is different: a refused case transition comes back as a 400 whose
 * body says WHY in the officer's own terms -- "a case that is closed cannot go
 * to assigned" -- and throwing a bare "400 Bad Request" would discard the one
 * thing worth showing them.
 */
async function post(path, body) {
  const t = token()
  const res = await fetch(new URL(BASE + path, window.location.origin), {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(t ? { Authorization: `Bearer ${t}` } : {}),
    },
    body: JSON.stringify(body ?? {}),
  })
  let payload = null
  try { payload = await res.json() } catch { /* a 500 may not carry JSON */ }
  if (res.status === 401) {
    throw new Error('401 — your session has expired; sign in again')
  }
  if (!res.ok) {
    throw new Error((payload && payload.detail) || `${res.status} ${res.statusText}`)
  }
  return payload
}

/**
 * An upload. Separate again, because the body is multipart and the browser
 * must set Content-Type itself: naming it here omits the boundary parameter,
 * and the server then rejects a body it cannot split. Let fetch build it.
 */
async function postFile(path, file, fields) {
  const form = new FormData()
  Object.entries(fields || {}).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') form.append(k, v)
  })
  form.append('file', file)
  const t = token()
  const res = await fetch(new URL(BASE + path, window.location.origin), {
    method: 'POST',
    headers: t ? { Authorization: `Bearer ${t}` } : {},
    body: form,
  })
  let payload = null
  try { payload = await res.json() } catch { /* a 413 from nginx is HTML */ }
  if (res.status === 401) throw new Error('401 — your session has expired; sign in again')
  if (res.status === 413 && !payload) {
    throw new Error('the file is larger than the gateway will accept')
  }
  if (!res.ok) throw new Error((payload && payload.detail) || `${res.status} ${res.statusText}`)
  return payload
}

export const api = {
  health:        ()      => get('/health'),
  states:        ()      => get('/ref/states'),
  minerals:      ()      => get('/ref/minerals'),
  districts:     ()      => get('/ref/districts'),
  areas:         ()      => get('/ref/areas'),
  grades:        ()      => get('/ref/grades'),
  companies:     ()      => get('/ref/companies'),
  roles:         ()      => get('/ref/roles'),

  mines:         (p)     => get('/mines', p),
  suggest:       (q)     => get('/mines/suggest', { q }),
  mineDetail:    (id)    => get(`/mines/${id}`),

  mineLayer:       (p)   => get('/spatial/mines.geojson', p),
  referenceLayer:  (t)   => get(`/spatial/reference/${t}.geojson`),
  pitLayer:        ()    => get('/spatial/pits.geojson'),
  dumpLayer:       ()    => get('/spatial/dumps.geojson'),
  subsidenceLayer: ()    => get('/spatial/subsidence.geojson'),
  seamLayer:       (id)  => get('/spatial/seams.geojson', { mine_id: id }),
  boundaryVersions:(id)  => get(`/spatial/boundary-versions/${id}.geojson`),

  buffer:          (id, d) => get('/spatial/analysis/buffer', { mine_id: id, distance_m: d }),
  overlaps:        ()    => get('/spatial/analysis/overlap'),
  overlapLayer:    ()    => get('/spatial/analysis/overlap.geojson'),
  proximity:       (o)   => get('/spatial/analysis/proximity', { only_encroaching: o }),
  dumpOutside:     ()    => get('/spatial/analysis/dump-outside'),
  dumpOutsideLayer:()    => get('/spatial/analysis/dump-outside.geojson'),
  pitBeyond:       ()    => get('/spatial/analysis/pit-beyond'),
  pitBeyondLayer:  ()    => get('/spatial/analysis/pit-beyond.geojson'),
  forestViolation: ()    => get('/spatial/analysis/forest-violation'),
  forestViolationLayer: () => get('/spatial/analysis/forest-violation.geojson'),
  subsidenceExposure:   () => get('/spatial/analysis/subsidence-exposure'),

  blockLayer:    ()      => get('/exploration/blocks.geojson'),
  boreholeLayer: (b)     => get('/exploration/boreholes.geojson', { block_id: b }),
  prospectivity: ()      => get('/exploration/prospectivity'),
  blockAssess:   (id)    => get(`/exploration/blocks/${id}`),
  scan:          (lon, lat, radius) =>
    get('/exploration/assess', { lon, lat, radius_m: radius }),
  sweep:         (districtId, cellKm) =>
    get('/exploration/sweep', { district_id: districtId, cell_km: cellKm }),

  summary:      ()   => get('/mis/summary'),
  prodAnomalies:(t)  => get('/analytics/production-anomalies', { threshold: t }),
  strippingAnomalies: () => get('/analytics/stripping-anomalies'),
  gradeSlippage:()   => get('/analytics/grade-slippage'),
  watchlist:    ()   => get('/analytics/risk-watchlist'),
  reconciliation: () => get('/analytics/despatch-reconciliation'),
  volumetrics:  ()   => get('/analytics/volumetrics'),
  pitExpansion: ()   => get('/analytics/pit-expansion'),
  pitVolumetry: ()   => get('/analytics/pit-volumetry'),
  pitHistory:   (id) => get(`/mines/${id}/pit-history`),
  changeAlerts: ()   => get('/analytics/change-alerts'),
  realChange:   ()   => get('/analytics/real-change'),
  noticeGrounds: ()  => get('/notices/grounds'),
  worklist: (params) => get('/worklist', params),
  realSites: ()      => get('/real-sites'),
  watchStatus: ()    => get('/watch/status'),
  localImagery: ()   => get('/imagery/local'),
  watchPoll: ()      => get('/watch/poll'),
  realSitesLayer: () => get('/spatial/real-sites.geojson'),
  panoramaLayer: ()  => get('/streetview/panoramas.geojson'),
  importedReport: () => get('/imported/report'),
  importedLayer: ()  => get('/spatial/imported.geojson'),
  notice: (ground, mineId) => get(`/notices/${ground}/${mineId}`),
  realChangeLayer: () => get('/spatial/real-change.geojson'),
  docSearch:    (q)  => get('/documents/search', { q }),
  docDiscrepancies: () => get('/documents/discrepancies'),
  docCoverage:  ()   => get('/documents/coverage'),
  changeLayer:  ()   => get('/spatial/change.geojson'),
  changeOutsideLayer: () => get('/spatial/change-outside.geojson'),
  expiring:     (d)  => get('/analytics/expiring', { days: d }),
  clearanceExpiry: (d) => get('/analytics/clearance-expiry', { days: d }),

  cases:        (p)  => get('/enforcement/cases', p),
  reviewQueue:  (p)  => get('/enforcement/review-queue', p),
  storageStatus: ()  => get('/storage/status'),
  calibration:  ()   => get('/detector/calibration'),
  caseDetail:   (id) => get(`/enforcement/cases/${encodeURIComponent(id)}`),
  caseTransitions: () => get('/enforcement/transitions'),
  auditVerify:  ()   => get('/enforcement/audit/verify'),
  documents:      (p) => get('/documents', p),
  documentReviews:(id) => get(`/documents/${id}/reviews`),
  decideDocument: (id, b) => post(`/documents/${id}/decision`, b),
  fileDespatch:   (b) => post('/despatch', b),
  supplementDemands: (b) => post('/revenue/demands/supplement', b),

  exportDatasets: () => get('/export/datasets'),
  // A download, not a fetch: the browser saves the file and the Authorization
  // header has to ride on an XHR, so this returns a blob the caller anchors.
  exportFile: async (dataset, fmt) => {
    const t = token()
    const res = await fetch(new URL(`${BASE}/export/${dataset}.${fmt}`,
                                    window.location.origin),
      t ? { headers: { Authorization: `Bearer ${t}` } } : undefined)
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`
      try { detail = (await res.json()).detail || detail } catch { /* not JSON */ }
      throw new Error(detail)
    }
    return { blob: await res.blob(), filename: `minewatch-${dataset}.${fmt}` }
  },

  // The write side of the register.
  uploadDocument: (file, fields) => postFile('/documents', file, fields),
  fileReturns:    (b) => post('/production', b),
  bulkReturns:    (file) => postFile('/production/bulk', file),
  demands:        (p) => get('/revenue/demands', p),
  generateDemands:(b) => post('/revenue/demands/generate', b),
  recordPayment:  (b) => post('/revenue/payments', b),

  openCase:     (b)  => post('/enforcement/cases', b),
  advanceCase:  (id, b) =>
    post(`/enforcement/cases/${encodeURIComponent(id)}/events`, b),
}

export const fmtNum = (n, d = 0) =>
  n === null || n === undefined ? '—'
    : Number(n).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d })

// Indian numbering for currency — lakh / crore, because that is how revenue
// figures are read and reported here.
export const fmtCurrency = (n) => {
  if (n === null || n === undefined) return '—'
  const v = Number(n)
  if (Math.abs(v) >= 1e7) return `₹${(v / 1e7).toFixed(2)} Cr`
  if (Math.abs(v) >= 1e5) return `₹${(v / 1e5).toFixed(2)} L`
  return `₹${fmtNum(v)}`
}

// Coal moves in millions of tonnes; raw tonne figures are unreadable at a glance.
export const fmtTonnes = (n) => {
  if (n === null || n === undefined) return '—'
  const v = Number(n)
  if (Math.abs(v) >= 1e6) return `${(v / 1e6).toFixed(2)} Mt`
  if (Math.abs(v) >= 1e3) return `${(v / 1e3).toFixed(1)} kt`
  return `${fmtNum(v)} t`
}

export const fmtDate = (s) =>
  s ? new Date(s).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : '—'
