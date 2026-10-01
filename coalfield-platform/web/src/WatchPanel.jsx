import { useEffect, useState } from 'react'
import { api } from './api'

/**
 * How fresh the observation actually is.
 *
 * The temptation with anything called "live" is a green dot that means
 * nothing. What an officer needs to know is the opposite: how STALE the
 * newest look at this ground is, and why. Through the Indian monsoon that
 * answer is weeks for optical and days for radar, and a panel that hid it
 * behind a reassuring indicator would be lying by design.
 */
function age(h) {
  if (h == null) return '—'
  if (h < 48) return `${h.toFixed(0)} h`
  return `${(h / 24).toFixed(1)} days`
}

function freshness(h) {
  if (h == null) return 'none'
  if (h <= 72) return 'fresh'
  if (h <= 240) return 'ageing'
  return 'stale'
}

export default function WatchPanel() {
  const [d, setD] = useState(null)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')

  const load = () => api.watchStatus().then(setD).catch(() => {})
  useEffect(() => { load() }, [])

  const poll = async () => {
    setBusy(true); setMsg('asking the catalogues…')
    try {
      const r = await api.watchPoll()
      if (r.detail) { setMsg(r.detail) }
      else {
        setMsg(`${r.new_events} new scene(s), ${r.usable} usable for change detection`)
        setD(r.status)
      }
    } catch (e) { setMsg(e.message) }
    setBusy(false)
  }

  if (!d) return null
  const ev = d.events || []
  const optical = ev.filter((e) => e.sensor.includes('Sentinel-2'))
  const radar = ev.filter((e) => e.sensor.includes('Sentinel-1'))

  return (
    <section className="watch">
      <div className="watchhead">
        <div>
          <h3>Archive watch</h3>
          <p>
            {d.watching} areas · last checked {d.last_poll || 'never'}
          </p>
        </div>
        <button className="wr-open" onClick={poll} disabled={busy}>
          {busy ? 'Checking…' : 'Check now'}
        </button>
      </div>

      {msg && <p className="hint">{msg}</p>}

      <div className="watchgrid">
        {d.areas.map((a) => (
          <div className="watchcard" key={a.area}>
            <div className="wc-name">{a.name}</div>
            {a.feeds.map((f) => (
              <div className={`wc-feed f-${freshness(f.age_hours)}`} key={f.collection}>
                <span>{f.sensor.replace(' L2A', '').replace(' RTC', '')}</span>
                <b>{age(f.age_hours)}</b>
              </div>
            ))}
          </div>
        ))}
      </div>

      {ev.length > 0 && (
        <div className="watchtally">
          Of the {ev.length} scenes published recently over these areas,{' '}
          <b>{optical.filter((e) => e.usable).length} of {optical.length}</b>{' '}
          optical were usable and{' '}
          <b>{radar.filter((e) => e.usable).length} of {radar.length}</b>{' '}
          radar. Cloud is why.
        </div>
      )}

      <p className="hint">{d.honest_limit}</p>
    </section>
  )
}
