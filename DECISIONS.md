# Decisions

One entry per decision that shapes the platform. Newest first. A decision
belongs here when reversing it would cost more than a day, or when someone
joining would otherwise re-litigate it.

---

## D17 · Row-level security costs 25× on fused spatial queries, measured
**4 Oct 2026 · performance · found by the load check on its first run**

`data/check_load.py` was written to catch regressions and found a standing
one instead. `/analytics/risk-watchlist` — a screen an officer opens
routinely — takes about **3 s serial and 7 s at p95** under ten concurrent
callers, while every other endpoint measured stays under 350 ms.

**Two causes, and only one of them is fixed.**

**A cast defeating an index (fixed).** `spatial.v_protected_conflict` joins on
`ST_DWithin(b.geom::geography, r.geom::geography, 1500, true)` and the GiST
indexes are on `geom`, which is geometry — a different expression, so neither
matched and the planner ran a nested loop over 140 boundaries × 87 reference
layers, 12,180 geodesic distances. `db/10_spatial_indexes.sql` indexes the
expression the query uses: **1,109 ms → 27 ms**, a 41× improvement, as the
owner.

**Row-level security preventing the plan (not fixed).** Through the API the
same query still takes ~3 s, because the API connects as `minewatch_app`. The
policy quals on `spatial.reference_layer` stop the planner pushing the spatial
predicate down to an index scan, and it returns to the nested loop. The same
statement measured:

| | |
|---|---|
| as the owner, no RLS | **125 ms** |
| as `minewatch_app`, RLS applied | **3,226 ms** |

That is a **25× cost for the security model** on one fused spatial query. It
is a real characteristic of PostgreSQL RLS rather than a defect in the
policies, and it was not known because nothing had measured it.

**It is worse on slower hardware, which is the part that matters.** On a
GitHub runner the same endpoint measured **23.5 s at p95** against 7 s on a
laptop — the cost does not scale linearly with CPU, because the nested loop
is doing 12,180 geodesic distances per request and losing the index costs
more the less CPU there is. A pilot on modest departmental hardware would be
worse again, so this is a thing to settle before real volumes rather than
after.

**Fixed, on 12 Oct 2026, by materialising the join** —
`db/11_conflict_cache.sql`. The spatial work is done once by the owner, who
is not subject to RLS and therefore does get the index; jurisdiction is then
applied to sixty-nine rows instead of twelve thousand candidate pairs.

| | before | after |
|---|---|---|
| `v_protected_conflict` as `minewatch_app` | 1,349 ms | **4 ms** |
| `/analytics/risk-watchlist`, serial | ~3,100 ms | **~1,300 ms** |
| the same at p95, ten concurrent | 6,946 ms | **2,461 ms** |

It now has a latency budget again, and meets it on merit rather than by the
budget being raised.

**THE SECURITY MOVED, AND THAT IS THE PART TO READ CAREFULLY.** A
materialized view cannot carry row-level security — PostgreSQL does not
support it — so the cache is not granted to `minewatch_app` at all and the
only way to it is a `SECURITY DEFINER` function that reapplies both rules the
policies were enforcing: `governance.mine_in_scope(mine_id)`, and clearance
for a conflict involving an eco-sensitive layer. Those two lines are the
whole protection for that view now. `data/check_security.py` grew six
assertions against the live database — the cache is unreadable directly, a
district session sees fewer conflicts, an uncleared one sees no eco-sensitive
conflict at all, an unscoped one sees none — and that is the only reason this
is an acceptable trade.

**It was readable the moment it was created.** `04_security.sql` carries
`ALTER DEFAULT PRIVILEGES ... GRANT SELECT ON TABLES` for these schemas so
that a new table does not silently become invisible to the application. A
materialized view is a table for that purpose, so the cache was granted
automatically and a direct `SELECT` returned all sixty-nine rows with no
jurisdiction applied — measured, not feared. A rule written to prevent one
silent failure caused another. The revoke is now explicit and asserted.

