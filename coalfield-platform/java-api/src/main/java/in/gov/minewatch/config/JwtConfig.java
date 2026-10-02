package in.gov.minewatch.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.oauth2.core.OAuth2TokenValidator;
import org.springframework.security.oauth2.jwt.*;

/**
 * Where the signing keys come from, and what issuer is accepted.
 *
 * <p>Kong already verified this signature. Verifying it again is the same
 * belt-and-braces api/identity.py applies: the gateway guards the front door,
 * and a service that trusted the gateway to be the only way in would be an
 * open window beside it.
 *
 * <p>The issuer is checked EXPLICITLY rather than inferred from a discovery
 * document, because the address the token names and the address this
 * container can reach are different — see application.yml. Dropping the
 * issuer check because the two differ would accept a correctly-signed token
 * from any realm the same Keycloak hosts.
 */
@Configuration
public class JwtConfig {

    @Bean
    JwtDecoder jwtDecoder(@Value("${spring.security.oauth2.resourceserver.jwt.jwk-set-uri:}") String jwks,
                          @Value("${minewatch.issuer:}") String issuer) {
        if (jwks == null || jwks.isBlank()) {
            // No key source means no verifiable token. Returning a decoder
            // that refuses everything is safer than one that accepts
            // anything, and /api/v1/health reports auth: disabled so the
            // state is visible rather than guessed at.
            return token -> {
                throw new JwtException("no JWKS configured; set OIDC_JWKS_URL");
            };
        }
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withJwkSetUri(jwks).build();
        OAuth2TokenValidator<Jwt> validator = (issuer == null || issuer.isBlank())
                ? JwtValidators.createDefault()
                : JwtValidators.createDefaultWithIssuer(issuer);
        decoder.setJwtValidator(validator);
        return decoder;
    }
}
