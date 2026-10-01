import React, { useCallback, useEffect, useState } from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import Login from './Login'
import { isAuthenticated, onChange } from './auth'
import 'ol/ol.css'
import './styles.css'

// The gate. App is not mounted until the portal knows whether a token is
// needed, because every call it makes on mount would be refused and the
// officer would be looking at an empty map with no explanation.
//
// WHY IT ASKS THE SERVER FIRST. There are two ways this portal runs:
//
//   * the full stack, where Kong refuses any request without a token and
//     /api/v1/health reports "auth": "keycloak" -- so sign in;
//   * the preview server (one Python process, no Keycloak, no gateway), which
//     reports "auth": "disabled" and serves everything -- so a login screen
//     would be a locked door with nobody behind it.
//
// Health is open in both, so one request decides it. If the probe fails the
// portal asks for a login: refusing to render is the safe direction when the
// server's position is unknown.
function Root() {
  const [mode, setMode] = useState(isAuthenticated() ? 'authed' : 'checking')
  const ready = useCallback(() => setMode('authed'), [])

  useEffect(() => onChange(() => {
    if (isAuthenticated()) setMode('authed')
  }), [])

  useEffect(() => {
    if (mode !== 'checking') return
    let live = true
    fetch('/api/v1/health')
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((h) => live && setMode(h.auth === 'disabled' ? 'open' : 'login'))
      .catch(() => live && setMode('login'))
    return () => { live = false }
  }, [mode])

  if (mode === 'checking') {
    return (
      <div className="login">
        <div className="login-card"><p>Starting MineWatch…</p></div>
      </div>
    )
  }
  if (mode === 'open' || mode === 'authed') return <App />
  return <Login onReady={ready} />
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <Root />
  </React.StrictMode>
)