**What remains — and the CI number weakens the case for leaving it.** Two
more views in the same fused query carry the same pattern at an order of
magnitude less cost on a laptop: `v_forest_violation` at 225 ms and
`v_mine_overlap` at 151 ms. On that basis caching them buys ~350 ms for two
more definer functions, two more staleness surfaces and two more places for
the jurisdiction rules to drift. A poor trade.

**But the improvement is much smaller on slow hardware than on a laptop:**

| | laptop p95 | CI runner p95 |
|---|---|---|
| before | 6,946 ms | 16,608 ms |
| after | 2,461 ms | **11,273 ms** |
| improvement | 2.8× | **1.5×** |

The remaining work is proportionally *more* expensive on a constrained
machine — the laptop-to-CI ratio went from 5.4× to 8.7× after the fix — which
means the two uncached views dominate there in a way the laptop measurement
hides. 11.3 s is still too slow for a screen an officer opens routinely.

So the trade above is **not settled for a pilot on departmental hardware**,
and the honest position is that this was measured on the wrong machine to
decide it. Measure the two remaining views on the target hardware before
concluding they are cheap.

**Staleness is carried, not hidden.** Every cached row has `computed_at`, and
`spatial.refresh_conflicts()` rebuilds it. Boundaries and reference layers
change rarely; a proximity figure that is quietly three weeks old would be
worse than a slow one.

**The load check budgets this endpoint again**, at the dashboard's 4,000 ms,
and it passes at 2,461 ms. While it was unfixed the check measured it,
printed the p95 on every run so it could not quietly get worse, and pointed
here — because a budget raised to fit the present number means nothing, and a
check that is red for a known recorded reason trains people to ignore red.

## D16 · Three loops closed: the mechanism is built, the appointment is not
**4 Oct 2026 · workflow · closes D11 and D12**

**Document approval (closes D11).** D11 left this open on the grounds that who
approves is not an engineering question. That was half right: the *appointment*
is the Department's, and the **mechanism** always existed — `approver` has been
a row in `governance.app_role` since the first schema. So the roles that may
decide are a table, `documents.approver_role`, and which officers hold them is
the Department's register, read at request time rather than from the token.
An officer removed from the register loses the authority at the next request,
not at the next token refresh.

The transitions are data, in `documents.review_transition`, for the reason
`enforcement.transition` is: psql is a client too. **Approved and rejected are
terminal** — a decided document is decided, and changing the decision means
filing a new version, which leaves both on the record. A platform whose
approvals can be quietly reversed cannot answer "who cleared this and when".

**Despatch.** No decision was ever attached to this. `07_revenue_intake.sql`
withheld the grant on the stated grounds that a privilege no code uses is a
privilege nobody is watching. The code exists now, so the grant follows it.

**Supplementary demands (closes D12).** `/revenue/demands/generate` has
reported `understated` quarters since it was written, because a visible
revenue leak beats a hidden one — and could not charge them, because
`revenue.royalty_demand` is UNIQUE on `(mine_id, period_start)`. That rule is
right for originals and is now a **partial** unique index: a plain
`UNIQUE (mine_id, period_start, supplements_id)` would not do, since NULLs do
not conflict in PostgreSQL and two originals would both be accepted.

**The platform still does not decide whether to raise one.** That remains the
Department's: a supplementary demand restarts a clock and may need a hearing.
The route raises the quarters it is told to raise and refuses to invent the
list.

**Two bugs found by running it, both the same shape — a check that was skipped
rather than wrong:**

- The trigger guarded its transition check with
  `IF NEW.status IS DISTINCT FROM OLD.status`, so `approved → approved` passed
  as a no-op: the route answered 201, reported a decision that had not
  happened, and **queued a notification telling an officer the document had
  just been approved**. The check is unconditional now; there are no X → X
  rows, so it refuses.
- The supplement computed uncharged tonnage against the **original demand
  alone**, so calling it twice raised the same supplement twice — ₹10.68 crore
  charged for one 119,000 t gap. It now subtracts everything already demanded
  for that quarter, originals and supplements together.

## D15 · The radar detector is calibrated, and it reads ground the optical one cannot
**4 Oct 2026 · detection · measured, not claimed**

