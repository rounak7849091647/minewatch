import { useEffect, useState } from 'react'
import { api, fmtCurrency, fmtDate, fmtNum, fmtTonnes } from './api'

/**
 * Filing into the register: documents, production returns, demands, payments.
 *
 * WHY THIS VIEW EXISTS. The platform could compute a stripping anomaly, a
 * grade slippage and an outstanding balance over figures nobody could file.
 * The write routes landed before this did, which meant the capability existed
 * and no officer could reach it -- an API is not a system of record until
 * somebody can put a row in it without curl.
 *
 * FOUR THINGS IT REFUSES TO DO:
 *
 * 1. It does not validate ahead of the server. The month rule, the saleable
 *    fraction, the future-dated payment -- every one of those is enforced in
 *    api/returns.py and reported in the officer's own words, and a copy here
 *    would be a second rulebook that disagrees. The browser's `required` and
 *    `type` attributes are there so the form is usable, not so it is correct.
 *
 * 2. It does not report a filing as done until the server says so, and it
 *    shows what came back -- the version a document landed at, whether its
 *    pages are searchable, what a demand actually came to. A green tick with
 *    no figures is how a clerk discovers next quarter that nothing saved.
 *
 * 3. It does not hide an unsearchable upload. A scan this platform cannot
 *    read is reported as filed AND as unsearchable, with the reason, because
 *    an officer who is told nothing assumes the search covers it.
 *
 * 4. It never shows a mine the officer cannot file against. The list comes
 *    from /mines, which is scoped by the same policies as everything else, so
 *    the dropdown is the jurisdiction.
 */

const CATEGORIES = [
  'Mining Plan', 'Mining Lease Deed', 'Environmental Clearance',
  'Forest Clearance', 'Consent to Operate', 'Progressive Mine Closure Plan',
  'DGMS Permission', 'Grade Analysis Report', 'Other',
]

function Result({ ok, err, children }) {
  if (err) return <p className="filing-err" role="alert">{err}</p>
  if (!ok) return null
  return <div className="filing-ok" role="status">{children}</div>
}

/**
 * The last day of the month a YYYY-MM-DD string starts.
 *
 * ARITHMETIC ON THE STRING, NOT ON A Date. `new Date('2026-11-01')` is parsed
 * as UTC midnight while `new Date(y, m, 0)` is built in local time, so
 * round-tripping through toISOString() moves the answer a day in any timezone
 * that is not UTC -- in IST it returned the 29th for a month that ends on the
 * 30th. The server refused the filing with the right reason, which is why the
 * rule lives there and not only here; this is the display catching up.
 */
function monthEnd(start) {
  const [y, m] = String(start || '').split('-').map(Number)
  if (!y || !m || m < 1 || m > 12) return ''
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate()
  return `${y}-${String(m).padStart(2, '0')}-${String(last).padStart(2, '0')}`
}

