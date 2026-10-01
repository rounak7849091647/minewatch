const BASE = '/api/v1'

async function get(path, params) {
  const url = new URL(BASE + path, window.location.origin)
  if (params) {
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v)
    })
  }
  const res = await fetch(url)
  if (!res.ok) throw new Error(`${res.status} ${res.statusText} — ${url.pathname}`)
  return res.json()
}

export const api = {
  health:        ()            => get('/health'),
  districts:     ()            => get('/ref/districts'),
  minerals:      ()            => get('/ref/minerals'),
  roles:         ()            => get('/ref/roles'),

  leases:        (p)           => get('/leases', p),
  suggest:       (q)           => get('/leases/suggest', { q }),
  leaseDetail:   (id)          => get(`/leases/${id}`),

  leaseLayer:    (p)           => get('/spatial/leases.geojson', p),
  referenceLayer:(t)           => get(`/spatial/reference/${t}.geojson`),
  boundaryVersions: (id)       => get(`/spatial/boundary-versions/${id}.geojson`),

  buffer:        (id, d)       => get('/spatial/analysis/buffer', { lease_id: id, distance_m: d }),
  overlaps:      ()            => get('/spatial/analysis/overlap'),
  overlapLayer:  ()            => get('/spatial/analysis/overlap.geojson'),
  proximity:     (only)        => get('/spatial/analysis/proximity', { only_encroaching: only }),

  summary:       ()            => get('/mis/summary'),
  anomalies:     (t)           => get('/analytics/anomalies', { threshold: t }),
  watchlist:     ()            => get('/analytics/risk-watchlist'),
  expiring:      (d)           => get('/analytics/expiring', { days: d }),
}

export const fmtNum = (n, d = 0) =>
  n === null || n === undefined ? '—'
    : Number(n).toLocaleString('en-IN', { minimumFractionDigits: d, maximumFractionDigits: d })

// Indian numbering for currency — lakh / crore, because that is how the
// Department reads revenue figures.
export const fmtCurrency = (n) => {
  if (n === null || n === undefined) return '—'
  const v = Number(n)
  if (Math.abs(v) >= 1e7) return `₹${(v / 1e7).toFixed(2)} Cr`
  if (Math.abs(v) >= 1e5) return `₹${(v / 1e5).toFixed(2)} L`
  return `₹${fmtNum(v)}`
}

export const fmtDate = (s) =>
  s ? new Date(s).toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }) : '—'
