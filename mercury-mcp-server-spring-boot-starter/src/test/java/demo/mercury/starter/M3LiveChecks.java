package demo.mercury.starter;

import static demo.mercury.starter.M3Checks.check;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.HashSet;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.TimeUnit;

import javax.management.ObjectName;
import javax.management.remote.JMXConnectorFactory;
import javax.management.remote.JMXServiceURL;

import com.alibaba.nacos.api.NacosFactory;
import com.alibaba.nacos.api.naming.NamingService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.tools.attach.VirtualMachine;
import io.modelcontextprotocol.client.McpClient;
import io.modelcontextprotocol.client.McpSyncClient;
import io.modelcontextprotocol.client.transport.HttpClientStreamableHttpTransport;
import io.modelcontextprotocol.spec.McpError;
import io.modelcontextprotocol.spec.McpSchema;

/** M3-01 真实 JAR、独立 Nacos、已启动的 Gateway 与入口。NOT_RUN，限 M7 隔离环境。 */
public final class M3LiveChecks {
    private static final String RESEARCH = "mercury-research_tools_queryResult";
    private static final String CUSTOMER = "mercury-customer_tools_queryCustomer";
    private static final String ORDERS = "mercury-orders_tools_";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HttpClient HTTP = HttpClient.newHttpClient();
    private static final String ORDER_JAR = "examples/order-mcp-server/target/order-mcp-server-1.0.0.jar";

    public static void main(String[] args) throws Exception {
        check(args.length == 1 && "isolated".equals(args[0]), "requires isolated M7 fixture");
        var properties = new Properties();
        properties.setProperty("serverAddr", "127.0.0.1:8848");
        properties.setProperty("namespace", "public");
        var naming = NacosFactory.createNamingService(properties);
        try (var gateway = connect(8080)) {
            for (String name : Set.of("orders", "research", "customer")) instances(naming, name, Set.of());
            try (var orders = start(ORDER_JAR, 18086);
                    var research = start("research-mcp-server/target/research-mcp-server-0.1.0-SNAPSHOT.jar", 8081);
                    var customer = start("customer-mcp-server/target/customer-mcp-server-0.1.0-SNAPSHOT.jar", 8082)) {
                instances(naming, "orders", Set.of(18086));
                instances(naming, "research", Set.of(8081));
                instances(naming, "customer", Set.of(8082));
                await(() -> count(gateway, RESEARCH) == 1 && count(gateway, CUSTOMER) == 1 && discovered(true));
                check(count(gateway, ORDERS + "describeStatus") == 0, "unpublished tool visible");
                invoke(gateway, RESEARCH, "taskId", "COMPLETED");
                invoke(gateway, CUSTOMER, "customerId", "DEMO-CUSTOMER");
                try (var direct = connect(18086)) {
                    check(direct.listTools().tools().size() == 2 && count(direct, "queryOrder") == 1,
                            "standalone registration");
                    var denied = direct.callTool(new McpSchema.CallToolRequest("queryOrder", Map.of("orderId", "DEMO-1"),
                            Map.of("applicationId", "order-demo", "serviceId", "mercury-gateway")));
                    check(Boolean.TRUE.equals(denied.isError()) && denied.content().toString().contains("UNAUTHENTICATED"),
                            "forged identity");
                    var status = direct.callTool(new McpSchema.CallToolRequest("describeStatus",
                            Map.of("query", Map.of("language", "en"))));
                    check(Boolean.FALSE.equals(status.isError()) && status.meta().containsKey("requestId")
                            && JSON.valueToTree(status.structuredContent()).path("code").asText().equals("SHIPPED"),
                            "structured response");
                }
                try (var second = start(ORDER_JAR, 18087)) {
                    instances(naming, "orders", Set.of(18086, 18087));
                    await(() -> discovered(true));
                }
                instances(naming, "orders", Set.of(18086));
            }
            for (String name : Set.of("orders", "research", "customer")) instances(naming, name, Set.of());
            await(() -> count(gateway, RESEARCH) == 0 && count(gateway, CUSTOMER) == 0 && discovered(false));
            try {
                gateway.callTool(new McpSchema.CallToolRequest(RESEARCH, Map.of("taskId", "offline")));
                throw new AssertionError("routed after stop");
            } catch (McpError error) {
                check(error.getJsonRpcError().code() == -32002, "unexpected offline error");
            }
            try (var research = start("research-mcp-server/target/research-mcp-server-0.1.0-SNAPSHOT.jar", 8081);
                    var orders = start(ORDER_JAR, 18086)) {
                instances(naming, "research", Set.of(8081));
                instances(naming, "orders", Set.of(18086));
                await(() -> count(gateway, RESEARCH) == 1 && discovered(true));
                invoke(gateway, RESEARCH, "taskId", "COMPLETED");
            }
            instances(naming, "orders", Set.of());
            instances(naming, "research", Set.of());
        } finally {
            naming.shutDown();
        }
        System.out.println("M3_LIVE PASS");
    }

