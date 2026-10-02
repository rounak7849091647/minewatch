package in.gov.minewatch.ref;

import in.gov.minewatch.config.ScopedJdbc;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Reference data: the first group of routes to move from api/ to Java.
 *
 * <p>WHY THESE SEVEN FIRST. They are the dullest endpoints in the contract,
 * and that is the point. What is being proved by the first migration is not
 * that Java can run SQL; it is that a Java request carries its jurisdiction
 * onto the connection so {@code db/04_security.sql}'s policies apply to it.
 * {@code /ref/states} and {@code /ref/companies} count mines through those
 * policies, so a Field Officer sees different numbers from an Executive —
 * which makes them a scoping test wearing a reference-data costume.
 *
 * <p>THE SQL IS COPIED FROM {@code api/main.py} DELIBERATELY, character for
 * character where it can be. These are not two implementations of a
 * requirement; this is the same query moved, and the frozen response shapes
 * in {@code contract/openapi.json} hold both to the same answer. Where the
 * two diverge, {@code contract.py check --base} says so, and the Python one
 * is right until a decision says otherwise.
 */
@RestController
@RequestMapping("/api/v1/ref")
public class ReferenceController {

    private final ScopedJdbc db;

    public ReferenceController(ScopedJdbc db) {
        this.db = db;
    }

    @GetMapping("/states")
    public List<Map<String, Object>> states() {
        return db.query("""
                SELECT s.id, s.name, s.code, s.authority, count(m.id) AS mines
                FROM mine_master.state s
                LEFT JOIN mine_master.district d ON d.state_id = s.id
                LEFT JOIN mine_master.mine m     ON m.district_id = d.id
                GROUP BY s.id, s.name, s.code, s.authority ORDER BY s.name
                """);
    }

    @GetMapping("/districts")
    public List<Map<String, Object>> districts() {
        return db.query("""
                SELECT d.id, d.name, d.code, d.state_id, s.name AS state
                FROM mine_master.district d
                JOIN mine_master.state s ON s.id = d.state_id
                ORDER BY s.name, d.name
                """);
    }

    @GetMapping("/minerals")
    public List<Map<String, Object>> minerals() {
        return db.query("""
                SELECT mn.id, mn.name, mn.category, mn.unit, mn.density_t_per_m3,
                       mn.quality_label, mn.quality_unit, mn.royalty_basis,
                       mn.royalty_pct, mn.royalty_rate, mn.cess_per_unit,
                       mn.sr_viable, mn.sr_marginal, count(m.id) AS mines
                FROM mine_master.mineral mn
                LEFT JOIN mine_master.mine m ON m.mineral_id = mn.id
                GROUP BY mn.id ORDER BY mines DESC, mn.name
                """);
    }

    @GetMapping("/areas")
    public List<Map<String, Object>> areas() {
        return db.query("""
                SELECT a.id, a.name, a.code, c.name AS coalfield,
                       c.name AS field, c.field_type, s.name AS state,
                       d.name AS hq_district
                FROM mine_master.area a
                JOIN mine_master.mining_field c ON c.id = a.mining_field_id
                LEFT JOIN mine_master.state s    ON s.id = c.state_id
                LEFT JOIN mine_master.district d ON d.id = a.hq_district_id
                ORDER BY a.name
                """);
    }

    @GetMapping("/grades")
    public List<Map<String, Object>> grades() {
        // A band is meaningless without its unit: 4.2 is a specific gravity,
        // 4200 is kcal/kg. Missing, the portal renders "undefined" where the
        // unit belongs.
        return db.query("""
                SELECT g.id, g.code, g.quality_min, g.quality_max, g.basic_price,
                       mn.name AS mineral, mn.quality_unit, mn.quality_label
                FROM mine_master.mineral_grade g
                JOIN mine_master.mineral mn ON mn.id = g.mineral_id
                ORDER BY g.quality_max DESC
                """);
    }

    @GetMapping("/companies")
    public List<Map<String, Object>> companies() {
        return db.query("""
                SELECT c.id, c.name, c.company_type, count(m.id) AS mines
                FROM mine_master.company c
                LEFT JOIN mine_master.mine m ON m.company_id = c.id
                GROUP BY c.id, c.name, c.company_type ORDER BY mines DESC
                """);
    }

    @GetMapping("/roles")
    public List<Map<String, Object>> roles() {
        return db.query("""
                SELECT u.id, u.username, u.full_name, r.name AS role,
                       u.district_id, u.area_id
                FROM governance.app_user u
                JOIN governance.app_role r ON r.id = u.role_id
                ORDER BY u.id
                """);
    }
}
