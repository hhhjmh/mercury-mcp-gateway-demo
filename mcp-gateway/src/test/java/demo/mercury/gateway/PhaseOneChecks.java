package demo.mercury.gateway;

import java.nio.file.Files;
import java.time.Duration;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.Collectors;

import com.fasterxml.jackson.databind.ObjectMapper;
import demo.mercury.permission.McpIdentity;
import io.modelcontextprotocol.client.McpClient;
import io.modelcontextprotocol.client.McpSyncClient;
import io.modelcontextprotocol.client.transport.HttpClientStreamableHttpTransport;
import io.modelcontextprotocol.server.McpServer;
import io.modelcontextprotocol.server.McpServerFeatures.SyncToolSpecification;
import io.modelcontextprotocol.server.McpSyncServer;
import io.modelcontextprotocol.spec.McpError;
import io.modelcontextprotocol.spec.McpSchema;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;

/** 定向离线检查，从真实 SDK 客户端调用现有 Gateway 拦截层。 */
public final class PhaseOneChecks {
    private static final String RESEARCH = DemoTools.RESEARCH.gatewayName();
    private static final String CUSTOMER = DemoTools.CUSTOMER.gatewayName();
    private static final String UNKNOWN = "mercury-other_tools_queryOther";
    private static final String KEY = "phase-one-local-test";
    private static final AtomicInteger EXECUTED = new AtomicInteger();