`detect_real.py --sar` has existed since the SAR work landed and had **never
been calibrated**. The platform could run radar change detection and had no
measured separation for it, so there was no defensible threshold and no way to
say whether it worked. A capability nobody has measured is not a capability.

`calibrate.py --sar` measures it the same way as optical — same control, same
mask, same densities, same separation — so the two numbers are comparable.
Measured over the same three-year window, against real Sentinel-1 RTC:

| | optical (NDVI) | radar (Sentinel-1) |
|---|---|---|
| interpretable AOIs | **2 of 4** | **3 of 4** |
| worst-case separation at the threshold in use | 1.69× | **4.1×** |
| best worst-case separation | 1.77× at −0.30 | **5.78× at 4.0 dB** |
| set aside | Ib Valley, Ramagundam | Ramagundam |

**Ib Valley is the interesting one.** Optical sets it aside because nothing on
its mapped workings changed across the window — 0.0% on-working density, a
true observation and a useless calibration point. Radar separates there at
5.2×. The ground was not still; the optical index could not see it.

**Ramagundam is set aside by both**, and that is a real limit rather than a
gap: the irrigated Godavari valley saturates the control on optical (13.4% of
non-working ground trips the threshold) and on radar (11.8%). Cropping moves
NDVI and it moves backscatter. Neither sensor can be interpreted there with
this control, and the honest answer is to say so rather than to report the
1.9× separation radar does produce as if it meant something.

**THE SWEEP RUNS OVER ABSOLUTE DECIBELS, AND THAT IS THE DESIGN DECISION.** An
NDVI drop has one direction: vegetation goes away. Radar backscatter moves
*both* ways when ground is excavated — a pit floor cut smooth reflects the
pulse away and gamma-nought falls, the same pit worked in rough benches
scatters back and it rises. Keeping the optical rule would have scored only
the darkening half of every excavation and produced a separation that is wrong
in a direction nobody would question. `check_calibration.py` fills a synthetic
working with change in both directions and fails if the calibrator counts one.

The two measurements live in separate files and
`/api/v1/detector/calibration` serves both, because they disagree about which
ground is readable and **that disagreement is the useful part**. A single
headline figure would hide which AOI is which.

## D14 · Postgres refuses plaintext, and a declared secret must be read by something
**3 Oct 2026 · security · found by auditing the checks themselves**

Two posture items, and the second one is the uncomfortable one.

**Postgres is TLS-only under the overlay**, and the part that makes it true is
`deploy/pg_hba_tls.conf`, not the certificate. `ssl=on` by itself means the
server *supports* TLS and still answers anything that declines it — so a
deployment can believe it is encrypted while a misconfigured client reads
every lease boundary in clear text. `hostssl` lines and no `host` lines means
a plaintext connection is refused at the handshake, and `check_tls.py --dsn`
asserts both halves: TLS 1.3 negotiated, and `sslmode=disable` refused **by
pg_hba** rather than by something else. Verified: both the Python and Java
services connect over TLSv1.3 with AES-256-GCM.

`sslmode=require`, not `verify-full`, because the development certificate is
self-signed and shipping a root CA nobody checks would be worse than naming
the level in use. `PGSSLMODE` raises it and nothing else changes.

**The three demo passwords were worse than they looked.** `check_secrets.py`
has listed `DEMO_FIELD_OFFICER_PASSWORD` and its two siblings as secrets since
it was written, and **nothing read them**. A deployment could set all three,
watch `--production` pass, and still have a realm where `exec` signs in as an
Executive. A secret the gate demands and the stack ignores is worse than one
nobody declared, because it buys a false answer.

`data/configure_realm.py` now sets them on a running realm, or switches the
accounts off entirely with `--disable-demo` — which is the right call for a
real deployment, since the three accounts exist to demonstrate jurisdiction
scoping and a department's officers come from their own directory.
`--verify-changed` then asserts the prototype passwords are refused, which is
a stronger statement than any search of the file's contents because it is made
against the running realm.