    private static McpSyncClient connect(int port) {
        var transport = HttpClientStreamableHttpTransport.builder("http://127.0.0.1:" + port).endpoint("/mcp");
        if (port == 8080) transport.customizeRequest(b -> b.header("Authorization", "Bearer admin-token"));
        var client = McpClient.sync(transport.build()).requestTimeout(Duration.ofSeconds(20)).build();
        client.initialize();
        return client;
    }

    private static void invoke(McpSyncClient client, String name, String key, String expected) {
        var id = UUID.randomUUID().toString();
        var response = client.callTool(new McpSchema.CallToolRequest(name, Map.of(key, id)));
        var text = ((McpSchema.TextContent) response.content().get(0)).text();
        check(!Boolean.TRUE.equals(response.isError()) && text.contains(id) && text.contains(expected), name);
    }

    private static long count(McpSyncClient client, String name) {
        return client.listTools().tools().stream().filter(tool -> name.equals(tool.name())).count();
    }

    private static boolean discovered(boolean online) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:19000/admin/mcp/tools"))
                .timeout(Duration.ofSeconds(5)).header("X-Mercury-Catalog-Key", System.getenv("MERCURY_CATALOG_KEY")).build();
        var response = HTTP.send(request, HttpResponse.BodyHandlers.ofString());
        check(response.statusCode() == 200, "catalog failed");
        var names = new HashSet<String>();
        for (JsonNode tool : JSON.readTree(response.body())) {
            String name = tool.path("gatewayToolName").asText();
            if (!name.startsWith(ORDERS)) continue;
            if (!names.add(name) || tool.path("published").asBoolean() || tool.path("callable").asBoolean()
                    || tool.path("gatewayRegistered").asBoolean() != online
                    || !tool.at("/outputSchema/properties").isObject()) return false;
        }
        return names.equals(Set.of(ORDERS + "queryOrder", ORDERS + "describeStatus"));
    }

    private static void instances(NamingService naming, String id, Set<Integer> expected) throws Exception {
        await(() -> {
            var all = naming.getAllInstances("mercury-" + id + "::1.0.0", "DEFAULT_GROUP", false);
            var ports = new HashSet<Integer>();
            for (var item : all) {
                if (item.isHealthy() && item.isEnabled() && item.getWeight() > 0) ports.add(item.getPort());
            }
            return all.size() == expected.size() && ports.equals(expected);
        });
    }

    private interface Condition { boolean ready() throws Exception; }

    private static void await(Condition condition) throws Exception {
        long end = System.nanoTime() + Duration.ofSeconds(60).toNanos();
        do {
            if (condition.ready()) return;
            Thread.sleep(500);
        } while (System.nanoTime() < end);
        throw new AssertionError("no convergence within 60 seconds");
    }

    private static Child start(String jar, int port) throws Exception {
        var log = Files.createTempFile(Path.of(".demo-runtime"), "m3-" + port + "-", ".log");
        var child = new ProcessBuilder(Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                "-XX:ActiveProcessorCount=2", "-Dfile.encoding=UTF-8", "-jar", jar,
                "--spring.application.admin.enabled=true", "--server.port=" + port)
                .redirectErrorStream(true).redirectOutput(log.toFile()).start();
        System.out.println("M3 pid=" + child.pid() + " log=" + log);
        return new Child(child);
    }

    /** 仅通过子进程本地管理连接请求 Boot 正常关闭。异常退出、挂起均判失败。 */
    private record Child(Process process) implements AutoCloseable {
        @Override
        public void close() throws Exception {
            try {
                check(process.isAlive(), "unexpected server exit");
                var vm = VirtualMachine.attach(Long.toString(process.pid()));
                String url;
                try {
                    url = vm.startLocalManagementAgent();
                } finally {
                    vm.detach();
                }
                try (var connection = JMXConnectorFactory.connect(new JMXServiceURL(url))) {
                    connection.getMBeanServerConnection().invoke(
                            new ObjectName("org.springframework.boot:type=Admin,name=SpringApplication"),
                            "shutdown", new Object[0], new String[0]);
                }
                check(process.waitFor(30, TimeUnit.SECONDS) && process.exitValue() == 0, "unclean server shutdown");
            } finally {
                if (process.isAlive()) process.destroyForcibly();
            }
        }
    }
}