    public static void main(String[] args) throws Exception {
        var directory = Files.createTempDirectory("mercury-phase-one-");
        var file = directory.resolve("permissions.yml");
        var source = new LocalPermissionProvider(file.toString(), "public");
        var config = new LocalPermissionProvider("", "public").load();
        check(config.assets().size() == 2 && config.assets().get(0).asset().namespace().equals("public")
                && config.assets().get(0).asset().originalToolName().equals("queryResult"), "bundled hierarchy");
        String yaml;
        try (var input = PhaseOneChecks.class.getResourceAsStream("/permissions-v1.yml")) {
            yaml = new String(input.readAllBytes(), java.nio.charset.StandardCharsets.UTF_8);
        }
        try {
            String legacy = """
                    version: 1
                    publishedAt: "2026-12-03T00:00:00Z"
                    applicationGrants: [queryResult, queryCustomer]
                    grants:
                      research: [queryResult]
                      customer: [queryCustomer]
                      admin: [queryResult, queryCustomer]
                    """;
            var legacyPolicy = new PermissionPolicy(() -> {
                try {
                    Files.writeString(file, legacy);
                } catch (java.io.IOException exception) {
                    throw new IllegalStateException(exception);
                }
                return source.load();
            }, "public", "XINGYUN");
            var legacyAccess = legacyPolicy.access(new MockGateway().catalog());
            check(legacyAccess.allows(identity("research"), RESEARCH)
                    && !legacyAccess.allows(identity("research"), CUSTOMER)
                    && legacyAccess.allows(identity("customer"), CUSTOMER)
                    && legacyAccess.allows(identity("admin"), RESEARCH)
                    && legacyAccess.allows(identity("admin"), CUSTOMER), "legacy grants");
            String researchSection = yaml.substring(yaml.indexOf("  - namespace"), yaml.indexOf("  - namespace", yaml.indexOf("  - namespace") + 1));
            String toolSection = researchSection.substring(researchSection.indexOf("      - name"));
            invalid(file, source, yaml + researchSection, "DUPLICATE_SERVER");
            invalid(file, source, yaml.replace(researchSection, researchSection + toolSection), "DUPLICATE_TOOL");
            invalid(file, source, yaml.replace("schemaVersion: 1", "schemaVersion: 99"), "UNSUPPORTED_SCHEMA");
            invalid(file, source, yaml.replace("exposure: true", "exposure: \"true\""), "INVALID_EXPOSURE");
            invalid(file, source, yaml.replace("applications: [mercury-demo]", "applications: [mercury-demo, mercury-demo]"),
                    "DUPLICATE_SELECTOR");
            invalid(file, source, yaml.replace("applications: [mercury-demo]", "applications: [app-a, app-b]"),
                    "AMBIGUOUS_LEGACY_APPLICATIONS");
            Files.writeString(file, yaml);

            var application = new SpringApplication(MockGateway.class);
            application.setWebApplicationType(WebApplicationType.SERVLET);
            application.addInitializers(context -> context.getBeanFactory().registerSingleton("testProvider", source));
            try (var context = (ServletWebServerApplicationContext) application.run(
                    "--spring.config.name=phase-one-offline", "--server.address=127.0.0.1", "--server.port=0",
                    "--spring.ai.mcp.server.enabled=false", "--spring.ai.alibaba.mcp.gateway.enabled=false",
                    "--spring.ai.alibaba.mcp.gateway.registry=mock")) {
                var policy = context.getBean(PermissionPolicy.class);
                int port = context.getWebServer().getPort();
                try (var research = client(port, "research"); var customer = client(port, "customer");
                        var admin = client(port, "admin")) {
                    listed(research, Set.of(RESEARCH));
                    listed(customer, Set.of(CUSTOMER));
                    listed(admin, Set.of(RESEARCH, CUSTOMER));
                    check(!call(research, RESEARCH).isError() && !call(customer, CUSTOMER).isError()
                            && !call(admin, RESEARCH).isError() && !call(admin, CUSTOMER).isError(), "permitted calls");
                    denied(customer, RESEARCH, -32001);
                    denied(admin, UNKNOWN, -32001);
                    int count = EXECUTED.get();
                    check(count == 4, "denials do not execute callbacks");

                    String hidden = yaml.replace("version: 1", "version: 2").replace(researchSection,
                            researchSection.replace("exposure: true", "exposure: false"));
                    Files.writeString(file, hidden);
                    policy.refresh();
                    listed(research, Set.of());
                    listed(admin, Set.of(CUSTOMER));
                    denied(admin, RESEARCH, -32001);
                    check(EXECUTED.get() == count, "hidden call never reached callback");

                    Files.writeString(file, "not a mapping");
                    policy.refresh();
                    assertHidden(admin, policy);
                    Files.delete(file);
                    policy.refresh();
                    assertHidden(admin, policy);
                    Files.writeString(file, yaml);
                    policy.refresh();
                    assertHidden(admin, policy);
                    Files.writeString(file, yaml.replace("version: 1", "version: 2"));
                    policy.refresh();
                    assertHidden(admin, policy);

                    Files.writeString(file, yaml.replace("version: 1", "version: 3")
                            .replace("departments: [research]", "departments: []")
                            .replace("roles: [mcp-admin]", "roles: []"));
                    policy.refresh();
                    listed(research, Set.of());
                    denied(research, RESEARCH, -32001);
                    Files.writeString(file, yaml.replace("version: 1", "version: 4")
                            .replace("departments: [research]", "departments: []")
                            .replace("users: []", "users: [research]"));
                    policy.refresh();
                    check(!call(research, RESEARCH).isError(), "explicit user rule");
                    Files.writeString(file, yaml.replace("version: 1", "version: 5")
                            .replace("applications: [mercury-demo]", "applications: []"));
                    policy.refresh();
                    listed(admin, Set.of());
                    denied(admin, RESEARCH, -32001);

                    Files.writeString(file, yaml.replace("version: 1", "version: 6"));
                    policy.refresh();
                    context.getBean(ToolCatalog.class).allow(DemoTools.RESEARCH, false);
                    listed(admin, Set.of(CUSTOMER));
                    denied(admin, RESEARCH, -32002);
                    context.getBean(ToolCatalog.class).allow(DemoTools.RESEARCH, true);
                    check(call(admin, RESEARCH, true).isError(), "failure preserved by transport");
                    Files.writeString(file, hidden.replace("version: 2", "version: 7"));
                    long deadline = System.nanoTime() + Duration.ofSeconds(3).toNanos();
                    while (policy.current().version() != 7 && System.nanoTime() < deadline) {
                        Thread.sleep(25);
                    }
                    check(policy.current().version() == 7, "scheduled file reload");
                    listed(admin, Set.of(CUSTOMER));
                    denied(admin, RESEARCH, -32001);
                }
            }
            System.out.println("PHASE_1_CHECKS PASS");
        } finally {
            Files.deleteIfExists(file);
            Files.delete(directory);
        }
    }

    private static void invalid(java.nio.file.Path file, LocalPermissionProvider source, String yaml, String reason)
            throws Exception {
        Files.writeString(file, yaml);
        try {
            source.load();
        } catch (IllegalArgumentException exception) {
            check(reason.equals(exception.getMessage()), reason + " vs " + exception.getMessage());
            return;
        }
        throw new AssertionError(reason + " was accepted");
    }

