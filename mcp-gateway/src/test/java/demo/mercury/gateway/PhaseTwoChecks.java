package demo.mercury.gateway;

import static demo.mercury.gateway.PhaseOneChecks.check;
import static demo.mercury.gateway.PhaseOneChecks.client;
import static demo.mercury.gateway.PhaseOneChecks.denied;
import static demo.mercury.gateway.PhaseOneChecks.listed;

import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Set;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;

/** 真实本地 Admin HTTP 和文件 H2，MCP 工具由 Phase 1 夹具提供。 */
public final class PhaseTwoChecks {
    private static final String RESEARCH = DemoTools.RESEARCH.gatewayName();
    private static final String CUSTOMER = DemoTools.CUSTOMER.gatewayName();
    private static final String CHILD = java.util.UUID.randomUUID().toString();
    private static final String TOKEN = java.util.UUID.randomUUID().toString();
    private static final String EDITOR = java.util.UUID.randomUUID().toString();
    private static final String REVIEWER = java.util.UUID.randomUUID().toString();
    private static final String KEY = java.util.UUID.randomUUID().toString();
    private static final String ADMIN = "/api/admin/policy";
    private static final String INTERNAL = "/internal/permissions/current";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HttpClient HTTP = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(1)).build();
    private static final String BASE = """
            {
              "schemaVersion":1, "version":99,
              "servers":[
                {"namespace":"public","name":"mercury-research","tools":[{"name":"queryResult","exposure":true,
                  "permission":{"applications":["mercury-demo"],"departments":["research"],"roles":["mcp-admin"],"users":[]}}]},
                {"namespace":"public","name":"mercury-customer","tools":[{"name":"queryCustomer","exposure":true,
                  "permission":{"applications":["mercury-demo"],"departments":["customer"],"roles":["mcp-admin"],"users":[]}}]}
              ]
            }
            """;

    public static void main(String[] args) throws Exception {
        var path = Files.createTempDirectory("mercury-phase-two-");
        int adminPort;
        try (var reserve = new ServerSocket()) {
            reserve.bind(new InetSocketAddress("127.0.0.1", 0));
            adminPort = reserve.getLocalPort();
        }
        String url = "http://127.0.0.1:" + adminPort;
        String hidden = BASE.replace("\"queryResult\",\"exposure\":true", "\"queryResult\",\"exposure\":false");
        var directory = fixture();
        fixtureUrl = "http://127.0.0.1:" + directory.getAddress().getPort();
        Process adminProcess = null;
        Path adminLog = path.resolve("admin.log");
        try (var gateway = gateway("ADMIN", url)) {
            var policy = gateway.getBean(PermissionPolicy.class);
            int port = gateway.getWebServer().getPort();
            try (var research = client(port, "research"); var customer = client(port, "customer");
                    var admin = client(port, "admin")) {
                listed(admin, Set.of());
                denied(admin, RESEARCH, -32001);
                check(policy.current().version() == 0, "ADMIN cold start must deny");

                adminProcess = admin(Path.of(args[0]), path, adminPort, adminLog);
                ready(url, adminProcess);
                status(url, INTERNAL, "GET", TOKEN, null, 401);
                status(url, ADMIN + "/draft", "GET", KEY, null, 401);
                status(url, "/api/admin/me", "GET", "admin-token", null, 401);
                status(url, "/api/admin/me", "GET", EDITOR, null, 200);
                status(url, INTERNAL, "GET", REVIEWER, null, 401);
                seed(url);
                emptyDirectory = true;
                status(url, "/api/admin/sync", "POST", TOKEN, null, 200);
                var saved = JSON.readTree(status(url, "/api/admin/servers", "GET", TOKEN, null, 200));
                check(saved.size() == 2, "offline definitions retained");
                for (var row : saved) {
                    check(!row.path("discovered").asBoolean(true) && row.hasNonNull("department"), "owner retained");
                }
                emptyDirectory = false;
                status(url, "/api/admin/sync", "POST", TOKEN, null, 200);
                check(JSON.readTree(status(url, "/api/admin/servers", "GET", TOKEN, null, 200)).size() == 2,
                        "rediscovery must be idempotent");
                long first = draft(url, BASE);
                status(url, ADMIN + "/draft?expectedRevision=0", "PUT", TOKEN, BASE, 409);
                status(url, ADMIN + "/publish?draftRevision=" + first, "POST", TOKEN, null, 409);
                status(url, INTERNAL, "GET", KEY, null, 404);
                listed(admin, Set.of());
                check(publish(url, first) == 1, "first server-owned version");
                awaitVersion(policy, 1);
                listed(research, Set.of(RESEARCH));
                listed(customer, Set.of(CUSTOMER));
                listed(admin, Set.of(RESEARCH, CUSTOMER));
                check(!PhaseOneChecks.call(research, RESEARCH).isError(), "published v1 permitted call");

                long second = draft(url, hidden);
                check(JSON.readTree(status(url, INTERNAL, "GET", KEY, null, 200)).path("version").asLong() == 1,
                        "draft does not reach provider");
                listed(research, Set.of(RESEARCH));
                check(!PhaseOneChecks.call(research, RESEARCH).isError(), "draft must not revoke");
                status(url, ADMIN + "/publish?draftRevision=" + first, "POST", TOKEN, null, 409);
                check(publish(url, second) == 2 && publish(url, second) == 2, "publish and retry");
                awaitVersion(policy, 2);
                listed(research, Set.of());
                listed(customer, Set.of(CUSTOMER));
                listed(admin, Set.of(CUSTOMER));
                denied(admin, RESEARCH, -32001);
                status(url, ADMIN + "/draft?expectedRevision=" + second, "PUT", TOKEN, BASE.replace("true", "\"true\""), 422);
                check(JSON.readTree(status(url, ADMIN + "/versions", "GET", TOKEN, null, 200)).size() == 2,
                        "published history");
                status(url, ADMIN + "/versions/1", "GET", TOKEN, null, 200);

                long third = draft(url, BASE);
                stop(adminProcess);
                adminProcess = null;
                checkUnavailable(url);
                // Give the real scheduled loader time to experience a refused connection.
                Thread.sleep(350);
                check(policy.current().version() == 2, "Admin outage retains v2");
                listed(admin, Set.of(CUSTOMER));
                denied(admin, RESEARCH, -32001);
                check(!PhaseOneChecks.call(customer, CUSTOMER).isError(), "previous allowed call survives outage");

                var mock = HttpServer.create(new InetSocketAddress("127.0.0.1", adminPort), 0);
                mock.createContext(INTERNAL, exchange -> {
                    byte[] body = BASE.replace("\"schemaVersion\":1", "\"schemaVersion\":2")
                            .getBytes(StandardCharsets.UTF_8);
                    try (exchange) {
                        exchange.sendResponseHeaders(200, body.length);
                        exchange.getResponseBody().write(body);
                    }
                });
                mock.start();
                try {
                    for (int attempt = 0; attempt < 3; attempt++) {
                        policy.refresh();
                    }
                    check(policy.current().version() == 2, "invalid HTTP payload retained v2");
                    denied(admin, RESEARCH, -32001);
                } finally {
                    mock.stop(0);
                }

                try (var local = gateway("XINGYUN", url);
                        var localResearch = client(local.getWebServer().getPort(), "research");
                        var localCustomer = client(local.getWebServer().getPort(), "customer");
                        var localAdmin = client(local.getWebServer().getPort(), "admin")) {
                    listed(localResearch, Set.of(RESEARCH));
                    listed(localCustomer, Set.of(CUSTOMER));
                    listed(localAdmin, Set.of(RESEARCH, CUSTOMER));
                    check(!PhaseOneChecks.call(localResearch, RESEARCH).isError(), "local call during outage");
                    denied(localCustomer, RESEARCH, -32001);
                    adminProcess = admin(Path.of(args[0]), path, adminPort, path.resolve("admin-restart.log"));
                    ready(url, adminProcess);
                    check(JSON.readTree(status(url, ADMIN + "/draft", "GET", TOKEN, null, 200))
                            .path("revision").asLong() == third, "draft survives H2 restart");
                    check(JSON.readTree(status(url, ADMIN + "/current", "GET", TOKEN, null, 200))
                            .path("version").asLong() == 2, "published pointer survives restart");
                    check(publish(url, third) == 3, "sequence survives restart");
                    awaitVersion(policy, 3);
                    listed(research, Set.of(RESEARCH));
                    listed(customer, Set.of(CUSTOMER));
                    listed(admin, Set.of(RESEARCH, CUSTOMER));
                    var localSnapshot = local.getBean(PermissionPolicy.class).access(local.getBean(ToolCatalog.class));
                    for (String identity : PermissionPolicy.IDENTITIES) {
                        for (String tool : Set.of(RESEARCH, CUSTOMER)) {
                            check(localSnapshot.allows(PhaseOneChecks.identity(identity), tool) == policy.access(gateway.getBean(ToolCatalog.class)).allows(PhaseOneChecks.identity(identity), tool),
                                    "provider parity " + identity + " " + tool);
                        }
                    }
                    check(!PhaseOneChecks.call(research, RESEARCH).isError(), "same ADMIN client restored");
                    denied(customer, RESEARCH, -32001);
                }
            }
            transferChecks(url);
        } finally {
            try {
                stop(adminProcess);
            } finally {
                directory.stop(0);
            }
            System.out.println("Local H2 and Admin logs: " + path);
        }
        System.out.println("PHASE_2_CHECKS PASS");
    }

    private static ServletWebServerApplicationContext gateway(String mode, String url) {
        var application = new SpringApplication(PhaseOneChecks.MockGateway.class);
        application.setWebApplicationType(WebApplicationType.SERVLET);
        application.addInitializers(context -> context.getBeanFactory().registerSingleton("testProvider",
                new McpGatewayApplication().permissionProvider(mode, "", "public", url, KEY)));
        return (ServletWebServerApplicationContext) application.run("--spring.config.name=phase-two-offline",
                "--server.address=127.0.0.1", "--server.port=0", "--spring.ai.mcp.server.enabled=false",
                "--spring.ai.alibaba.mcp.gateway.enabled=false", "--spring.ai.alibaba.mcp.gateway.registry=mock",
                "--mercury.mcp.permission.mode=" + mode);
    }

    private static String fixtureUrl;
    private static volatile boolean emptyDirectory;
    private static volatile String fixtureStatus;

    private static void transferChecks(String url) throws Exception {
        String path = "/api/admin/servers/mercury-research/owner";
        String transfer = "{\"department\":\"customer\",\"owner\":\"fixture\"}";
        status(url, path, "PUT", TOKEN, transfer, 409);
        long revision = draft(url, "{\"schemaVersion\":2,\"version\":1,\"assets\":[],\"grants\":[]}");
        check(publish(url, revision) == 4, "close policy");
        var raw = request(url, INTERNAL, "GET", KEY, null);
        var confirmed = java.time.Instant.now();
        var snapshot = JSON.createObjectNode().put("environment","local").put("namespace","public")
                .put("mode","ADMIN").put("loadedVersion",4).put("effective",true)
                .put("publishedAt",JSON.readTree(raw.body()).get("publishedAt").asText())
                .put("validator",raw.headers().firstValue("ETag").orElseThrow())
                .put("syncResult","IN_SYNC").put("confirmedAt",confirmed.toString())
                .put("validUntil",confirmed.plusSeconds(60).toString());
        for (var bad : java.util.List.of(snapshot.deepCopy().put("namespace","elsewhere"),
                snapshot.deepCopy().put("mode","XINGYUN"), snapshot.deepCopy().put("environment","other"),
                snapshot.deepCopy().put("validator","different"), snapshot.deepCopy().put("loadedVersion",3),
                snapshot.deepCopy().put("effective",false), snapshot.deepCopy().put("validUntil","invalid"),
                snapshot.deepCopy().put("validUntil",confirmed.minusSeconds(1).toString()),
                snapshot.deepCopy().put("lastFailure","ADMIN_UNAVAILABLE"))) {
            fixtureStatus = bad.toString();
            status(url, path, "PUT", TOKEN, transfer, 409);
            status(url, "/api/admin/tools/mercury-research/queryResult/review", "POST", TOKEN,
                    "{\"approved\":false}", 409);
        }
        fixtureStatus = snapshot.toString();
        status(url, path, "PUT", TOKEN, transfer, 200);
    }


    private static HttpServer fixture() throws Exception {
        var http = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        http.createContext("/", exchange -> {
            var uri = exchange.getRequestURI();
            String name = uri.toString().contains("research") ? "mercury-research" : "mercury-customer";
            String tool = name.endsWith("research") ? "queryResult" : "queryCustomer";
            String body = uri.getPath().endsWith("permission-status")
                    ? "{\"mode\":\"ADMIN\",\"environment\":\"local\",\"namespace\":\"public\"}"
                    : uri.getPath().endsWith("list") ? """
                    {"code":0,"data":{"pagesAvailable":1,"pageItems":[
                    {"id":"research","name":"mercury-research"},{"id":"customer","name":"mercury-customer"}]}}
                    """ : """
                    {"code":0,"data":{"name":"%s","namespaceId":"public","toolSpec":{"tools":[
                    {"name":"%s","inputSchema":{"type":"object"}}]}}}
                    """.formatted(name, tool);
            if (fixtureStatus != null && uri.getPath().endsWith("permission-status")) body = fixtureStatus;
            if (emptyDirectory && uri.getPath().endsWith("list")) {
                body = "{\"code\":0,\"data\":{\"pagesAvailable\":0,\"pageItems\":[]}}";
            }
            try (exchange) {
                var bytes = body.getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().set("Content-Type", "application/json");
                exchange.sendResponseHeaders(200, bytes.length);
                exchange.getResponseBody().write(bytes);
            }
        });
        http.start();
        return http;
    }

    private static void seed(String url) throws Exception {
        status(url, "/api/admin/sync", "POST", TOKEN, null, 200);
        for (String dept : Set.of("customer", "research")) {
            status(url, "/api/admin/servers/mercury-" + dept + "/owner", "PUT", TOKEN,
                    "{\"department\":\"" + dept + "\",\"owner\":\"fixture\"}", 200);
            String name = dept.equals("research") ? "queryResult" : "queryCustomer";
            String review = "/api/admin/tools/mercury-" + dept + "/" + name + "/review";
            String approve = "{\"approved\":true}";
            status(url, review, "POST", EDITOR, approve, 403);
            if (dept.equals("customer")) status(url, review, "POST", REVIEWER, approve, 403);
            status(url, review, "POST", dept.equals("research") ? REVIEWER : TOKEN, approve, 200);
        }
    }

    private static Process admin(Path jar, Path folder, int port, Path log) throws Exception {
        var java = Path.of(System.getProperty("java.home"), "bin", "java").toString();
        var process = new ProcessBuilder(java, "-XX:ActiveProcessorCount=2", "-Dmercury.m5.child=" + CHILD,
                "-jar", jar.toAbsolutePath().toString(), "--spring.application.admin.enabled=true",
                "--server.port=" + port, "--spring.datasource.url=jdbc:h2:file:"
                        + folder.resolve("db").toAbsolutePath().toString().replace('\\', '/')
                        + ";DB_CLOSE_ON_EXIT=FALSE;WRITE_DELAY=0");
        process.environment().put("MERCURY_ADMIN_TOKEN", TOKEN);
        process.environment().put("MERCURY_RESEARCH_EDITOR_TOKEN", EDITOR);
        process.environment().put("MERCURY_RESEARCH_REVIEWER_TOKEN", REVIEWER);
        process.environment().put("MERCURY_CATALOG_KEY", "fixture-catalog");
        process.environment().put("MERCURY_ADMIN_NACOS_URL", fixtureUrl);
        process.environment().put("MERCURY_ADMIN_GATEWAY_URL", fixtureUrl);
        process.environment().put("MERCURY_ADMIN_PULL_KEY", KEY);
        return process.redirectErrorStream(true).redirectOutput(log.toFile()).start();
    }

    private static void ready(String url, Process process) throws Exception {
        long deadline = System.nanoTime() + Duration.ofSeconds(35).toNanos();
        while (System.nanoTime() < deadline && process.isAlive()) {
            try {
                int code = request(url, INTERNAL, "GET", KEY, null).statusCode();
                if (code == 200 || code == 404) {
                    return;
                }
            } catch (java.io.IOException ignored) {
                // Tomcat is starting.
            }
            Thread.sleep(100);
        }
        throw new AssertionError("Admin did not start");
    }

    private static void stop(Process process) throws Exception {
        if (process == null) return;
        check(process.isAlive(), "Admin exited before shutdown");
        StopM5Child.main(new String[]{Long.toString(process.pid()), CHILD});
        check(process.waitFor(20, java.util.concurrent.TimeUnit.SECONDS), "Admin shutdown timeout");
        check(process.exitValue() == 0, "Admin exit " + process.exitValue());
        System.out.println("Admin shutdown exit=0");
    }

    private static void checkUnavailable(String url) throws Exception {
        try {
            request(url, INTERNAL, "GET", KEY, null);
        } catch (java.io.IOException expected) {
            return;
        }
        throw new AssertionError("Admin is still reachable");
    }

    private static void awaitVersion(PermissionPolicy policy, long version) throws InterruptedException {
        long deadline = System.nanoTime() + Duration.ofSeconds(5).toNanos();
        while (policy.current().version() != version && System.nanoTime() < deadline) {
            Thread.sleep(25);
        }
        check(policy.current().version() == version, "scheduled load v" + version);
    }

    private static long draft(String url, String body) throws Exception {
        var r = JSON.readTree(status(url, ADMIN + "/draft", "GET", TOKEN, null, 200)).path("revision").asLong();
        return JSON.readTree(status(url, ADMIN + "/draft?expectedRevision=" + r, "PUT", TOKEN, body, 200)).path("revision").asLong();
    }

    private static long publish(String url, long revision) throws Exception {
        var state = JSON.readTree(status(url, ADMIN + "/draft", "GET", TOKEN, null, 200));
        if (!"PUBLISHED".equals(state.path("workflow").asText())) {
            status(url, ADMIN + "/submit?draftRevision=" + revision, "POST", TOKEN, null, 200);
            status(url, ADMIN + "/review?draftRevision=" + revision, "POST", TOKEN,
                    "{\"approved\":true,\"note\":\"fixture\"}", 200);
        }
        return JSON.readTree(status(url, ADMIN + "/publish?draftRevision=" + revision,
                "POST", TOKEN, null, 200)).path("version").asLong();
    }

    private static String status(String url, String path, String verb, String token, String body, int code)
            throws Exception {
        var result = request(url, path, verb, token, body);
        check(result.statusCode() == code, path + " expected " + code + " got " + result.statusCode());
        return result.body();
    }

    private static HttpResponse<String> request(String url, String path, String verb, String token, String body)
            throws Exception {
        var builder = HttpRequest.newBuilder(URI.create(url + path)).timeout(Duration.ofSeconds(2))
                .header("Authorization", "Bearer " + token);
        if (body != null) {
            builder.header("Content-Type", "application/json");
        }
        return HTTP.send(builder.method(verb, body == null ? HttpRequest.BodyPublishers.noBody()
                : HttpRequest.BodyPublishers.ofString(body)).build(), HttpResponse.BodyHandlers.ofString());
    }
}
