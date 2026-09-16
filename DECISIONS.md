# Decisions

One entry per decision that shapes the platform. Newest first. A decision
belongs here when reversing it would cost more than a day, or when someone
joining would otherwise re-litigate it.

---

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

Bid strategy documents (`gis/HANDOFF.md`, `gis/PROJECT_PLAN.md`,
`gis/OPEN_SOURCE_DELIVERY_PLAN.md`) remain in the repository. They are now
private; whether they belong in a code repository at all is still open.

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

| Decision | Needed by | Owner |
|---|---|---|
| Object store: MinIO (AGPL) or an Apache-2.0 alternative | SRS, T+30 | architecture + compliance |
| Propose GPU nodes (Tier 1) or ship Tier 0 only | SRS, T+30 — the window does not reopen | commercial |
| Do mine operators file returns directly in the platform | SRS | Department |
| Automated change detection: a UAT commitment or an enhancement | SRS | PM |
| Band-edge convention for non-coal minerals (see D5) | before real royalty data | domain + Department |
| §16.4 evidence position on turnover and prior experience | pre-award, blocking | finance / BD |
| Named owner of the model licence register | SRS | AI/ML + compliance |