**The literals stay in the realm file**, because `docker compose up` with no
`.env` is the path START-HERE.md promises and a realm whose accounts cannot log
in until somebody runs a second script is not that path.

**The general check is the real outcome:** every secret in `SECRETS` must now
appear somewhere that can act on it — compose, a `db/*.sh`, or a
`data/configure_*.py` — not only in `.env.example`, which is documentation
rather than wiring. That check was watched failing on the three variables
before it was wired, and it is the one that would have caught this on the day
it was introduced.

## D13 · Exports and notifications carry no vendor, and say what they cannot do
**3 Oct 2026 · architecture**

Two gaps closed the same way, because the same trap sits in both: the obvious
implementation is an SDK, and an SDK is a supplier chosen in code that cannot
be changed without a release.

**Exports.** GeoPackage, KML, CSV and Excel over eleven datasets. Nothing was
installed: a GeoPackage *is* a SQLite database with four metadata tables and a
documented BLOB, so OGC GeoPackage 1.3 is stdlib `sqlite3` rather than 300 MB
of GDAL wheels. The KML is written in the dialect `data/kml.py` already reads,
and `data/check_exports.py` reads every format back **with something that did
not write it** — the GeoPackage with `sqlite3` against the OGC spec, the KML
with the importer this platform uses for real PARIVESH boundaries.

**Shapefile is not offered, and `/export/datasets` says so in a sentence.** It
is still what most Indian government GIS exchanges use, so this is a real gap:
a binary writer plus a DBF sidecar with a 10-character field-name limit and no
null support. GeoPackage is what OGC published to replace it. An evaluator who
discovers a missing format themselves reads it as a platform that does not
know; one that is told reads it as a scope decision.

**Notifications.** `MINEWATCH_NOTIFY` selects `smtp://`, `webhook://` or
nothing, the same shape as the object-store decision and for the same reason.
The webhook backend posts JSON and reads a status code, which is all any
Indian SMS or WhatsApp gateway needs; `webhook+http://` exists because a
gateway inside a departmental network is legitimately plaintext — but it has
to be **spelled out in the configuration**, since what is being posted is an
officer's phone number and the text of a finding, and the status endpoint
reports when it is in use.

**The decision that matters is two states, not one.** `unsendable` means
nothing is configured; `failed` means something was tried and refused.
Collapsing them would hide a misconfigured mail host behind a state that looks
expected — and a department would discover in an enquiry that six months of
notices went nowhere. That is precisely the failure this platform exists to
prevent one level up, so it would be a poor place to introduce it.
`data/check_notify.py` asserts the distinction, and asserts that every state
`deliver()` can return is one the schema's CHECK constraint will store.

**governance.app_user had no email and no phone**, so "notify the assignee"
was not a deferred feature, it was one that could not be expressed. The
columns are added in `db/08_notifications.sql`, seeded at `.invalid` — RFC
2606 guarantees it can never resolve, and a plausible demo address is how a
test message reaches a real inbox.

## D12 · Royalty is defined once, in SQL, and the Python copy is held to it
**2 Oct 2026 · correctness · found by moving the arithmetic**

Production returns, royalty demands and payments can now be filed. Building
that needed the demand arithmetic in a handler, and the arithmetic existed
only inside `data/generate_seed.py` — so the choice was to copy it (D5 for the
third time, after the grade-band rule and the audit-chain verifier) or to move
it.

**Moved.** `revenue.v_demand_basis` in `db/01_schema.sql` is the definition;
the seed generator and `POST /api/v1/revenue/demands/generate` both insert
straight from it. The refactor was proved inert: the regenerated seed's 1107
demands fingerprint identically to the ones before it, so the view reproduces
the old expression to the rupee.

**What moving it uncovered.** `data/preview_server.py` had a second copy, and
it was wrong. It charged all ten minerals at coal's rates — 14% ad valorem
plus a flat ₹400/tonne cess — when four of them (Dolomite, Laterite,
Limestone, Quartz) are charged a flat rate per tonne and none of the other
nine owes the cess at all. Across the seeded register that overstated total
demanded revenue by about 80%, ₹14,000 crore: limestone by 4.6×, laterite by
5.1×. **Coal matched exactly**, which is why it survived — the one mineral
anybody spot-checks was the one the constants were taken from.

