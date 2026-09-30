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

## How the portal signs in

`web/src/auth.js` does Authorization Code with PKCE by hand — about 120 lines,
and no dependency whose job is standard OAuth. The access token lives in
memory; the refresh token lives in `sessionStorage`, which dies with the tab,
because an enforcement console on a shared district-office machine should not
leave a session behind for whoever sits down next. `logout()` ends the
Keycloak session too, not just the local token.

The role drop-down is gone. It used to let an officer pick their own
jurisdiction, and the API served every district to whoever asked. What the
header shows now is a **label** for what the token already says — editing it
in the browser changes what is drawn and nothing about what is served.

## Two URLs for one Keycloak, and why

| Setting | Value in `docker compose` | What it is |
|---|---|---|
| `OIDC_ISSUER` | `http://localhost:8081/realms/minewatch` | What the token **says**. Must equal the `iss` claim exactly, or every token is rejected. |
| `OIDC_JWKS_URL` | `http://keycloak:8080/realms/minewatch/protocol/openid-connect/certs` | Where the API **fetches** the signing keys. `localhost:8081` does not exist inside a container. |

Conflating these is the classic way this fails: a perfectly valid token, and a
JWKS fetch to an address that is not there. They are different questions —
what was signed, and where the key lives — so they are different settings.

## The request path

    browser -> nginx :5173 -> Kong :8000 -> FastAPI :8000 -> PostgreSQL
                              verifies      verifies again    enforces
                              the token     and sets the      the policies
                                            claims on the
                                            connection

nginx used to proxy `/api/` straight to the API, which made the portal's own
requests the one way in that nobody checked a token on — the gateway guarding
a door beside an open window. It goes through Kong now.

The API verifies a second time rather than trusting a header from upstream:
the gateway will not be the only way in for long (batch jobs, the phase 2
services, anything on the internal network), and a service that refuses
nothing on its own is one misrouted request from serving the whole register.

## One route is open, on purpose

`/api/v1/health` has no jwt plugin. It is a liveness probe: nginx, the
container healthcheck and CI all call it before there is a token to call it
with, and the API answers it with no claims — so the policies show it no rows.
Both halves matter, and `check_gateway.py` asserts both: it answers 200, and
the count in it is 0.

The plugin sits on the **route**, not the service. A service-level plugin
applies to every route the service has, which puts it back on health — and
that is what refused the portal's own probe the first time this was wired up.
`configure_gateway.py` now fails if the jwt plugin is not on `api-v1`, because
the inverted arrangement (guarded health, open data) also loads cleanly.
