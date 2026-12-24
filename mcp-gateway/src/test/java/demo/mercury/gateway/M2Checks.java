package demo.mercury.gateway;

import static demo.mercury.gateway.PhaseOneChecks.*;
import static demo.mercury.permission.Grant.SubjectType.*;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Set;
import java.util.concurrent.atomic.AtomicReference;

import demo.mercury.permission.Grant;
import demo.mercury.permission.McpIdentity;
import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.PermissionConfig.Publication;
import demo.mercury.permission.PermissionConfigDocument;
import demo.mercury.permission.ToolAsset;
import io.modelcontextprotocol.server.McpServer;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.server.McpSyncServer;
import io.modelcontextprotocol.spec.McpSchema;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** M7 执行。真实 SDK 会话使用隔离回调，真实注册中心对账另见 M2LiveChecks。 */
public final class M2Checks {
    private static final ToolAsset KEY = new ToolAsset("local", "public", "mercury-research", "queryResult");
    private static final String NAME = KEY.gatewayName();
    private static final Instant START = Instant.parse("2026-01-01T00:00:00Z");
    private static final Grant USER_RULE = rule("mercury-demo", USER, "research");
    private static final AtomicReference<PermissionConfig> SOURCE = new AtomicReference<>();
    private static final MutableClock CLOCK = new MutableClock();
    private static volatile Runnable duringCall = () -> {};
    private static final java.util.concurrent.atomic.AtomicInteger EXECUTIONS = new java.util.concurrent.atomic.AtomicInteger();

    public static void main(String[] args) throws Exception {
        scenarios();
        subjects();
        versions();
        System.out.println("M2_LOCAL_CHECKS PASS");
    }

    private static Grant rule(String app, Grant.SubjectType type, String id) {
        return new Grant(KEY, app, type, id, null, null, true);
    }

    private static PermissionConfig config(long version, boolean published, boolean exposure, Grant... grants) {
        return new PermissionConfig(2, version, null, null,
                List.of(new Publication(KEY, published, exposure)), List.of(grants));
    }

    @Configuration(proxyBeanMethods = false)
    @EnableAutoConfiguration
    static class Fixture extends PhaseOneChecks.MockGateway {
        @Bean
        @Override
        PermissionPolicy policy(PermissionProvider provider, @org.springframework.beans.factory.annotation.Value("XINGYUN") String mode) {
            return new PermissionPolicy(provider, "public", mode, "local", 60000, CLOCK);
        }

        @Bean
        @Override
        McpSyncServer server(PermissionTransport transport) {
            var tool = McpSchema.Tool.builder().name(NAME).description("M2 fixture").build();
            return McpServer.sync(transport).tools(new SyncToolSpecification(tool, (exchange, arguments) -> {
                EXECUTIONS.incrementAndGet();
                duringCall.run();
                return new McpSchema.CallToolResult("completed", false);
            })).build();
        }
    }