The same mistake sat in a third place: `/analytics/grade-slippage` multiplied
every price gap by `0.14` in both backends, so Chromite (15%) and Manganese
(5%) were wrong, and Limestone — whose royalty does not move with the notified
price at all — carried a rupee figure for a shortfall that does not exist, in
the one view whose output is meant to survive an appeal.

**The preview still needs Python**, having no database to ask, so
`api/royalty.py` exists — Decimal and `ROUND_HALF_UP`, because PostgreSQL
rounds half away from zero and Python's `round()` rounds half to even.
`data/check_royalty.py` recomputes **every** seeded demand with it and fails
unless it matches the view to the paisa, across all ten minerals. Two
implementations are tolerable only with something that compares them on real
data; a worked example would have passed throughout.

**A late return is not re-charged, and now says so.** A quarter's demand is
UNIQUE on `(mine_id, period_start)`, so production filed after the demand was
raised is never charged. `/revenue/demands/generate` reports those quarters
and the uncharged tonnage rather than leaving a silent revenue leak. The
supplementary-demand workflow is a decision, not a handler; see Still Open.

## D11 · No OCR engine is bundled; an unread page says so
**2 Oct 2026 · scope · implements the write side of the repository**

`POST /api/v1/documents` exists on both backends. A born-digital PDF is read
with pypdf and its text is searchable immediately. A **scan** is a different
matter: reading it needs a rasteriser (poppler) plus an OCR engine, roughly
400 MB of system packages in an image that is otherwise 200 MB, for a
capability the department may not want on this node at all.

**Decided: store the bytes, record the document, mark it `ocr_required`, and
say why.** `api/ocr.py` already works with whatever engine is installed, so an
image built with tesseract gets `ocr_complete` from the same code path and no
code changes. The default build does not pretend.

**The page's text is NULL, never the empty string.** This is the decision that
matters and it is invisible in a response body. An empty string is indexed,
matches nothing, and returns no hits with no reason — so an officer searching
for a condition that is on page 4 of a scanned clearance concludes the
condition is not there. NULL plus `ocr_required` says "this platform has not
read that page", which is true, visible in `/documents/coverage`, and
actionable. `data/check_intake.py` asserts it on every path.

**Uploads land as `pending_approval` and nothing approves them yet.** The
status column has four values and this adds one transition into the first two.
An approval route is not built; see Still Open.

## D10 · A case's jurisdiction is its subject's; an unresolvable subject is state-wide
**2 Oct 2026 · security · found by running the stack**

`enforcement` is created in `db/05_enforcement.sql`, which runs *after*
`04_security.sql` has already granted on the schemas that existed then. So the
schema shipped with no grants at all: `minewatch_app` could not count the
cases, and every enforcement route answered 500 against a real database. The
file-backed store in `api/case_store.py` has no grants to get wrong, and
`check_cases.py` tests that one, so the ladder was green throughout. **A
feature can be fully implemented, fully tested, and fully broken at once.**

Granting access forced a question the schema had deferred. `subject_id` is
deliberately not a foreign key — a case can be raised against a lease from an
imported register with no seeded mine behind it — so a case about a lease has
no district to compare a claim against.

**Decided: resolve the subject to a mine where possible; where not, the case
is visible to `scope = 'all'` only.** The two failure modes are opposite and
both bad — show it to everyone and an Odisha officer reads Telangana's
enforcement file; show it to nobody and a real finding becomes unactionable.
State-wide scope keeps it actionable by the officers who could have acted on
it anyway. Reversing this means changing one function,
`enforcement.subject_in_scope()`.

**UPDATE is granted per column.** Advancing a case is an UPDATE guarded by a
trigger, so the privilege cannot be withheld; it is narrowed to the four
columns an advance moves. `evidence`, `opened_by`, `opened_at`, `subject_id`
and `finding_kind` are not writable by the application role at all, so the
frozen-evidence rule is now a privilege as well as a trigger.

