import React, { useCallback, useState } from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import Login from './Login'
import { isAuthenticated, onChange } from './auth'
import 'ol/ol.css'
import './styles.css'

// The gate. App is not mounted until there is a token, because every call it
// makes on mount would be refused at the gateway and the officer would be
// looking at an empty map with no explanation.
function Root() {
  const [authed, setAuthed] = useState(isAuthenticated())
  const ready = useCallback(() => setAuthed(true), [])
  React.useEffect(() => onChange(() => setAuthed(isAuthenticated())), [])
  return authed ? <App /> : <Login onReady={ready} />
}

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <Root />
  </React.StrictMode>
)
