package in.gov.minewatch.config;

import in.gov.minewatch.security.Claims;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.List;
import java.util.Map;

/**
 * Every query, with this caller's jurisdiction set on the connection.
 *
 * <p>This is the Java half of what {@code db()} does in {@code api/main.py},
 * and the reason it is a single chokepoint rather than a helper people
 * remember to call: a handler that forgets its WHERE clause is still safe
 * because the filtering is not in the handler at all, it is in
 * {@code db/04_security.sql}. A handler that forgets its CLAIMS would not be,
 * so there is one way to reach the database and it always sets them.
 *
 * <p>IN A TRANSACTION, AND {@code is_local} IS TRUE. {@code set_config(..., true)}
 * scopes the setting to the transaction, so it cannot leak to the next request
 * that borrows the same pooled connection. The Python side passes false
 * because psycopg opens a connection per request and closes it; here the pool
 * is shared, and the same code without the transaction would let one officer's
 * districts persist into another's query.
 *
 * <p>THE DSN MUST BE THE NON-OWNER ROLE. Row-level security does not apply to
 * a table's owner, so connecting as the database owner makes every policy
 * inert while leaving all of this looking correct. {@code check_security.py}
 * asserts that first, and {@code db/00_app_role.sh} creates the role this
 * connects as.
 */
@Component
public class ScopedJdbc {

    private final JdbcTemplate jdbc;
    private final TransactionTemplate tx;

    public ScopedJdbc(JdbcTemplate jdbc, TransactionTemplate tx) {
        this.jdbc = jdbc;
        this.tx = tx;
    }

    /** A query, as the caller the security context names. */
    public List<Map<String, Object>> query(String sql, Object... args) {
        return inScope(() -> jdbc.queryForList(sql, args));
    }

    public <T> List<T> query(String sql, RowMapper<T> mapper, Object... args) {
        return inScope(() -> jdbc.query(sql, mapper, args));
    }

    private <T> T inScope(java.util.function.Supplier<T> work) {
        Claims c = Claims.fromSecurityContext();
        return tx.execute(status -> {
            // query(), not update(). set_config() RETURNS its new value, so
            // JdbcTemplate.update() fails the whole request with "A result
            // was returned when none was expected" — and because that
            // surfaces on an anonymous request, Spring Security translates it
            // into a 401, which reads as an auth problem rather than a SQL
            // one. psycopg does not care, which is why the Python side writes
            // it as a plain execute.
            //
            // SET LOCAL would return nothing, but it cannot be parameterised,
            // and building this string from claim values is precisely the
            // injection this avoids.
            jdbc.query(
                    "SELECT set_config('app.scope', ?, true),"
                            + "       set_config('app.district_ids', ?, true),"
                            + "       set_config('app.sensitive', ?, true)",
                    rs -> null,
                    c.scope(), c.districts(), c.sensitive());
            return work.get();
        });
    }
}