`check_security.py` grew seven assertions against the enforcement schema as
the role the API connects as — the rung whose absence let this through.

## D9 · The Java delivery API starts with /ref, and Kong decides what has moved
**2 Oct 2026 · architecture · implements D4**

D4 committed to Java 21 and Spring Boot 3 and nothing had been built. The
service now exists at `coalfield-platform/java-api/` and serves the first
group of routes: the seven under `/api/v1/ref/*`.

**Those seven were chosen for being dull.** What the first migration has to
prove is not that Java can run SQL. It is that a Java request carries
`app.scope`, `app.district_ids` and `app.sensitive` onto its connection, so
`db/04_security.sql`'s policies apply to it — a service returning correct JSON
without that would serve every district to everyone while looking right.
`/ref/states` counts mines through those policies, which makes it a scoping
test wearing a reference-data costume. Verified: the Executive reads
41/68/31, a Field Officer reads 0/0/3, and both backends agree exactly.

**Kong decides what has moved, by path prefix.** `minewatch-java` carries
`/api/v1/ref`; everything else falls through to `minewatch-api`. Kong matches
the longest prefix first, so neither service knows about the other. Proved by
stopping the Java container: `/ref/states` returned 502 while `/mines`
returned 200. Moving a route back is deleting a line in `kong/kong.yml`.

**The gate from D4 held.** All seven endpoints return byte-identical JSON to
the Python ones, and `check_api_live.py` and `contract.py check --base`
both pass through the gateway with the routes split across two services. The
frozen contract is what makes that checkable: there is one definition of
correct and two implementations answering to it.

**One difference worth stating.** `set_config()` is called with `is_local =
true` here and `false` in Python. psycopg opens a connection per request and
closes it; Hikari pools them, so without the transaction scope one officer's
districts would persist into the next request that borrowed the connection.

**Open:** 86 routes remain on Python, and the heavy ones are the spatial
analyses, where PostGIS does the work and the service shapes JSON. Nothing
about this slice says those will be as simple.

## D8 · Document binaries go through an interface; no broker, no search cluster, no model
**30 Sep 2026 · architecture**

`documents.document` carried `object_key` and `ocr_status` from the first
schema and nothing read either. Both are now implemented, and three other
items on the "not implemented" list were closed by deciding against them.

- **Object storage is `api/objectstore.py`, and picks no vendor.** `file://`
  and `s3://` backends behind `MINEWATCH_OBJECT_STORE`; `boto3` imported
  lazily; `data/check_objectstore.py` fails on a vendor import, read from the
  AST. The MinIO-versus-Apache-2.0 question (owner: architecture +
  compliance) stays open and stays a one-line change.
- **OCR is a seam with no engine.** Tesseract, PaddleOCR and the cloud APIs
  differ on Telugu and Devanagari support, licensing, and whether page images
  may leave the Department's network — none of it settled. With no engine
  installed the runner refuses and pages stay visibly `ocr_required`, because
  `api/extraction.py` reads royalty figures out of page text and a plausible
  hallucinated tonnage is the worst failure available here.
- **No Kafka.** Nothing produces a stream: `watch.py` measured 12 usable
  optical scenes in 90 days over Talcher. A broker would be infrastructure for
  a load that does not exist and one more thing to run in a Department data
  centre.
- **No OpenSearch.** `idx_page_fts` serves this corpus from Postgres. A second
  engine means a second copy of the text and a reindex path that can silently
  fall behind.
- **No AI/ML service.** Argued against on the record in `detect_change.py` and
  again from the measurement side in D7. Adding one would contradict a
  documented decision, not fill a gap.

**Revisit any of these with a reason.** None is blocked on code.

## D7 · A detection is a reason to look, never a finding on its own
**29 Sep 2026 · domain · measured**

`data/calibrate.py` measured the NDVI threshold against the only control that
needs no labelling — ground in the same scene carrying no mapped mine outline,
through identical dates, normalisation and threshold.