    private static void scenarios() {
        var app = new SpringApplication(Fixture.class);
        app.addInitializers(ctx -> ctx.getBeanFactory().registerSingleton("testProvider", (PermissionProvider) SOURCE::get));
        SOURCE.set(new PermissionConfig(2, 1, null, null, List.of(), List.of()));
        try (var ctx = (ServletWebServerApplicationContext) app.run("--server.address=127.0.0.1", "--server.port=0",
                "--spring.config.name=m2-offline", "--spring.ai.mcp.server.enabled=false",
                "--spring.ai.alibaba.mcp.gateway.enabled=false", "--spring.ai.alibaba.mcp.gateway.registry=mock",
                "--mercury.mcp.permission.refresh-ms=3600000");
             var session = client(ctx.getWebServer().getPort(), "research")) {
            var policy = ctx.getBean(PermissionPolicy.class);
            var catalog = ctx.getBean(ToolCatalog.class);
            listed(session, Set.of());
            denied(session, NAME, -32001);
            for (int mask = 0; mask < 8; mask++) {
                boolean published = (mask & 4) != 0;
                boolean healthy = (mask & 2) != 0;
                boolean granted = (mask & 1) != 0;
                catalog.allow(DemoTools.RESEARCH, healthy);
                SOURCE.set(config(mask + 2, published, true, granted ? USER_RULE : rule("other", USER, "research")));
                policy.refresh();
                listed(session, mask == 7 ? Set.of(NAME) : Set.of());
                if (mask == 7) check(!call(session, NAME).isError(), "all gates open");
                else denied(session, NAME, granted ? -32002 : -32001);
            }
            check(EXECUTIONS.get() == 1, "denied requests reached callback");
            // 已准入请求在业务执行中撤权，结果仍属于 v9，下一次原会话调用必须使用 v10。
            var admitted = policy.access(catalog);
            long pollsBefore = policy.status().sourceReads();
            duringCall = () -> {
                SOURCE.set(config(10, true, true));
                policy.refresh();
            };
            check(!call(session, NAME).isError(), "admitted request");
            duringCall = () -> {};
            check(admitted.version() == 9 && admitted.allows(identity("research"), NAME), "request snapshot changed");
            check(policy.status().sourceReads() == pollsBefore + 1, "unexpected inline policy read");
            check(policy.current().version() == 10, "revocation did not load");
            listed(session, Set.of());
            denied(session, NAME, -32001);
            SOURCE.set(config(11, true, true, new Grant(KEY, "mercury-demo", USER, "research",
                    START, START.plusSeconds(2), true)));
            policy.refresh();
            listed(session, Set.of(NAME));
            check(!call(session, NAME).isError(), "inclusive start");
            CLOCK.now = START.plusSeconds(2);
            listed(session, Set.of());
            denied(session, NAME, -32001);
            SOURCE.set(config(12, true, false, USER_RULE));
            policy.refresh();
            listed(session, Set.of());
            denied(session, NAME, -32001);
            check(EXECUTIONS.get() == 3, "unexpected downstream count");
        }
    }

    private static void subjects() {
        var catalog = new MockGateway().catalog();
        SOURCE.set(config(1, true, true, rule("A", DEPARTMENT, "d1"), rule("B", DEPARTMENT, "d2"),
                rule("C", ROLE, "r"), rule("D", USER, "u"), rule("E", APPLICATION, "E"),
                new Grant(KEY, "X", USER, "u", null, null, false),
                new Grant(KEY, "Y", USER, "u", START.plusSeconds(10), null, true)));
        var view = new PermissionPolicy(SOURCE::get, "public", "XINGYUN", "local", 60000, CLOCK).access(catalog);
        for (String app : List.of("A", "B")) {
            for (String dept : List.of("d1", "d2")) {
                boolean paired = app.equals("A") == dept.equals("d1");
                check(view.allows(new McpIdentity("u", dept, Set.of("r"), app), NAME) == paired, "cross grant");
            }
            check(!view.allows(McpIdentity.applicationOnly(app), NAME), "implicit application grant");
        }
        check(view.allows(new McpIdentity("u", "d", Set.of("r"), "C"), NAME), "role");
        check(view.allows(new McpIdentity("u", "d", Set.of(), "D"), NAME), "user");
        check(view.allows(McpIdentity.applicationOnly("E"), NAME), "explicit app");
        var foreign = new ToolCatalog(null, "prod", "public", null, null);
        foreign.allow(DemoTools.RESEARCH, true);
        var scoped = new PermissionPolicy.Access(view.snapshot(), foreign.available(), view.at());
        check(!scoped.allows(McpIdentity.applicationOnly("E"), NAME), "same external name, different asset");
        for (String app : List.of("E", "X", "Y")) {
            check(!view.allows(new McpIdentity("u", "d", Set.of(), app), NAME), "scope or validity");
        }
        for (var key : List.of(new ToolAsset("prod", "public", KEY.serverId(), KEY.originalToolName()),
                new ToolAsset("local", "other", KEY.serverId(), KEY.originalToolName()))) {
            SOURCE.set(new PermissionConfig(2, 2, null, null, List.of(new Publication(key, true, true)),
                    List.of(new Grant(key, "mercury-demo", USER, "research", null, null, true))));
            check(!new PermissionPolicy(SOURCE::get, "public", "XINGYUN").access(catalog)
                    .allows(identity("research"), NAME), "foreign scope");
        }
    }