    private static void assertHidden(Session admin, PermissionPolicy policy) {
        check(policy.current().version() == 2, "last effective version remains v2");
        listed(admin, Set.of(CUSTOMER));
        denied(admin, RESEARCH, -32001);
    }

    static void listed(Session client, Set<String> expected) {
        var page = client.sdk().listTools();
        check(page.nextCursor() == null && page.tools().size() == expected.size()
                && page.tools().stream().map(McpSchema.Tool::name).collect(Collectors.toSet()).equals(expected),
                "expected unique single-page list " + expected);
    }

    static McpIdentity identity(String user) {
        return new McpIdentity(user, "admin".equals(user) ? "administration" : user,
                "admin".equals(user) ? Set.of("mcp-admin") : Set.of(), "mercury-demo");
    }

    static Session client(int port, String user) {
        var transport = HttpClientStreamableHttpTransport.builder("http://127.0.0.1:" + port)
                .endpoint("/mcp").customizeRequest(request -> {
                    var identity = identity(user);
                    request.header("X-Mercury-Key", KEY).header(McpIdentity.USER_HEADER, user)
                            .header(McpIdentity.DEPARTMENT_HEADER, identity.department())
                            .header(McpIdentity.APPLICATION_HEADER, identity.application());
                    if (!identity.roles().isEmpty()) {
                        request.header(McpIdentity.ROLES_HEADER, String.join(",", identity.roles()));
                    }
                }).build();
        var client = McpClient.sync(transport).requestTimeout(Duration.ofSeconds(5)).build();
        try {
            client.initialize();
            return new Session(client);
        } catch (RuntimeException | Error failure) {
            if (!client.closeGracefully()) failure.addSuppressed(new AssertionError("SDK shutdown failed"));
            throw failure;
        }
    }

    // Wait for the SDK session DELETE before the surrounding Spring fixture closes its listener.
    record Session(McpSyncClient sdk) implements AutoCloseable {
        @Override
        public void close() {
            check(sdk.closeGracefully(), "SDK session shutdown failed");
        }
    }

    static McpSchema.CallToolResult call(Session client, String tool) {
        return call(client, tool, false);
    }

    private static McpSchema.CallToolResult call(Session client, String tool, boolean fail) {
        return client.sdk().callTool(new McpSchema.CallToolRequest(tool, Map.of("fail", fail)));
    }

    static void denied(Session client, String tool, int code) {
        try {
            call(client, tool);
        } catch (McpError error) {
            check(error.getJsonRpcError().code() == code, "incorrect MCP error: " + error);
            return;
        }
        throw new AssertionError("call was accepted: " + tool);
    }

    static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    @Configuration(proxyBeanMethods = false)
    @EnableScheduling
    @EnableAutoConfiguration
    static class MockGateway {
        @Bean
        PermissionPolicy policy(PermissionProvider provider,
                @org.springframework.beans.factory.annotation.Value("${mercury.mcp.permission.mode:XINGYUN}") String mode) {
            return new PermissionPolicy(provider, "public", mode);
        }

        @Bean
        ToolCatalog catalog() {
            var catalog = new ToolCatalog(null, "local", "public", null, null);
            DemoTools.TOOLS.forEach(tool -> catalog.allow(tool, true));
            return catalog;
        }

        @Bean
        PermissionTransport transport(ToolCatalog catalog, PermissionPolicy policy) {
            return new McpGatewayApplication().permissionTransport(new ObjectMapper(), catalog, policy);
        }

        @Bean
        org.springframework.web.servlet.function.RouterFunction<org.springframework.web.servlet.function.ServerResponse>
                webMvcStreamableServerRouterFunction(PermissionTransport transport) {
            return new McpGatewayApplication().webMvcStreamableServerRouterFunction(transport, new InternalIdentity(KEY));
        }

        @Bean
        McpSyncServer server(PermissionTransport transport) {
            return McpServer.sync(transport).tools(mock(RESEARCH), mock(CUSTOMER), mock(UNKNOWN)).build();
        }

        private SyncToolSpecification mock(String name) {
            var tool = McpSchema.Tool.builder().name(name).description("Offline mock").build();
            return new SyncToolSpecification(tool, (exchange, arguments) -> {
                EXECUTED.incrementAndGet();
                return new McpSchema.CallToolResult("mock result", Boolean.TRUE.equals(arguments.get("fail")));
            });
        }
    }
}