- Separation peaks across **−0.20 to −0.30**; −0.25 sits inside that band, so
  the number now has a stated basis instead of appearing as a bare default.
- **It is weak: 1.7× at Joda, 2.4× at Talcher.** Roughly 3% of mapped workings
  trip the threshold against 1.2–1.5% of everything else.
- Three of five AOIs could not be interpreted at all — Ramagundam's control is
  saturated by irrigated cropping (13% off-working), Ib Valley's one mapped
  polygon was dormant, Mangampet has no outlines. They are named and set
  aside, because reporting their ratios as "the detector does not work" would
  be a wrong conclusion drawn from a bad control.

The synthetic validation in `detect_change.py` recovers planted pits almost
perfectly and says nothing about any of this: generated pixels contain no
cropping, no harvest, no haul roads and no monsoon.

**What follows from it.** `data/monitor.py` writes a review queue and does not
open cases; `detect_leases.py` will not phrase anything as a breach without a
sanctioned boundary behind it. Both were already true; this is the measurement
that justifies keeping them that way under pressure to automate further.

**Open:** the control is biased one way — unmapped workings fall into it — so
these are floors. A denser inventory, or any labelled ground, would tighten
them. Re-run and update `fetch_sentinel.DEFAULT_THRESHOLD`'s note before
changing the threshold.

## D6 · Repository is private; the bid PDF is out of branch history
**16 Sep 2026 · security**

`Technical_Bid_DMG_GIS_FINAL.pdf` was committed in the first commit and deleted
in a later one, which does not remove it from history. The repository was
public, so the file was downloadable by anyone until this was found.

- The repository is now **private**.
- History was rewritten with `git-filter-repo` to drop the PDF from every
  commit on `main` and `phase-0/stabilise`; both were force-pushed. Commit
  hashes changed, so anyone holding a clone must re-clone.
- **Still outstanding:** `refs/pull/1/head` on GitHub still points at the
  pre-rewrite history, so the blob remains reachable to anyone who can read
  this repository. Removing it needs a GitHub Support request.
- Treat the bid as **potentially disclosed** for the period it was public.
  That judgement belongs to whoever owns the commercial risk.

**Settled 1 Oct 2026.** The open question — whether bid strategy documents
belong in a code repository at all — is answered no. `gis/HANDOFF.md`,
`gis/PROJECT_PLAN.md` and `gis/OPEN_SOURCE_DELIVERY_PLAN.md` are deleted from
the tree and gitignored, so nothing adds them back. They remain on disk and
the documents that cite them say where they are held.

**This removes them going forward; it does not remove them from history.**
They were committed long before this decision and are still reachable in
every commit up to it, exactly as the bid PDF is. Scrubbing them needs the
same `git-filter-repo` rewrite and force-push described above, and that is a
separate decision with the same cost: every commit hash changes, and anyone
holding a clone has to re-clone. Whoever owns the commercial risk should
decide whether the exposure warrants it; until then, treat these three as
readable by anyone who can read this repository.

The cost of the earlier mistake, for reference, was a
`git-filter-repo` rewrite, a force-push, every commit hash changed, and a
`refs/pull/1/head` that still cannot be cleaned without GitHub Support.

`gis/AI_ML_STACK.md` is kept. It is a technical tool list rather than
commercial strategy, and this decision does not name it.

## D5 · A grade-band edge belongs to the lower band
**15 Sep 2026 · domain**

Adjacent notified bands share an edge (Barytes SG-4.0 is 4.00–4.20, SG-4.2+ is
4.20–4.50). A value on the edge is in the band it does not exceed, which is the
reading of "exceeding X but not exceeding Y" in the coal notifications.

One implementation: `api/grades.py`, mirrored by an ordered SQL lookup and
enforced by `check_api_parity.py`. Before this, four lookups gave three answers
and real PostGIS flagged an honestly declared mine for royalty it did not owe.

**Open:** confirm the convention for non-coal minerals against the notified
schedules before any real royalty figure depends on it.

## D4 · The delivery API is Java 21 + Spring Boot 3; FastAPI is the prototype
**15 Sep 2026 · architecture · from bid §3.2**

