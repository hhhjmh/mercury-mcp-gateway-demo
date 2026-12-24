package demo.mercury.gateway;

import static demo.mercury.gateway.PhaseOneChecks.check;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.UUID;

import com.alibaba.nacos.api.NacosFactory;
import com.alibaba.nacos.api.naming.NamingService;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.modelcontextprotocol.client.McpClient;
import io.modelcontextprotocol.client.McpSyncClient;
import io.modelcontextprotocol.client.transport.HttpClientStreamableHttpTransport;
import io.modelcontextprotocol.spec.McpError;
import io.modelcontextprotocol.spec.McpSchema;

/** M7 专用。只在独立 ADMIN 演示环境运行，执行一次下架、恢复并保留两个发布版本。 */
public final class M2LiveChecks {
    private static final String NAME = DemoTools.RESEARCH.gatewayName();
    private static final String ADMIN = "http://127.0.0.1:19090/api/admin";
    private static final String NACOS = "http://127.0.0.1:8848/nacos/v3/admin/ai/mcp?namespaceId=public&mcpName=mercury-research";
    private static final HttpClient HTTP = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
    private static final ObjectMapper JSON = new ObjectMapper();

    public static void main(String[] args) throws Exception {
        check(args.length == 1 && "isolated-admin".equals(args[0]), "isolated ADMIN fixture required");
        String token = System.getenv("MERCURY_ADMIN_TOKEN");
        check(token != null && !token.isBlank(), "missing local test token");
        var props = new Properties();
        props.setProperty("serverAddr", "127.0.0.1:8848");
        props.setProperty("namespace", "public");
        var naming = NacosFactory.createNamingService(props);
        var transport = HttpClientStreamableHttpTransport.builder("http://127.0.0.1:8080")
                .endpoint("/mcp").customizeRequest(b -> b.header("Authorization", "Bearer admin-token")).build();
        try (var client = McpClient.sync(transport).requestTimeout(Duration.ofSeconds(20)).build()) {
            client.initialize();
            var before = readNacos(naming);
            var id = before.definition().path("id").asText();
            check(id.matches("[a-zA-Z0-9-]+"), "missing Nacos ID");
            String url = ADMIN + "/servers/" + id + "/tools/queryResult/lifecycle";
            await(client, true);
            try {
                put(url, token, false);
                await(client, false);
                String deniedId = "m2-offline-" + UUID.randomUUID();
                try {
                    client.callTool(new McpSchema.CallToolRequest(NAME, Map.of("taskId", deniedId)));
                    throw new AssertionError("disabled tool was callable");
                } catch (McpError error) {
                    check(error.getJsonRpcError().code() == -32002, "unexpected denial");
                    System.out.println("Check downstream absence of " + deniedId);
                }
                check(before.equals(readNacos(naming)), "business disable changed Nacos");
            } finally {
                put(url, token, true);
            }
            await(client, true);
            check(before.equals(readNacos(naming)), "business enable changed Nacos");
            String marker = "m2-recovered-" + UUID.randomUUID();
            var response = client.callTool(new McpSchema.CallToolRequest(NAME, Map.of("taskId", marker)));
            check(!Boolean.TRUE.equals(response.isError()) && response.content().toString().contains(marker), "restore");
            System.out.println("M2_LIVE_CHECKS PASS " + marker);
        } finally {
            naming.shutDown();
        }
    }

    private static void await(McpSyncClient client, boolean visible) throws InterruptedException {
        for (int i = 0; i < 50; i++) {
            var tools = client.listTools().tools();
            if (tools.stream().anyMatch(tool -> tool.name().equals(NAME)) == visible) return;
            Thread.sleep(200);
        }
        throw new AssertionError("Gateway visibility did not converge");
    }

    private static void put(String url, String token, boolean enabled) throws Exception {
        long r = manage(ADMIN + "/policy/draft", token, "GET", "").path("revision").asLong();
        long next = manage(url + "?expectedRevision=" + r, token, "PUT", "{\"enabled\":" + enabled + "}")
                .path("revision").asLong();
        String query = "?draftRevision=" + next;
        manage(ADMIN + "/policy/submit" + query, token, "POST", "");
        manage(ADMIN + "/policy/review" + query, token, "POST", "{\"approved\":true,\"note\":\"fixture\"}");
        check(manage(ADMIN + "/policy/publish" + query, token, "POST", "").path("version").asLong() > 0,
                "publish failed");
    }

    private static JsonNode manage(String url, String token, String method, String body) throws Exception {
        var request = HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofSeconds(10))
                .header("Authorization", "Bearer " + token).header("Content-Type", "application/json")
                .method(method, HttpRequest.BodyPublishers.ofString(body)).build();
        var response = HTTP.send(request, HttpResponse.BodyHandlers.ofString());
        check(response.statusCode() == 200, "management failed " + response.statusCode());
        return JSON.readTree(response.body());
    }

    private static Evidence readNacos(NamingService naming) throws Exception {
        var request = HttpRequest.newBuilder(URI.create(NACOS)).timeout(Duration.ofSeconds(10)).GET().build();
        var response = HTTP.send(request, HttpResponse.BodyHandlers.ofString());
        var data = JSON.readTree(response.body()).path("data");
        var ref = data.path("remoteServerConfig").path("serviceRef");
        check(response.statusCode() == 200 && "public".equals(ref.path("namespaceId").asText()), "Nacos scope");
        var endpoints = naming.getAllInstances(ref.path("serviceName").asText(), ref.path("groupName").asText(), false)
                .stream().filter(i -> i.isEnabled() && i.isHealthy() && i.getWeight() > 0)
                .map(i -> i.getIp() + ":" + i.getPort()).sorted().toList();
        check(!endpoints.isEmpty() && data.hasNonNull("toolSpec"), "missing healthy instances or definition");
        return new Evidence(data, endpoints);
    }

    record Evidence(JsonNode definition, List<String> healthy) {}
}
