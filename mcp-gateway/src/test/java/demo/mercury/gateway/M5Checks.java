package demo.mercury.gateway;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import com.sun.net.httpserver.HttpServer;
import demo.mercury.permission.McpIdentity;
import demo.mercury.permission.PermissionConfigDocument;

import static demo.mercury.gateway.PhaseOneChecks.check;

/** M5-01 and M5-03, synthetic policy source, deterministic time and bounded reads. */
public final class M5Checks {
    public static void main(String[] args) throws Exception {
        var clock = new M2Checks.MutableClock();
        var start = clock.instant();
        var fixture = Path.of("checks/m5/orders.yml");
        String original = Files.readString(fixture);
        var data = new AtomicReference<>(original);
        var reads = new AtomicInteger();
        var bodies = new AtomicInteger();
        var mode = new AtomicInteger(200);
        var http = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        http.createContext("/internal/permissions/current", request -> {
            try (request) {
                reads.incrementAndGet();
                if (!"Bearer synthetic".equals(request.getRequestHeaders().getFirst("Authorization"))) {
                    request.sendResponseHeaders(401, -1);
                    return;
                }
                byte[] bytes = data.get().getBytes(StandardCharsets.UTF_8);
                String tag = PermissionConfigDocument.entityTag(bytes);
                request.getResponseHeaders().set("ETag", tag);
                if (mode.get() != 200) {
                    request.sendResponseHeaders(mode.get(), -1);
                } else if (tag.equals(request.getRequestHeaders().getFirst("If-None-Match"))) {
                    request.sendResponseHeaders(304, -1);
                } else {
                    bodies.incrementAndGet();
                    request.sendResponseHeaders(200, bytes.length);
                    request.getResponseBody().write(bytes);
                }
            }
        });
        http.start();
        try {
            var app = new McpGatewayApplication();
            String url = "http://127.0.0.1:" + http.getAddress().getPort();
            var source = app.permissionProvider("ADMIN", fixture.toString(), "public", url, "synthetic");
            var policy = new PermissionPolicy(source, "public", "ADMIN", "local", 1000, clock);
            var local = new PermissionPolicy(app.permissionProvider("XINGYUN", fixture.toString(), "public", url, ""),
                    "public", "XINGYUN", "local", 1000, clock);
            check(!policy.status().effective() && local.status().effective(), "cold start switched source");
            var restart = new PermissionPolicy(new LocalPermissionProvider(fixture.toString(), "public"),
                    "public", "XINGYUN", "local", 1000, clock, 2);
            check(!restart.status().effective() && restart.status().loadedVersion() == 0
                    && "BELOW_MINIMUM_VERSION".equals(restart.status().lastFailure()), "restart floor");
            mode.set(304);
            policy.poll();
            check(!policy.status().effective(), "unprovable 304 accepted");
            mode.set(200);
            policy.poll();
            check(policy.status().effective() && local.current().config().equals(policy.current().config()),
                    "ADMIN load or source mismatch: " + policy.status().syncResult());
            clock.now = start.plusMillis(500);
            policy.poll();
            check(bodies.get() == 1 && reads.get() == 3 && policy.status().confirmedAt().equals(clock.now), "ETag");
            var confirmed = policy.current();
            var catalog = new PhaseOneChecks.MockGateway().catalog();
            var ref = new ToolCatalog.ToolRef("mercury-orders", "queryOrder");
            catalog.allow(ref, true);
            var id = new McpIdentity("buyer", "orders", Set.of("reader"), "order-demo");
            var inFlight = policy.access(catalog);
            for (int i = 0; i < 100; i++) {
                check(policy.access(catalog).allows(id, ref.gatewayName()), "denied");
                check(!policy.access(catalog).allows(McpIdentity.applicationOnly("other-demo"), ref.gatewayName()),
                        "implicit grant");
            }
            check(reads.get() == 3 && policy.status().sourceReads() == 3, "inline source I/O");
            data.set(original.replace("order-demo", "untrusted"));
            clock.now = start.plusMillis(900);
            policy.poll();
            policy.poll();
            check(policy.current() == confirmed && "VERSION_CONTENT_CONFLICT".equals(policy.status().lastFailure()),
                    "conflicting body or subsequent 304 renewed lease");
            data.set(original);
            mode.set(304);
            policy.poll();
            check(policy.current() == confirmed, "mismatched validator renewed lease");
            mode.set(503);
            policy.poll();
            int count = reads.get();
            policy.poll();
            check(reads.get() == count && policy.status().effective(), "backoff");
            clock.now = start.plusMillis(1500);
            check(!policy.access(catalog).allows(id, ref.gatewayName()), "stale source");
            mode.set(200);
            policy.poll();
            check(policy.status().effective() && policy.current().loadedAt().equals(confirmed.loadedAt()), "recovery");
            data.set(original.replace("\"version\": 1", "\"version\": 2").replace("order-demo", "untrusted"));
            policy.poll();
            check(!policy.access(catalog).allows(id, ref.gatewayName()) && inFlight.version() == 1
                    && inFlight.allows(id, ref.gatewayName()), "in-flight version");
            data.set(original);
            policy.poll();
            check(policy.current().version() == 2 && "NON_ADVANCING_VERSION".equals(policy.status().lastFailure()),
                    "rollback");
            // M7-C: actual bounded HTTP reader, independent from the draft upload limit.
            int limit = PermissionConfigDocument.MAX_BYTES;
            String newer = original.replace("\"version\": 1", "\"version\": 3");
            for (int size : new int[]{17000, limit, limit + 1}) {
                data.set(newer + " ".repeat(size - newer.getBytes(StandardCharsets.UTF_8).length));
                policy.poll();
                check(policy.current().version() == 3 && policy.status().effective(), "JSON size " + size);
                check(size > limit ? "POLICY_TOO_LARGE".equals(policy.status().lastFailure())
                        : policy.status().lastFailure() == null, "bounded HTTP read");
                System.out.println("M7C HTTP bytes=" + size + " result=" + policy.status().syncResult());
            }
            var retained = policy.current();
            for (var entry : java.util.Map.of(
                    "{", "INVALID_JSON",
                    newer.replaceFirst("mercury-orders", "different"), "UNKNOWN_ASSET",
                    newer.replaceFirst("DEPARTMENT", "NO_SUCH_TYPE"), "INVALID_SUBJECT_TYPE",
                    newer.replaceFirst("\"version\": 3", "\"version\": 4, \"expiresAt\": \"2020-01-01T00:00:00Z\""), "POLICY_EXPIRED"
            ).entrySet()) {
                data.set(entry.getKey());
                policy.poll();
                check(policy.current() == retained && entry.getValue().equals(policy.status().lastFailure()), entry.getValue());
                System.out.println("M7C HTTP rejected=" + policy.status().lastFailure());
            }
            data.set(newer);
            policy.poll();
            check(policy.status().lastFailure() == null && policy.current().tools() == retained.tools(), "HTTP recovered");
            check(reads.get() == policy.status().sourceReads(), "poll count");
            System.out.println("M7C HTTP reads=" + reads.get() + " bodies=" + bodies.get()
                    + " sourceReads=" + policy.status().sourceReads());
            for (var type : demo.mercury.permission.Grant.SubjectType.values()) {
                String subject = switch (type) {
                    case USER -> "buyer";
                    case ROLE -> "reader";
                    case DEPARTMENT -> "orders";
                    case APPLICATION -> "order-demo";
                };
                var pair = type == demo.mercury.permission.Grant.SubjectType.APPLICATION
                        ? McpIdentity.applicationOnly("order-demo") : id;
                var rule = new demo.mercury.permission.Grant(retained.config().assets().get(0).asset(),
                        "order-demo", type, subject, start, start.plusSeconds(1), true);
                check(!rule.matches(pair, start.minusNanos(1)) && rule.matches(pair, start)
                        && rule.matches(pair, start.plusSeconds(1).minusNanos(1))
                        && !rule.matches(pair, start.plusSeconds(1)), "interval " + type);
                System.out.println("M7C interval=" + type + " [from,until)");
            }
            try {
                app.permissionProvider("UNKNOWN", "", "public", url, "synthetic");
                throw new AssertionError("fallback");
            } catch (IllegalArgumentException expected) {
                check(local.status().mode().equals("XINGYUN"), "mode");
            }
        } finally {
            http.stop(0);
        }
    }
}