`contract/openapi.json` is the specification the Java services are built to:
83 routes, 82 with a frozen response shape. A route moves to Java only when
`contract.py check --base` and `check_api_live.py` pass against it, and moving
back is a gateway weight change. Python remains only for the AI/ML service,
which the bid allows.

## D3 · The platform keeps the name MineWatch
**16 Sep 2026 · product**

No new name to introduce for the repository, the portal or the Keycloak realm.
The current portal becomes the mine-monitoring module inside it. Revisit only
if the Department asks for a departmental name.

## D2 · Telangana tender first; the multi-state seam stays
**16 Sep 2026 · scope**

Build for this tender. Every record already carries a state, and the data
covers three states, so adding states later needs tenancy and realm work but
not a rebuild. Designing multi-tenancy now would exceed what the tender asks
for, before the award is even announced.

## D1 · The platform grows in this repository
**16 Sep 2026 · structure**

No separate platform repository. Services and the portal shell are added
alongside `coalfield-platform/`, so history, CI and the check ladder stay in
one place and nothing has to be migrated.

---

## Still open

All seven remain open, and three have been added. Four have moved since they were written, and the
"where it stands" column exists so none of them is decided on stale
information — the commonest way a decision gets re-litigated here.

| Decision | Needed by | Owner | Where it stands (30 Sep 2026) |
|---|---|---|---|
| Object store: MinIO (AGPL) or an Apache-2.0 alternative | SRS, T+30 | architecture + compliance | **No longer blocks any code.** `api/objectstore.py` speaks `file://` and the plain S3 API, so MinIO, Ceph RGW, Garage, R2 and S3 are all one config value; `boto3` is imported lazily and `data/check_objectstore.py` fails on a vendor import. Still a licensing decision, now with no deadline pressure from engineering. |
| Propose GPU nodes (Tier 1) or ship Tier 0 only | SRS, T+30 — the window does not reopen | commercial | **Unchanged, and the evidence now points at Tier 0.** Nothing built needs a GPU: the detector is index differencing on CPU, and D8 records why no model is being added. |
| Do mine operators file returns directly in the platform | SRS | Department | Unchanged. The platform has a write side now (`db/05_enforcement.sql`), so operator-facing writes are a scope question rather than an architecture one. |
| Automated change detection: a UAT commitment or an enhancement | SRS | PM | **Now answerable with a number.** D7: separation on real ground is 1.7×–2.4×, measured. Committing it as a UAT criterion means committing to that, and `data/calibrate.py` re-measures it on demand. |
| Band-edge convention for non-coal minerals (see D5) | before real royalty data | domain + Department | Unchanged, and still ahead of any real royalty figure. |
| §16.4 evidence position on turnover and prior experience | **pre-award, blocking** | finance / BD | Unchanged. The only item here that blocks the bid rather than the build. |
| ~~How to make jurisdiction-scoped spatial queries fast~~ | — | — | **Closed by D17.** Materialised, with the jurisdiction rules moved into a definer function and asserted. Two smaller views keep the pattern at a tenth of the cost; the trade to cache those was judged not worth doubling the hand-written security. |
| ~~Who approves a filed document~~ | — | — | **Closed by D16.** The mechanism is built and the roles are a table; which officers hold them is the Department's register, which is where it belonged. |
| Supplementary demands: WHEN to raise one | SRS | Department + finance | **Narrowed by D16.** The platform can now raise one and charges it at the original's own rate. What remains open is the policy — a supplementary demand restarts a clock and may need a hearing — not the capability. |
| Shapefile export, and which SMS/email gateway the department will issue credentials for | SRS | Department IT | **New (D13).** Both are supplier questions, not engineering ones: `MINEWATCH_NOTIFY` takes an smtp:// or webhook:// URL today, and shapefile is one dependency and a day whenever a department requires it. |
| Named owner of the model licence register | SRS | AI/ML + compliance | **May be moot.** D8 decided against an AI/ML service, so there is no model to license. Revisit only if that decision is reversed. |
