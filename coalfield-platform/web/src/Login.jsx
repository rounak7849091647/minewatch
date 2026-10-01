/**
 * The sign-in screen, and the only thing rendered before there is a token.
 *
 * It is a gate, not a decoration: without a token every /api/v1 call is
 * refused at the gateway, so rendering the map first would draw an empty
 * coalfield and blame the data.
 */
import { useEffect, useState } from 'react'
import { login, restore, isAuthenticated } from './auth'

export default function Login({ onReady }) {
  const [state, setState] = useState('checking')
  const [error, setError] = useState(null)

  useEffect(() => {
    let live = true
    restore().then((r) => {
      if (!live) return
      if (r.error) setError(r.error)
      if (isAuthenticated()) { onReady() } else { setState('ready') }
    }).catch((e) => live && (setError(String(e.message || e)), setState('ready')))
    return () => { live = false }
  }, [onReady])

  if (state === 'checking' && !error) {
    return <div className="login"><div className="login-card"><p>Checking your session…</p></div></div>
  }

  return (
    <div className="login">
      <div className="login-card">
        <h1>MineWatch</h1>
        <p className="tagline">Mineral monitoring &amp; decision support</p>
        {error && <p className="login-error">Sign-in failed: {error}</p>}
        <p>
          Your district, and whether you may see subsidence and eco-sensitive
          layers, come from your departmental account — not from a setting in
          this browser.
        </p>
        <button className="primary" onClick={login}>Sign in</button>
        <p className="hint">
          Prototype accounts: <code>field.officer</code>, <code>area.officer</code>,{' '}
          <code>executive</code>.
        </p>
      </div>
    </div>
  )
}
