import { useEffect, useMemo, useRef, useState } from 'react'

/**
 * Street-level 360 viewer.
 *
 * WHAT IT SHOWS. Equirectangular panoramas from data/panoramas/, pinned on the
 * map where they were taken. Rendered by Pannellum (MIT,
 * github.com/mpetroff/pannellum) -- an open-source viewer, not a street-view
 * service. There is no API key and nothing is fetched from anyone else: the
 * pictures come from this platform's own server, so the viewer works on the
 * same network with the internet unplugged.
 *
 * WHY OUR OWN PICTURES. Street-level imagery of places somebody else
 * photographed only ever arrives through that somebody's service, and taking
 * it without their API is scraping. A panorama shot at an inspection, with its
 * position and date on record, is also the better exhibit: it can be put in
 * front of an operator, where a stranger's photograph of unknown date cannot.
 *
 * THE COMPASS IS REAL. Pannellum's northOffset is the bearing of the centre of
 * the image, which is exactly what the manifest's heading_deg records. When a
 * camera did not record a heading the compass is switched off rather than
 * drawn pointing at an assumed north -- a confidently wrong "N" on a picture
 * of a boundary is the kind of detail an operator's counsel would enjoy.
 *
 * Pannellum is loaded on first use. It is only needed by people who open a
 * panorama, so nobody else downloads it.
 */

let loading = null
function loadPannellum() {
  if (window.pannellum) return Promise.resolve(window.pannellum)
  if (!loading) {
    loading = Promise.all([
      import('pannellum/build/pannellum.js'),
      import('pannellum/build/pannellum.css'),
    ]).then(() => {
      if (!window.pannellum) throw new Error('viewer did not initialise')
      return window.pannellum
    }).catch((e) => { loading = null; throw e })
  }
  return loading
}

/** Great-circle distance in metres, for ordering the nearby panoramas. */
function metres(a, b) {
  const R = 6371008.8
  const r = Math.PI / 180
  const dLat = (b.lat - a.lat) * r
  const dLon = (b.lon - a.lon) * r
  const h = Math.sin(dLat / 2) ** 2
    + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLon / 2) ** 2
  return 2 * R * Math.asin(Math.sqrt(h))
}

function fmtDistance(m) {
  return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1)} km`
}

export default function StreetView({ panorama, all = [], onOpen, onClose, onShowOnMap }) {
  const holder = useRef(null)
  const viewer = useRef(null)
  const [error, setError] = useState('')
  const [ready, setReady] = useState(false)

  // Nearest other panoramas first, so "next" walks the ground rather than the
  // alphabet.
  const nearby = useMemo(() => all
    .filter((p) => p.id !== panorama.id)
    .map((p) => ({ p, d: metres(panorama, p) }))
    .sort((x, y) => x.d - y.d)
    .slice(0, 5), [all, panorama])

  useEffect(() => {
    let cancelled = false
    setError('')
    setReady(false)
    loadPannellum().then((pannellum) => {
      if (cancelled || !holder.current) return
      const hasHeading = typeof panorama.heading_deg === 'number'
      viewer.current = pannellum.viewer(holder.current, {
        type: 'equirectangular',
        panorama: panorama.url,
        autoLoad: true,
        showControls: true,
        showFullscreenCtrl: true,
        compass: hasHeading,
        northOffset: hasHeading ? panorama.heading_deg : 0,
        hfov: 100,
        minHfov: 40,
        yaw: 0,
        pitch: -8,
        // Pannellum's own "loading"/error strings; the defaults mention a
        // mouse, which is wrong on the tablets field staff carry.
        strings: {
          loadingLabel: 'Loading panorama…',
          genericWebGLError: 'This device cannot display 360 panoramas (WebGL is unavailable).',
        },
      })
      viewer.current.on('load', () => !cancelled && setReady(true))
      viewer.current.on('error', (msg) => !cancelled && setError(String(msg || 'could not load')))
    }).catch((e) => !cancelled && setError(`Viewer failed to load: ${e.message}`))

    return () => {
      cancelled = true
      if (viewer.current) {
        try { viewer.current.destroy() } catch { /* already gone */ }
        viewer.current = null
      }
    }
  }, [panorama])

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const title = [panorama.mine_code, panorama.caption].filter(Boolean).join(' · ')

  return (
    <div className="sv" role="dialog" aria-modal="true" aria-label={`360 panorama: ${title}`}>
      <div className="sv-head">
        <div className="sv-title">
          <strong>{panorama.mine_code || 'Panorama'}</strong>
          <span>{panorama.caption}</span>
        </div>
        <button className="sv-close" onClick={onClose} aria-label="Close panorama">×</button>
      </div>

      {panorama.synthetic && (
        <div className="sv-synthetic" role="note">
          Synthetic demonstration picture, drawn by software. It is not a
          photograph and shows nothing about real ground.
        </div>
      )}

      <div className="sv-stage">
        <div ref={holder} className="sv-viewer" />
        {!ready && !error && <div className="sv-status">Loading panorama…</div>}
        {error && <div className="sv-status sv-error">{error}</div>}
      </div>

      <dl className="sv-meta">
        <div><dt>Position</dt><dd>{panorama.lat.toFixed(5)}, {panorama.lon.toFixed(5)}</dd></div>
        <div>
          <dt>Facing</dt>
          <dd>{typeof panorama.heading_deg === 'number'
            ? `${panorama.heading_deg}° at the centre of the picture`
            : 'not recorded by the camera, so no compass is shown'}</dd>
        </div>
        <div><dt>Captured</dt><dd>{panorama.captured || 'unknown'}{panorama.captured_by ? ` · ${panorama.captured_by}` : ''}</dd></div>
        <div><dt>Source</dt><dd>{panorama.source || '—'}</dd></div>
      </dl>

      <div className="sv-actions">
        {onShowOnMap && (
          <button className="tool" onClick={() => onShowOnMap(panorama)}>Show on map</button>
        )}
      </div>

      {nearby.length > 0 && (
        <div className="sv-nearby">
          <h4>Nearby panoramas</h4>
          <ul>
            {nearby.map(({ p, d }) => (
              <li key={p.id}>
                <button onClick={() => onOpen(p)}>
                  <span>{p.mine_code || p.id}</span>
                  <em>{fmtDistance(d)}{p.synthetic ? ' · synthetic' : ''}</em>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <p className="sv-credit">
        Viewer: Pannellum (MIT). Pictures are served by this platform; nothing
        is requested from a street-view service.
      </p>
    </div>
  )
}
