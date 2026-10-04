import { useMemo, useState } from 'react'
import { fmtNum } from './api'

/**
 * The rows behind the shapes.
 *
 * WHY A GIS CELL ASKS FOR THIS FIRST. A map answers "where", and the next
 * question is always "which ones, and what are their numbers" -- sorted by
 * the column that matters, with a way back to the shape. Until now the only
 * way to read a layer's attributes was to click one feature at a time.
 *
 * IT READS THE DRAWN LAYER, not a fresh request. These are the same features
 * the map is showing, after the same filters, carrying the properties the
 * style used -- so the table and the map cannot disagree. A second fetch
 * would usually match and occasionally would not, and the one time it
 * differed would be the time somebody was comparing them.
 *
 * COLUMNS ARE CHOSEN BY WHAT THE ROWS HAVE, not by a list per layer. Eleven
 * layers with hand-written column sets is eleven things to forget when a
 * property is added; `geometry` and nulls-everywhere are dropped and the rest
 * is shown in the order the data carries.
 */
const HIDE = new Set(['geometry', '__id', 'geom'])

function cell(v) {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'boolean') return v ? 'yes' : 'no'
  if (typeof v === 'number') return fmtNum(v, Number.isInteger(v) ? 0 : 2)
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

export default function AttributeTable({ data, layerLabel, onZoom, onClose }) {
  const [sort, setSort] = useState({ key: null, dir: 1 })
  const [q, setQ] = useState('')

  const columns = useMemo(() => {
    const seen = []
    for (const r of data?.rows || []) {
      for (const k of Object.keys(r)) {
        if (HIDE.has(k) || seen.includes(k)) continue
        if ((data.rows || []).every((x) => x[k] === null || x[k] === undefined))
          continue
        seen.push(k)
      }
    }
    return seen
  }, [data])

  const rows = useMemo(() => {
    let out = data?.rows || []
    const needle = q.trim().toLowerCase()
    if (needle) {
      out = out.filter((r) => columns.some(
        (c) => String(r[c] ?? '').toLowerCase().includes(needle)))
    }
    if (sort.key) {
      out = [...out].sort((a, b) => {
        const x = a[sort.key], y = b[sort.key]
        if (x === y) return 0
        if (x === null || x === undefined) return 1
        if (y === null || y === undefined) return -1
        if (typeof x === 'number' && typeof y === 'number')
          return (x - y) * sort.dir
        return String(x).localeCompare(String(y)) * sort.dir
      })
    }
    return out
  }, [data, columns, q, sort])

  if (!data) return null

  return (
    <div className="attrtable">
      <header>
        <strong>{layerLabel || data.layer}</strong>
        <span className="muted">
          {rows.length === (data.rows || []).length
            ? `${rows.length} feature(s)`
            : `${rows.length} of ${(data.rows || []).length}`}
        </span>
        <input value={q} onChange={(e) => setQ(e.target.value)}
               placeholder="Filter these rows" />
        <button className="ghost" onClick={onClose} aria-label="Close">✕</button>
      </header>
      {(data.rows || []).length === 0 ? (
        <p className="muted">
          This layer has no features in view. It may be switched off, still
          loading, or empty in your districts — which are three different
          things, and the map's layer list says which.
        </p>
      ) : (
        <div className="attrscroll">
          <table>
            <thead>
              <tr>
                {columns.map((c) => (
                  <th key={c}
                      className={sort.key === c ? 'sorted' : ''}
                      onClick={() => setSort((s) => ({
                        key: c, dir: s.key === c ? -s.dir : 1,
                      }))}>
                    {c.replace(/_/g, ' ')}
                    {sort.key === c && (sort.dir === 1 ? ' ▲' : ' ▼')}
                  </th>
                ))}
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.slice(0, 500).map((r) => (
                <tr key={r.__id}>
                  {columns.map((c) => <td key={c}>{cell(r[c])}</td>)}
                  <td>
                    <button onClick={() => onZoom(r.__id)}>Show</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length > 500 && (
            <p className="muted">
              Showing the first 500 of {rows.length}. Filter, or export the
              layer from the File tab to get all of them.
            </p>
          )}
        </div>
      )}
    </div>
  )
}