    private static void versions() throws Exception {
        var clock = new MutableClock();
        var file = Files.createTempFile("m2-", ".yaml");
        var catalog = new MockGateway().catalog();
        var source = new LocalPermissionProvider(file.toString(), "public");
        String asset = "{environment: local, namespace: public, serverId: mercury-research, originalToolName: queryResult}";
        String valid = "schemaVersion: 2\nversion: 5\nassets:\n  - asset: " + asset
                + "\n    published: true\n    exposure: true\ngrants:\n  - asset: " + asset
                + "\n    application: mercury-demo\n    subjectType: USER\n    subjectId: research\n    enabled: true\n";
        try {
            var policy = new PermissionPolicy(source, "public", "XINGYUN", "local", 10000, clock);
            check(!policy.access(catalog).allows(identity("research"), NAME), "cold start");
            Files.writeString(file, valid + "#" + "a".repeat(17000));
            policy.refresh();
            var first = policy.current();
            check(policy.access(catalog).allows(identity("research"), NAME), "larger than 16 KiB");
            clock.now = START.plusSeconds(1);
            Files.writeString(file, valid);
            policy.refresh();
            check(first.loadedAt().equals(policy.current().loadedAt()) && first.tools() == policy.current().tools(),
                    "same version must be idempotent");
            var good = policy.current();
            String newer = valid.replace("version: 5", "version: 6");
            for (String invalid : List.of(valid.replace("version: 5", "version: 4"), valid.replace("true", "false"),
                    newer.replace("grants:\n  - asset: " + asset, "grants:\n  - asset: " + asset.replace("public", "other")),
                    newer + "invalid: key", newer + "version: 7", newer.replace("enabled: true", "enabled: 1"),
                    newer + "    validFrom: '2026-01-02T00:00:00Z'\n    validUntil: '2026-01-01T00:00:00Z'",
                    newer + "expiresAt: '2025-01-01T00:00:00Z'", "not a policy",
                    newer + "#" + "x".repeat(PermissionConfigDocument.MAX_BYTES))) {
                Files.writeString(file, invalid);
                policy.refresh();
                check(policy.current() == good && policy.status().lastFailure() != null, "invalid policy changed snapshot");
            }
            Files.delete(file);
            clock.now = START.plusSeconds(10);
            policy.refresh();
            check(policy.access(catalog).allows(identity("research"), NAME), "last confirmed lease");
            clock.now = START.plusSeconds(11);
            check(!policy.access(catalog).allows(identity("research"), NAME), "lease expiry without polling");
            Files.writeString(file, valid);
            policy.refresh();
            check(policy.status().effective() && policy.status().lastFailure() == null, "same version recovered");
            Files.writeString(file, newer + "expiresAt: '2026-01-01T00:00:12Z'");
            policy.refresh();
            check(policy.status().loadedVersion() == 6 && policy.status().effective(), "new version recovered");
            clock.now = START.plusSeconds(12);
            policy.refresh();
            check(!policy.status().effective(), "absolute expiry");
            String json = "{\"schemaVersion\":2,\"version\":7,\"assets\":[],\"grants\":[]}";
            for (int size : List.of(PermissionConfigDocument.MAX_BYTES, PermissionConfigDocument.MAX_BYTES + 1)) {
                var bytes = (json + " ".repeat(size - json.length())).getBytes(StandardCharsets.UTF_8);
                try {
                    PermissionConfigDocument.fromJson(new ByteArrayInputStream(bytes));
                    check(size == PermissionConfigDocument.MAX_BYTES, "oversized JSON");
                } catch (IllegalArgumentException ex) {
                    check(size > PermissionConfigDocument.MAX_BYTES && "POLICY_TOO_LARGE".equals(ex.getMessage()), "JSON size");
                }
            }
        } finally {
            Files.deleteIfExists(file);
        }
    }

    static final class MutableClock extends Clock {
        volatile Instant now = START;
        @Override public Instant instant() { return now; }
        @Override public ZoneId getZone() { return ZoneOffset.UTC; }
        @Override public Clock withZone(ZoneId zone) { return Clock.fixed(now, zone); }
    }
}