export default function Filing() {
  const [mines, setMines] = useState(null)
  const [mineCode, setMineCode] = useState('')
  const [tab, setTab] = useState('document')
  const [busy, setBusy] = useState(false)
  const [loadErr, setLoadErr] = useState(null)

  useEffect(() => {
    let live = true
    api.mines({ limit: 500 })
      .then((rows) => {
        if (!live) return
        const list = Array.isArray(rows) ? rows : (rows.mines || [])
        setMines(list)
        if (list.length && !mineCode) setMineCode(list[0].mine_code)
      })
      // An empty list and a failed request are different answers and the
      // officer needs to tell them apart: "no mines in your jurisdiction" is
      // a fact about their posting, a failure is a fact about the server.
      .catch((e) => { if (live) { setMines([]); setLoadErr(String(e.message || e)) } })
    return () => { live = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const list = mines || []
  const mine = list.find((m) => m.mine_code === mineCode)

  return (
    <div className="work filing">
      <header className="filing-head">
        <h2>File into the register</h2>
        <p className="muted">
          Everything here is written through the same policies that decide what
          you can read: a mine outside your districts is not in the list, and
          the database refuses the filing as well.
        </p>
        {/* Only the tabs that file AGAINST a mine show the selector.
            Approvals and Export work across the officer's whole
            jurisdiction, and a mine picker above them implies a filter that
            is not being applied. */}
        <label className="filing-mine"
               hidden={tab === 'approvals' || tab === 'export'}>
          <span>Mine</span>
          <select value={mineCode} onChange={(e) => setMineCode(e.target.value)}>
            {list.map((m) => (
              <option key={m.id} value={m.mine_code}>
                {m.mine_code} — {m.mine_name}
              </option>
            ))}
          </select>
        </label>
        {mines === null && <p className="muted">Loading your mines…</p>}
        {loadErr && <p className="filing-err" role="alert">{loadErr}</p>}
        {mines !== null && !loadErr && mines.length === 0 && (
          <p className="muted">No mines in your jurisdiction to file against.</p>
        )}
      </header>

      <nav className="filing-tabs">
        {[['document', 'Document'], ['approvals', 'Approvals'],
          ['return', 'Production return'],
          ['revenue', 'Demands & payments'], ['export', 'Export']].map(([k, label]) => (
          <button key={k} className={tab === k ? 'on' : ''}
                  onClick={() => setTab(k)}>{label}</button>
        ))}
      </nav>

      {tab === 'document' && (
        <DocumentForm mineCode={mineCode} busy={busy} setBusy={setBusy} />
      )}
      {tab === 'return' && (
        <ReturnForms mineCode={mineCode} busy={busy} setBusy={setBusy} />
      )}
      {tab === 'revenue' && (
        <Revenue mineCode={mineCode} mine={mine} busy={busy} setBusy={setBusy} />
      )}
      {tab === 'approvals' && <Approvals busy={busy} setBusy={setBusy} />}
      {tab === 'export' && <Export busy={busy} setBusy={setBusy} />}
    </div>
  )
}

/* ------------------------------------------------------------------ docs */

function DocumentForm({ mineCode, busy, setBusy }) {
  const [file, setFile] = useState(null)
  const [category, setCategory] = useState(CATEGORIES[0])
  const [title, setTitle] = useState('')
  const [validUntil, setValidUntil] = useState('')
  const [done, setDone] = useState(null)
  const [err, setErr] = useState(null)

  async function submit(e) {
    e.preventDefault()
    setErr(null); setDone(null); setBusy(true)
    try {
      const r = await api.uploadDocument(file, {
        mine_code: mineCode, category, title, valid_until: validUntil,
      })
      setDone(r)
      setTitle(''); setValidUntil(''); setFile(null)
      e.target.reset()
    } catch (ex) {
      setErr(String(ex.message || ex))
    } finally { setBusy(false) }
  }

  return (
    <form className="filing-form" onSubmit={submit}>
      <label>
        <span>Category</span>
        <select value={category} onChange={(e) => setCategory(e.target.value)}>
          {CATEGORIES.map((c) => <option key={c}>{c}</option>)}
        </select>
      </label>
      <label>
        <span>Title</span>
        <input value={title} onChange={(e) => setTitle(e.target.value)}
               placeholder="As it is titled on the document" required />
      </label>
      <label>
        <span>Valid until <em>(clearances expire; leave blank if it does not)</em></span>
        <input type="date" value={validUntil}
               onChange={(e) => setValidUntil(e.target.value)} />
      </label>
      <label>
        <span>File <em>(PDF, PNG, JPEG or TIFF)</em></span>
        <input type="file" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" required
               onChange={(e) => setFile(e.target.files[0] || null)} />
      </label>
      <button type="submit" disabled={busy || !file || !mineCode}>
        {busy ? 'Filing…' : 'File document'}
      </button>

      <Result ok={done} err={err}>
        {done && (
          <>
            <strong>Filed as version {done.version}</strong> — {done.title},{' '}
            {fmtNum(done.bytes)} bytes, {done.pages_stored} page(s).
            <br />
            Status <code>{done.status}</code>; nothing approves a document yet,
            so it stays pending.
            <br />
            {done.ocr_status === 'ocr_required' ? (
              <span className="warn">
                Not searchable. {done.note || 'This platform could not read its text.'}
                {' '}The bytes are stored and the document is on record.
              </span>
            ) : (
              <span>Searchable — text extracted ({done.ocr_status}).</span>
            )}
            <br />
            <small className="muted">sha256 {done.sha256}</small>
          </>
        )}
      </Result>
    </form>
  )
}

/* --------------------------------------------------------------- returns */

function ReturnForms({ mineCode, busy, setBusy }) {
  const [start, setStart] = useState('')
  const [rom, setRom] = useState('')
  const [ob, setOb] = useState('')
  const [ben, setBen] = useState('')
  const [stock, setStock] = useState('')
  const [days, setDays] = useState('')
  const [done, setDone] = useState(null)
  const [err, setErr] = useState(null)
  const [bulkFile, setBulkFile] = useState(null)
  const [bulkDone, setBulkDone] = useState(null)
  const [bulkErr, setBulkErr] = useState(null)

  async function submit(e) {
    e.preventDefault()
    setErr(null); setDone(null); setBusy(true)
    try {
      setDone(await api.fileReturns({
        mine_code: mineCode,
        period_start: start,
        period_end: monthEnd(start),
        rom_tonne: rom,
        ob_removed_cum: ob || 0,
        beneficiated_tonne: ben || null,
        closing_stock_t: stock || 0,
        working_days: days || null,
      }))
      setRom(''); setOb(''); setBen(''); setStock(''); setDays('')
    } catch (ex) { setErr(String(ex.message || ex)) } finally { setBusy(false) }
  }

  async function submitBulk(e) {
    e.preventDefault()
    setBulkErr(null); setBulkDone(null); setBusy(true)
    try {
      setBulkDone(await api.bulkReturns(bulkFile))
      setBulkFile(null); e.target.reset()
    } catch (ex) { setBulkErr(String(ex.message || ex)) } finally { setBusy(false) }
  }

  return (
    <>
      <form className="filing-form" onSubmit={submit}>
        <p className="muted">
          One calendar month. A window that straddles two months is refused,
          because it would land in the wrong quarter and make that quarter's
          royalty demand wrong with nothing to show for it.
        </p>
        <label>
          <span>Month beginning</span>
          <input type="date" value={start} required
                 onChange={(e) => setStart(e.target.value)} />
          {start && <em className="muted"> closes {fmtDate(monthEnd(start))}</em>}
        </label>
        <label>
          <span>Run-of-mine (tonnes)</span>
          <input type="number" step="0.01" min="0" value={rom} required
                 onChange={(e) => setRom(e.target.value)} />
        </label>
        <label>
          <span>Overburden removed (cubic metres)</span>
          <input type="number" step="0.01" min="0" value={ob}
                 onChange={(e) => setOb(e.target.value)} />
        </label>
        <label>
          <span>Beneficiated / washed (tonnes) <em>(if the mineral has a saleable fraction)</em></span>
          <input type="number" step="0.01" min="0" value={ben}
                 onChange={(e) => setBen(e.target.value)} />
        </label>
        <label>
          <span>Closing stock (tonnes)</span>
          <input type="number" step="0.01" value={stock}
                 onChange={(e) => setStock(e.target.value)} />
        </label>
        <label>
          <span>Working days</span>
          <input type="number" min="0" max="31" value={days}
                 onChange={(e) => setDays(e.target.value)} />
        </label>
        <button type="submit" disabled={busy || !mineCode}>
          {busy ? 'Filing…' : 'File return'}
        </button>
        <Result ok={done} err={err}>
          {done && (
            <>
              <strong>{done.filed} return(s) filed</strong> ({done.entry_mode}).
              {done.returns?.map((r) => (
                <div key={r.id}>
                  {fmtDate(r.period_start)} – {fmtDate(r.period_end)}:{' '}
                  {fmtTonnes(r.rom_tonne)} run-of-mine
                </div>
              ))}
              <small className="muted">
                A filed return is not editable. A correction is a later record.
              </small>
            </>
          )}
        </Result>
      </form>

      <form className="filing-form" onSubmit={submitBulk}>
        <h3>Or upload the sheet you already keep</h3>
        <p className="muted">
          CSV or .xlsx. Headings are matched loosely — <code>Mine Code</code>,{' '}
          <code>mine_code</code> and <code>mine</code> are the same column — but
          a heading this platform does not recognise is refused by name rather
          than filed as zeros. The batch lands whole or not at all.
        </p>
        <label>
          <span>File</span>
          <input type="file" accept=".csv,.xlsx" required
                 onChange={(e) => setBulkFile(e.target.files[0] || null)} />
        </label>
        <button type="submit" disabled={busy || !bulkFile}>
          {busy ? 'Filing…' : 'Upload returns'}
        </button>
        <Result ok={bulkDone} err={bulkErr}>
          {bulkDone && (
            <>
              <strong>{bulkDone.filed} return(s) filed</strong> from the file.
              {bulkDone.returns?.slice(0, 12).map((r) => (
                <div key={r.id}>
                  {r.mine_code} · {fmtDate(r.period_start)}:{' '}
                  {fmtTonnes(r.rom_tonne)}
                </div>
              ))}
            </>
          )}
        </Result>
      </form>
    </>
  )
}

/* --------------------------------------------------------------- revenue */

function Revenue({ mineCode, mine, busy, setBusy }) {
  const [demands, setDemands] = useState([])
  const [err, setErr] = useState(null)
  const [raised, setRaised] = useState(null)
  const [reload, setReload] = useState(0)
  const [payFor, setPayFor] = useState(null)
  const [amount, setAmount] = useState('')
  const [paidOn, setPaidOn] = useState('')
  const [ref, setRef] = useState('')
  const [paid, setPaid] = useState(null)

  useEffect(() => {
    if (!mineCode) return
    let live = true
    api.demands({ mine_code: mineCode, limit: 40 })
      .then((d) => { if (live) setDemands(d.demands || []) })
      .catch((e) => { if (live) setErr(String(e.message || e)) })
    return () => { live = false }
  }, [mineCode, reload])

  // Each action clears the other's confirmation. Two green blocks on screen,
  // one of them describing something that happened three clicks ago, reads as
  // though both just succeeded.
  async function raise() {
    setErr(null); setRaised(null); setPaid(null); setBusy(true)
    try {
      const r = await api.generateDemands({ mine_code: mineCode })
      setRaised(r); setReload((n) => n + 1)
    } catch (ex) { setErr(String(ex.message || ex)) } finally { setBusy(false) }
  }

  async function pay(e) {
    e.preventDefault()
    setErr(null); setPaid(null); setRaised(null); setBusy(true)
    try {
      const r = await api.recordPayment({
        demand_id: payFor.id, paid_amount: amount,
        paid_on: paidOn || undefined, txn_ref: ref || undefined,
      })
      setPaid(r); setPayFor(null); setAmount(''); setRef('')
      setReload((n) => n + 1)
    } catch (ex) { setErr(String(ex.message || ex)) } finally { setBusy(false) }
  }

  return (
    <div className="filing-form">
      <p className="muted">
        A demand is computed from the production already filed, by the one
        definition the seed and the API share. Raising is not re-raising: a
        quarter already demanded is left alone, and a quarter whose returns
        arrived late is reported below rather than silently under-charged.
      </p>
      <button onClick={raise} disabled={busy || !mineCode}>
        {busy ? 'Working…' : `Raise demands for ${mineCode || '—'}`}
      </button>

      {err && <p className="filing-err" role="alert">{err}</p>}

      {raised && (
        <div className="filing-ok" role="status">
          <strong>{raised.raised} demand(s) raised.</strong>
          {raised.already_raised?.length > 0 && (
            <div className="muted">
              {raised.already_raised.length} quarter(s) were already demanded
              and were left alone.
            </div>
          )}
          {raised.understated?.length > 0 && (
            <div className="warn">
              Production was filed after these quarters were demanded, so the
              extra tonnage has never been charged:
              {raised.understated.map((u) => (
                <div key={u.period_start}>
                  {fmtDate(u.period_start)}: demanded {fmtTonnes(u.demanded_t)},
                  filed {fmtTonnes(u.filed_t)} —{' '}
                  <strong>{fmtTonnes(u.uncharged_t)} uncharged</strong>
                </div>
              ))}
              <small>
                A supplementary demand is a departmental decision, not an
                automatic one; the platform reports the gap and stops there.
              </small>
            </div>
          )}
        </div>
      )}

      {paid && (
        <div className="filing-ok" role="status">
          <strong>Payment recorded.</strong> {fmtCurrency(paid.paid_amount)} on{' '}
          {fmtDate(paid.paid_on)}.{' '}
          {paid.settles_the_demand
            ? 'The demand is settled.'
            : `${fmtCurrency(paid.outstanding_after)} still outstanding.`}
        </div>
      )}

      {mine && (
        <p className="muted">
          {mine.mine_name} — {demands.length} demand(s) on record.
        </p>
      )}

      <table className="filing-table">
        <thead>
          <tr>
            <th>Quarter</th><th>Quantity</th><th>Basis</th>
            <th>Due</th><th>Paid</th><th>Outstanding</th><th></th>
          </tr>
        </thead>
        <tbody>
          {demands.map((d) => (
            <tr key={d.id} className={d.overdue ? 'overdue' : ''}>
              <td>{fmtDate(d.period_start)}</td>
              <td>{fmtTonnes(d.quantity_t)}</td>
              <td>
                {d.royalty_basis === 'per_unit'
                  ? 'per tonne'
                  : `${fmtNum(d.royalty_pct, 2)}% ad valorem`}
              </td>
              <td>{fmtCurrency(d.total_due)}<br />
                  <small className="muted">by {fmtDate(d.due_date)}</small></td>
              <td>{fmtCurrency(d.paid)}</td>
              <td>{Number(d.outstanding) > 0
                    ? <strong>{fmtCurrency(d.outstanding)}</strong>
                    : <span className="muted">settled</span>}</td>
              <td>
                {Number(d.outstanding) > 0 && (
                  <button onClick={() => {
                    setPayFor(d); setAmount(String(d.outstanding)); setPaid(null)
                  }}>Record payment</button>
                )}
              </td>
            </tr>
          ))}
          {demands.length === 0 && (
            <tr><td colSpan="7" className="muted">
              No demands raised for this mine yet.
            </td></tr>
          )}
        </tbody>
      </table>

      {payFor && (
        <form className="filing-form filing-pay" onSubmit={pay}>
          <h3>
            Payment against demand {payFor.id} —{' '}
            {fmtDate(payFor.period_start)}, {fmtCurrency(payFor.outstanding)}{' '}
            outstanding
          </h3>
          <p className="muted">
            Recording a payment, not taking one. This platform never touches
            money; the treasury reference is the evidence.
          </p>
          <label>
            <span>Amount (₹)</span>
            <input type="number" step="0.01" min="0.01" value={amount} required
                   onChange={(e) => setAmount(e.target.value)} />
          </label>
          <label>
            <span>Paid on <em>(defaults to today; a future date is refused)</em></span>
            <input type="date" value={paidOn}
                   onChange={(e) => setPaidOn(e.target.value)} />
          </label>
          <label>
            <span>Treasury / UTR reference</span>
            <input value={ref} onChange={(e) => setRef(e.target.value)}
                   placeholder="UTR or challan number" />
          </label>
          <div className="filing-actions">
            <button type="submit" disabled={busy}>
              {busy ? 'Recording…' : 'Record payment'}
            </button>
            <button type="button" className="ghost"
                    onClick={() => setPayFor(null)}>Cancel</button>
          </div>
        </form>
      )}
    </div>
  )
}


/* ---------------------------------------------------------------- export */

function Export({ busy, setBusy }) {
  const [cat, setCat] = useState(null)
  const [dataset, setDataset] = useState('')
  const [fmt, setFmt] = useState('gpkg')
  const [err, setErr] = useState(null)
  const [done, setDone] = useState(null)

  useEffect(() => {
    let live = true
    api.exportDatasets()
      .then((d) => {
        if (!live) return
        setCat(d)
        if (d.datasets?.length) setDataset(d.datasets[0].name)
      })
      .catch((e) => { if (live) setErr(String(e.message || e)) })
    return () => { live = false }
  }, [])

  const chosen = cat?.datasets?.find((d) => d.name === dataset)
  const formats = chosen?.formats || []

  // A format that is not offered for the chosen dataset must not stay
  // selected: the request would be refused and the officer would read it as
  // the export being broken.
  useEffect(() => {
    if (formats.length && !formats.includes(fmt)) setFmt(formats[0])
  }, [dataset]) // eslint-disable-line react-hooks/exhaustive-deps

  async function download() {
    setErr(null); setDone(null); setBusy(true)
    try {
      const { blob, filename } = await api.exportFile(dataset, fmt)
      // An object URL rather than a plain link, because the request has to
      // carry the bearer token and an <a href> cannot.
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = filename
      document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 10000)
      setDone({ filename, bytes: blob.size })
    } catch (ex) { setErr(String(ex.message || ex)) } finally { setBusy(false) }
  }

  return (
    <div className="filing-form">
      <p className="muted">
        Your own data, in the formats your GIS cell already opens. Every export
        goes through the same policies as the screen it came from, so it
        carries your districts and no others.
      </p>
      {!cat && !err && <p className="muted">Loading…</p>}
      {err && <p className="filing-err" role="alert">{err}</p>}
      {cat && (
        <>
          <label>
            <span>Dataset</span>
            <select value={dataset} onChange={(e) => setDataset(e.target.value)}>
              {cat.datasets.map((d) => (
                <option key={d.name} value={d.name}>
                  {d.name} — {d.about}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>Format</span>
            <select value={fmt} onChange={(e) => setFmt(e.target.value)}>
              {formats.map((f) => (
                <option key={f} value={f}>
                  {f === 'gpkg' ? 'gpkg — OGC GeoPackage, opens in QGIS'
                    : f === 'kml' ? 'kml — opens in Google Earth and on a phone'
                    : f === 'xlsx' ? 'xlsx — Excel'
                    : f === 'csv' ? 'csv — geometry as WKT'
                    : f}
                </option>
              ))}
            </select>
          </label>
          <button onClick={download} disabled={busy || !dataset}>
            {busy ? 'Preparing…' : 'Download'}
          </button>
          {done && (
            <div className="filing-ok" role="status">
              <strong>{done.filename}</strong> — {fmtNum(done.bytes)} bytes.
            </div>
          )}
          <p className="muted"><small>{cat.note}</small></p>
        </>
      )}
    </div>
  )
}


/* ------------------------------------------------------------- approvals */

const DECISIONS = [
  ['approved', 'Approve'],
  ['rejected', 'Reject'],
  ['draft', 'Return to the filer'],
]

/**
 * What is waiting to be decided, and deciding it.
 *
 * THIS VIEW EXISTS BECAUSE THE ROUTES DID AND NOBODY COULD REACH THEM. An
 * upload has landed in `pending_approval` since the repository became
 * writable; the decision routes landed a commit later; and until this,
 * finding the work meant knowing a document id. A decision route nobody can
 * find the work for is a decision route nobody uses.
 *
 * WHAT IT REFUSES TO DO:
 *
 * 1. It does not decide which buttons an officer may press. The server
 *    answers 403 with the roles that may decide, and that message is shown
 *    verbatim -- hiding the buttons would teach an officer the feature does
 *    not exist rather than that they do not hold the role.
 *
 * 2. It does not let a rejection be sent without a reason. The server
 *    requires one; so does the form, because discovering it after typing
 *    nothing is a worse way to learn the rule.
 *
 * 3. It does not re-sort or re-count. `awaiting` is the server's count over
 *    the whole register in scope, not the length of this page -- a queue that
 *    says 12 when it means 12 on this page is how a backlog gets missed.
 */
function Approvals({ busy, setBusy }) {
  const [data, setData] = useState(null)
  const [err, setErr] = useState(null)
  const [reload, setReload] = useState(0)
  const [showing, setShowing] = useState('pending_approval')
  const [open, setOpen] = useState(null)
  const [reviews, setReviews] = useState(null)
  const [note, setNote] = useState('')
  const [done, setDone] = useState(null)

  useEffect(() => {
    let live = true
    setErr(null)
    api.documents({ status: showing || undefined, limit: 100 })
      .then((d) => { if (live) setData(d) })
      .catch((e) => { if (live) setErr(String(e.message || e)) })
    return () => { live = false }
  }, [showing, reload])

  useEffect(() => {
    if (!open) { setReviews(null); return }
    let live = true
    api.documentReviews(open.id)
      .then((r) => { if (live) setReviews(r.reviews || []) })
      .catch(() => { if (live) setReviews([]) })
    return () => { live = false }
  }, [open])

  async function decide(to_status) {
    setErr(null); setDone(null); setBusy(true)
    try {
      const r = await api.decideDocument(open.id, {
        to_status, note: note.trim() || undefined,
      })
      setDone({ id: open.id, title: open.title, to_status,
                notified: r.notified })
      setOpen(null); setNote('')
      setReload((n) => n + 1)
    } catch (ex) { setErr(String(ex.message || ex)) } finally { setBusy(false) }
  }

  const counts = data?.by_status || {}
  const rows = data?.documents || []

  return (
    <div className="filing-form">
      <p className="muted">
        A document is filed by one officer and cleared by another. Who may
        clear it is a role in the Department&rsquo;s own register, so this
        screen shows the work and the server decides the authority.
      </p>

      <div className="filing-tabs">
        {[['pending_approval', 'Awaiting'], ['approved', 'Approved'],
          ['rejected', 'Rejected'], ['', 'All']].map(([k, label]) => (
          <button key={k || 'all'} className={showing === k ? 'on' : ''}
                  onClick={() => { setShowing(k); setOpen(null) }}>
            {label}
            {/* 0, not blank. An absent count reads as "unknown" rather than
                "none", and an empty queue is the one state an officer most
                wants stated. `All` has no single count, so it shows none. */}
            {k !== '' && <span className="count"> {counts[k] || 0}</span>}
          </button>
        ))}
      </div>

      {data && (
        <p className="muted">
          <strong>{data.awaiting}</strong> document(s) awaiting a decision in
          your districts.
        </p>
      )}
      {err && <p className="filing-err" role="alert">{err}</p>}
      {done && (
        <div className="filing-ok" role="status">
          <strong>{done.title}</strong> — {done.to_status.replace('_', ' ')}.
          {done.notified > 0 && ` ${done.notified} officer(s) notified.`}
        </div>
      )}
      {!data && !err && <p className="muted">Loading…</p>}

      <table className="filing-table">
        <thead>
          <tr>
            <th>Document</th><th>Mine</th><th>Filed by</th>
            <th>Status</th><th></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((d) => (
            <tr key={d.id}>
              <td>
                {d.title}
                <br />
                <small className="muted">
                  {d.category} · v{d.version} · {d.page_count} page(s)
                  {d.ocr_status === 'ocr_required' && ' · not searchable'}
                </small>
              </td>
              <td>{d.mine_code}<br /><small className="muted">{d.district}</small></td>
              <td>{d.uploaded_by}<br /><small className="muted">{fmtDate(d.uploaded_at)}</small></td>
              <td><code>{d.status.replace('_', ' ')}</code></td>
              <td>
                <button onClick={() => { setOpen(d); setNote(''); setDone(null) }}>
                  {d.status === 'pending_approval' ? 'Decide' : 'Open'}
                </button>
              </td>
            </tr>
          ))}
          {data && rows.length === 0 && (
            <tr><td colSpan="5" className="muted">
              {showing === 'pending_approval'
                ? 'Nothing is waiting for a decision.'
                : 'No documents with that status.'}
            </td></tr>
          )}
        </tbody>
      </table>

      {open && (
        <div className="filing-form filing-pay">
          <h3>{open.title}</h3>
          <p className="muted">
            {open.mine_code} — {open.mine_name} · {open.category} · version{' '}
            {open.version} · filed by {open.uploaded_by} on{' '}
            {fmtDate(open.uploaded_at)}
            {open.valid_until && <> · valid until {fmtDate(open.valid_until)}</>}
          </p>
          {open.ocr_status === 'ocr_required' && (
            <p className="warn">
              This document is not searchable — its text could not be read, so
              nothing has checked its contents against the register.
            </p>
          )}
          {open.has_file && (
            <p className="hint">
              <a href={`/api/v1/documents/${open.id}/file`}
                 target="_blank" rel="noreferrer">Open the filed document</a>
              {' '}before deciding. The bytes are what was filed; the metadata
              is what somebody typed.
            </p>
          )}

          {reviews && reviews.length > 0 && (
            <>
              <h3>How it got here</h3>
              <ul className="reviewtrail">
                {reviews.map((r) => (
                  <li key={r.id}>
                    <strong>{r.to_status.replace('_', ' ')}</strong> by{' '}
                    {r.actor} <em>({r.actor_role})</em> on {fmtDate(r.decided_at)}
                    {r.note && <> — {r.note}</>}
                  </li>
                ))}
              </ul>
            </>
          )}

          {open.status === 'pending_approval' ? (
            <>
              <label>
                <span>
                  Note <em>(required to reject — the officer who filed it has
                  to be told what was wrong)</em>
                </span>
                <input value={note} onChange={(e) => setNote(e.target.value)}
                       placeholder="What you checked, or what is wrong with it" />
              </label>
              <div className="filing-actions">
                {DECISIONS.map(([to, label]) => (
                  <button key={to} type="button"
                          className={to === 'approved' ? '' : 'ghost'}
                          disabled={busy || (to === 'rejected' && !note.trim())}
                          onClick={() => decide(to)}>
                    {label}
                  </button>
                ))}
                <button type="button" className="ghost"
                        onClick={() => setOpen(null)}>Close</button>
              </div>
            </>
          ) : (
            <div className="filing-actions">
              <p className="muted">
                This document is {open.status.replace('_', ' ')}. A decided
                document is not re-decided — a change of mind is a new version,
                which leaves both on the record.
              </p>
              <button type="button" className="ghost"
                      onClick={() => setOpen(null)}>Close</button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
