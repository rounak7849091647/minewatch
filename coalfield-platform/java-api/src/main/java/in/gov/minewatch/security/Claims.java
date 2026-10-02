package in.gov.minewatch.security;

import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;

/**
 * What the database is told about this request.
 *
 * <p>THE THREE STRINGS ARE THE WHOLE SECURITY MODEL. {@code db/04_security.sql}
 * writes its row-level policies against {@code app.scope},
 * {@code app.district_ids} and {@code app.sensitive}, read back with
 * {@code current_setting()}. A connection that does not set them reads
 * nothing, which is the safe failure: a service that forgets its claims shows
 * an empty register rather than somebody else's districts.
 *
 * <p>THEY ARE NORMALISED HERE, not where they are used, and the normalisation
 * matches {@code api/identity.py} exactly — same defaults, same lowercase
 * comparison for the boolean. The policies compare against literal strings, so
 * "True" and "true" are not the same answer, and a second service normalising
 * differently would be a second security model.
 *
 * <p>Claim names come from the Keycloak realm: {@code mw_scope},
 * {@code mw_districts}, {@code mw_sensitive}. {@code check_gateway.py} asserts
 * the realm issues them and this reads the same three.
 */
public record Claims(String scope, String districts, String sensitive, String user) {

    /** What an unauthenticated request gets: access to nothing. */
    public static final Claims NONE = new Claims("none", "", "false", null);

    public static Claims fromSecurityContext() {
        var auth = SecurityContextHolder.getContext().getAuthentication();
        if (!(auth instanceof JwtAuthenticationToken token)) {
            return NONE;
        }
        return fromJwt(token.getToken());
    }

    public static Claims fromJwt(Jwt jwt) {
        if (jwt == null) {
            return NONE;
        }
        String scope = string(jwt, "mw_scope", "none");
        String districts = string(jwt, "mw_districts", "");
        // Anything that is not exactly "true", case-insensitively, is false.
        // Defaulting the other way would hand subsidence and eco-sensitive
        // layers to a token that simply omitted the claim.
        String sensitive = "true".equalsIgnoreCase(string(jwt, "mw_sensitive", "")) ? "true" : "false";
        String user = string(jwt, "preferred_username", null);
        return new Claims(scope, districts, sensitive, user);
    }

    private static String string(Jwt jwt, String name, String fallback) {
        Object v = jwt.getClaim(name);
        if (v == null) {
            return fallback;
        }
        String s = String.valueOf(v);
        return s.isEmpty() && fallback != null ? fallback : s;
    }
}
