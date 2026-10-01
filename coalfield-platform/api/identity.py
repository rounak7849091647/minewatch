"""
Who is asking, and what the database is told about them.

The chain this closes:

    Keycloak issues mw_scope / mw_districts / mw_sensitive
      -> Kong verifies the signature at the gateway
        -> this module verifies it again, here, and puts the claims in a
           ContextVar
          -> api.main.db() copies them into app.scope / app.district_ids /
             app.sensitive on the connection
            -> db/04_security.sql's row-level policies do the enforcing

VERIFYING TWICE IS NOT REDUNDANT. The gateway is one way in today; it will
not be the only one for long (batch jobs, the phase 2 Spring Boot services,
anything on the internal network). A service that trusts a header because
something upstream promised to check it is one misrouted request away from
serving the whole register. The cost here is a cached JWKS fetch.

WHAT HAPPENS WITH NO ISSUER CONFIGURED. OIDC_ISSUER unset means development:
the preview stack, the CI job that runs this API against a bare PostGIS with
no Keycloak in sight, and a laptop. The session then gets full scope, and
/api/v1/health reports "auth": "disabled" so that a deployment which has lost
its issuer says so out loud in the first thing anyone curls, rather than
quietly serving every district to everyone.
"""

import os
from contextvars import ContextVar
from typing import Optional

ISSUER = os.environ.get("OIDC_ISSUER", "").rstrip("/")
ENABLED = bool(ISSUER)

# The issuer is what the token SAYS (the URL the browser logged in against,
# http://localhost:8081/...), and it has to match the `iss` claim exactly or
# every token is rejected. The keys have to be FETCHED, and from inside a
# container that URL is not reachable -- Keycloak is http://keycloak:8080
# there. Two different things, so two settings; conflating them is the
# classic way this fails, with a valid token and an unreachable JWKS.
JWKS_URL = os.environ.get(
    "OIDC_JWKS_URL", f"{ISSUER}/protocol/openid-connect/certs" if ISSUER else "")

# Scope as the database reads it. 'none' is the safe direction to fail in:
# governance.current_scope() returns it when app.scope is unset, and every
# policy in 04_security.sql then allows nothing.
NO_CLAIMS = {"scope": "none", "districts": "", "sensitive": "false", "user": None}
DEV_CLAIMS = {"scope": "all", "districts": "", "sensitive": "true", "user": "dev"}

# Health is a liveness probe -- the container's own healthcheck calls it --
# and FastAPI's docs describe the surface without exposing a row of it.
OPEN_PATHS = {"/api/v1/health", "/openapi.json", "/docs", "/redoc",
              "/docs/oauth2-redirect"}

claims_var: ContextVar[dict] = ContextVar("claims", default=None)

_jwks = None


def _jwk_client():
    global _jwks
    if _jwks is None:
        from jwt import PyJWKClient
        _jwks = PyJWKClient(JWKS_URL, cache_keys=True)
    return _jwks


def verify(token: str) -> dict:
    """Decoded claims, or raise. Signature, issuer and expiry are checked."""
    import jwt
    key = _jwk_client().get_signing_key_from_jwt(token).key
    return jwt.decode(
        token, key, algorithms=["RS256"], issuer=ISSUER,
        # Keycloak puts the client in azp and leaves aud as 'account'; the
        # audience this API cares about is established by the issuer plus the
        # signature, so checking aud here would only reject valid tokens.
        options={"verify_aud": False, "require": ["exp", "iss"]},
    )


def claims_from_token(token: str) -> dict:
    c = verify(token)
    districts = c.get("mw_districts") or ""
    return {
        # An officer whose token carries no scope claim gets 'none', not a
        # default of convenience.
        "scope": c.get("mw_scope") or "none",
        "districts": ",".join(str(d).strip() for d in districts.split(",") if str(d).strip()),
        "sensitive": "true" if str(c.get("mw_sensitive", "")).lower() == "true" else "false",
        "user": c.get("preferred_username"),
        "roles": (c.get("realm_access") or {}).get("roles") or [],
    }


def session_claims() -> dict:
    """What db() should tell PostgreSQL about this request."""
    got = claims_var.get()
    if got is not None:
        return got
    return DEV_CLAIMS if not ENABLED else NO_CLAIMS


def bearer(request) -> Optional[str]:
    head = request.headers.get("authorization") or ""
    if head.lower().startswith("bearer "):
        return head[7:].strip() or None
    return None


def install(app):
    """Attach the middleware. A no-op surface when OIDC_ISSUER is unset."""
    from fastapi.responses import JSONResponse

    @app.middleware("http")
    async def resolve_identity(request, call_next):
        if not ENABLED:
            claims_var.set(DEV_CLAIMS)
            return await call_next(request)

        token = bearer(request)
        if token:
            try:
                claims_var.set(claims_from_token(token))
            except Exception as e:                          # noqa: BLE001
                # A token that does not verify is an error, on every path.
                # Falling through to "no claims" would turn a tampered token
                # into an empty map, which reads as a data problem.
                return JSONResponse(
                    {"detail": f"token rejected: {type(e).__name__}"}, status_code=401)
        elif request.url.path in OPEN_PATHS:
            claims_var.set(NO_CLAIMS)
        else:
            return JSONResponse({"detail": "authentication required"}, status_code=401)
        return await call_next(request)
