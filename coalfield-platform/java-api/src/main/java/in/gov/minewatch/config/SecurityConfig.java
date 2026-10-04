package in.gov.minewatch.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;

/**
 * Who may call what.
 *
 * <p>The gateway already verifies the token's signature, and this verifies it
 * again. That is deliberate and matches api/identity.py: the gateway guards
 * the front door, and a service that assumed it was the only way in would be
 * an open window beside it. nginx used to proxy straight to the API and that
 * is exactly what it was.
 *
 * <p>Health is open because it is a liveness probe: the portal's nginx, the
 * CI stack job and anything watching the deployment call it before there is a
 * token to call it with. It carries no rows — with no claims set, the
 * policies show it nothing — so "open" costs nothing here.
 */
@Configuration
public class SecurityConfig {

    @Bean
    SecurityFilterChain filterChain(HttpSecurity http) throws Exception {
        http
            .csrf(csrf -> csrf.disable())
            .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
            .authorizeHttpRequests(a -> a
                .requestMatchers(HttpMethod.GET, "/api/v1/health").permitAll()
                .requestMatchers("/actuator/health/**").permitAll()
                .anyRequest().authenticated())
            .oauth2ResourceServer(o -> o.jwt(Customizer.withDefaults()));
        return http.build();
    }
}
