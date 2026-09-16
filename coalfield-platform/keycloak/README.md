# Identity

`realm-minewatch.json` is imported by Keycloak at container start
(`start-dev --import-realm`).

## What it defines

The three officer roles the prototype had as a browser drop-down become real
realm roles, plus `dept_admin` and `auditor`. Each demo user carries three
attributes that are mapped into their token as claims:

| Claim | Example | Read by the database as |
|---|---|---|
| `mw_scope` | `district` or `all` | `app.scope` |
| `mw_districts` | `3` (comma-separated) | `app.district_ids` |
| `mw_sensitive` | `true` / `false` | `app.sensitive` |

Those are exactly the three values `db/04_security.sql` reads, so a service's
whole job is to copy them out of a verified token into `SET LOCAL` and let
row-level security do the enforcing.

The claims are deliberately **not** called `scope`: that name is already an
OAuth claim, and overwriting it breaks token introspection.

## Demo users

| Username | Password | Sees |
|---|---|---|
| `field.officer` | `field` | district 3, no sensitive layers |
| `area.officer` | `area` | district 3, including sensitive layers |
| `executive` | `exec` | every district, every layer |

These are development fixtures, in the same class as `coal/coal` elsewhere in
this repository. A production realm is provisioned separately: no static
passwords, MFA required, and tokens signed by a key the Department holds.

## Nothing but realm fields in this file

Keycloak parses the file into its own `RealmRepresentation` and **refuses to
start on any field it does not recognise**. An earlier version carried a
`_comment` key holding the notes now in this README; the container failed at
import with `Unrecognized field "_comment"`, and the whole stack job stopped
there. That is why the explanation lives here instead, and why
`data/check_gateway.py --static-only` validates the file's shape in the fast
CI job rather than leaving it to a four-minute Docker run.

## The gateway refuses, and that had to be proved

Kong's jwt plugin accepts an `anonymous` consumer, and the first version here
set one so unauthenticated requests would still be served while the portal has
no login. Kong falls back to that consumer whenever authentication **fails** —
not only when no credential is sent — so a token with a forged signature was
served too, 200. The check caught it, and the fallback is gone.

Nothing was lost by refusing. The demonstration reaches the API through nginx
on `:5173`; the gateway on `:8002` carries no traffic yet. Its job in phase 1
is to be provably real before phase 2 routes anything through it.
