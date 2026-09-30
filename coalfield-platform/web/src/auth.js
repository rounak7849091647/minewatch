/**
 * Login, against Keycloak, with no library.
 *
 * WHY BY HAND. keycloak-js would do this, and it would also pull a dependency
 * whose job is 120 lines of standard OAuth. Authorization Code with PKCE is
 * the whole flow: send a hashed secret up with the redirect, send the secret
 * itself up with the code, and the code is useless to anyone who intercepts
 * it. That is all of it.
 *
 * WHERE THE TOKEN LIVES. In memory, plus a refresh token in sessionStorage so
 * a page reload does not bounce the officer back through Keycloak.
 * localStorage would survive the browser closing, which for an enforcement
 * console on a shared district-office machine is the wrong default;
 * sessionStorage dies with the tab. An access token lives 5 minutes
 * (accessTokenLifespan in the realm), and refresh() runs a minute ahead of
 * expiry rather than on a 401, so a long-running map session does not blink.
 */

const ISSUER = (import.meta.env?.VITE_OIDC_ISSUER
  || 'http://localhost:8081/realms/minewatch').replace(/\/$/, '')
const CLIENT_ID = import.meta.env?.VITE_OIDC_CLIENT || 'minewatch-portal'
const AUTH_URL = `${ISSUER}/protocol/openid-connect/auth`
const TOKEN_URL = `${ISSUER}/protocol/openid-connect/token`
const LOGOUT_URL = `${ISSUER}/protocol/openid-connect/logout`

const VERIFIER_KEY = 'mw.pkce.verifier'
const REFRESH_KEY = 'mw.refresh'

let accessToken = null
let expiresAt = 0
let refreshTimer = null
const listeners = new Set()

function random(bytes = 48) {
  const a = new Uint8Array(bytes)
  crypto.getRandomValues(a)
  return base64url(a)
}

function base64url(bytes) {
  let s = ''
  new Uint8Array(bytes).forEach(b => { s += String.fromCharCode(b) })
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

async function challenge(verifier) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))
  return base64url(digest)
}

/** Claims out of the token, for display. Never for a decision the server makes. */
export function claims() {
  if (!accessToken) return null
  try {
    const p = accessToken.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')
    return JSON.parse(atob(p + '='.repeat((4 - p.length % 4) % 4)))
  } catch { return null }
}

export function token() { return accessToken }
export function isAuthenticated() { return Boolean(accessToken) }

export function onChange(fn) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}
function announce() { listeners.forEach(fn => fn()) }

export async function login() {
  const verifier = random()
  sessionStorage.setItem(VERIFIER_KEY, verifier)
  const params = new URLSearchParams({
    client_id: CLIENT_ID,
    response_type: 'code',
    scope: 'openid profile',
    redirect_uri: redirectUri(),
    code_challenge: await challenge(verifier),
    code_challenge_method: 'S256',
  })
  window.location.assign(`${AUTH_URL}?${params}`)
}

function redirectUri() {
  return window.location.origin + window.location.pathname
}

function store(payload) {
  accessToken = payload.access_token
  expiresAt = Date.now() + (payload.expires_in || 300) * 1000
  if (payload.refresh_token) sessionStorage.setItem(REFRESH_KEY, payload.refresh_token)
  clearTimeout(refreshTimer)
  // A minute before expiry, not on a 401: a refresh that happens after the
  // failure has already blanked a layer is a refresh the officer sees.
  refreshTimer = setTimeout(refresh, Math.max(5000, (payload.expires_in - 60) * 1000))
  announce()
}

async function post(body) {
  const res = await fetch(TOKEN_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams(body),
  })
  if (!res.ok) throw new Error(`${res.status} from Keycloak`)
  return res.json()
}

async function refresh() {
  const rt = sessionStorage.getItem(REFRESH_KEY)
  if (!rt) return signOutLocal()
  try {
    store(await post({
      client_id: CLIENT_ID, grant_type: 'refresh_token', refresh_token: rt,
    }))
  } catch {
    signOutLocal()
  }
}

function signOutLocal() {
  accessToken = null
  expiresAt = 0
  clearTimeout(refreshTimer)
  sessionStorage.removeItem(REFRESH_KEY)
  announce()
}

export function logout() {
  const rt = sessionStorage.getItem(REFRESH_KEY)
  signOutLocal()
  // Ends the Keycloak session too. Without this, "log out" only forgets the
  // token here and the next login silently reuses the same SSO session --
  // which on a shared machine means the next officer is the previous one.
  const params = new URLSearchParams({
    client_id: CLIENT_ID, post_logout_redirect_uri: redirectUri(),
  })
  if (rt) params.set('refresh_token', rt)
  window.location.assign(`${LOGOUT_URL}?${params}`)
}

/**
 * Called once at startup. Completes the redirect if we came back with a code,
 * otherwise tries the refresh token left by an earlier page load.
 * Returns when the answer is known, so the app can render a login screen
 * rather than a flash of empty map.
 */
export async function restore() {
  const url = new URL(window.location.href)
  const code = url.searchParams.get('code')
  const error = url.searchParams.get('error')

  if (error) {
    url.searchParams.delete('error')
    url.searchParams.delete('error_description')
    window.history.replaceState({}, '', url)
    return { error }
  }

  if (code) {
    const verifier = sessionStorage.getItem(VERIFIER_KEY)
    sessionStorage.removeItem(VERIFIER_KEY)
    // The code is in the address bar and in history. Take it out before
    // anything else can read it back off the URL.
    url.searchParams.delete('code')
    url.searchParams.delete('state')
    url.searchParams.delete('session_state')
    url.searchParams.delete('iss')
    window.history.replaceState({}, '', url)
    try {
      store(await post({
        client_id: CLIENT_ID,
        grant_type: 'authorization_code',
        code,
        redirect_uri: redirectUri(),
        code_verifier: verifier,
      }))
      return { ok: true }
    } catch (e) {
      return { error: String(e.message || e) }
    }
  }

  if (sessionStorage.getItem(REFRESH_KEY)) {
    await refresh()
    return { ok: isAuthenticated() }
  }
  return { ok: false }
}
