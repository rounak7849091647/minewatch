package in.gov.minewatch;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * The MineWatch delivery API (DECISIONS.md D4).
 *
 * <p>This serves the routes that have MOVED from api/ (FastAPI). Everything
 * else still goes to the Python service, and Kong decides which is which by
 * path prefix — so moving a route back is a gateway change, not a deploy.
 */
@SpringBootApplication
public class Application {
    public static void main(String[] args) {
        SpringApplication.run(Application.class, args);
    }
}
