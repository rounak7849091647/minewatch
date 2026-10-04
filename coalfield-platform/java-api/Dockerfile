# The delivery API image.
#
# Two stages: Maven builds the jar, and a JRE runs it. Shipping the JDK and
# the Maven cache in the runtime image would roughly triple it for nothing —
# a built Spring Boot jar needs a JRE and its own dependencies, which are
# inside the jar.

FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /build

# The POM alone first, so `mvn dependency:go-offline` caches dependencies in
# a layer that only changes when the POM does. Copying the source first would
# re-resolve every dependency on every source edit.
COPY pom.xml .
RUN mvn -B -q dependency:go-offline

COPY src ./src
RUN mvn -B -q package -DskipTests

FROM eclipse-temurin:21-jre-alpine
WORKDIR /app

# Not root. The service reads a database and serves HTTP; it has no reason to
# be able to write to its own image.
RUN addgroup -S app && adduser -S -G app app

COPY --from=build /build/target/minewatch-api-*.jar app.jar
USER app

EXPOSE 8090

# The container's health, not the platform's: this says the process is up and
# answering, which is what the orchestrator needs to decide whether to route
# traffic to it. /api/v1/health is the platform's answer and carries rows.
HEALTHCHECK --interval=10s --timeout=5s --start-period=40s --retries=12 \
    CMD wget -qO- http://localhost:8090/actuator/health/readiness | grep -q UP || exit 1

# MaxRAMPercentage matters in a container: the default heap is a fraction of
# the HOST's RAM unless the JVM reads the cgroup limit. Without it a 512 MB
# container happily sizes a 2 GB heap and is killed by the OOM killer under
# load, which looks like a crash rather than a configuration mistake.
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-jar", "app.jar"]
