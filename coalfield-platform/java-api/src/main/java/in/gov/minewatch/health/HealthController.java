package in.gov.minewatch.health;

import in.gov.minewatch.config.ScopedJdbc;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Status, and what this backend can actually do.
 *
 * <p>The same shape api/main.py answers, because contract/openapi.json holds
 * both to it. "mines" is what THIS CALLER can see rather than what exists:
 * the count comes back through the same policies as everything else, so an
 * unauthenticated probe reads 0. That is the honest number for the question
 * asked, and it is also how you tell at a glance that scoping is on.
 */
@RestController
public class HealthController {

    private final ScopedJdbc db;
    private final String issuer;

    public HealthController(ScopedJdbc db,
                            @Value("${spring.security.oauth2.resourceserver.jwt.issuer-uri:}") String issuer) {
        this.db = db;
        this.issuer = issuer;
    }

    @GetMapping("/api/v1/health")
    public Map<String, Object> health() {
        long mines = 0;
        var rows = db.query("SELECT count(*) AS mines FROM mine_master.mine");
        if (!rows.isEmpty() && rows.get(0).get("mines") instanceof Number n) {
            mines = n.longValue();
        }

        var capabilities = new LinkedHashMap<String, Object>();
        capabilities.put("wms_basemap", true);
        capabilities.put("live_scan", false);
        capabilities.put("live_sweep", false);
        capabilities.put("arbitrary_buffer", false);
        capabilities.put("enforcement_cases", false);
        capabilities.put("case_actor_is_unverified", issuer == null || issuer.isBlank());

        var out = new LinkedHashMap<String, Object>();
        out.put("status", "ok");
        out.put("mines", mines);
        // Named so it is obvious which service answered. Two backends serving
        // one contract is the whole arrangement in D4, and a reply that did
        // not say which one it came from would make a migration impossible to
        // debug.
        out.put("backend", "java (Spring Boot, delivery)");
        out.put("auth", (issuer == null || issuer.isBlank()) ? "disabled" : "keycloak");
        out.put("capabilities", capabilities);
        return out;
    }
}
