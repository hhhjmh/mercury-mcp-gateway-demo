package demo.mercury.admin;

import java.util.ArrayList;
import java.util.List;

import com.fasterxml.jackson.databind.JsonNode;
import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.ToolAsset;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;
import org.springframework.web.server.ResponseStatusException;

/** 技术目录只读。快捷上下架由 Admin 在同一事务内生成新的业务策略版本。 */
@RestController
class CatalogRoutes {
    private static final String ROOT = "/api/admin";
    private static final String GATEWAY_TOOLS = "/admin/mcp/tools";
    private static final int PAGE_SIZE = 100;
    private final RestClient nacos;
    private final RestClient gateway;
    private final String namespace;
    private final PermissionStore store;

    CatalogRoutes(@Value("${mercury.admin.nacos-url}") String nacosUrl,
            @Value("${mercury.admin.nacos-namespace}") String namespace,
            @Value("${mercury.admin.gateway-url}") String gatewayUrl,
            @Value("${mercury.admin.gateway-key}") String gatewayKey, PermissionStore store) {
        this.store = store;
        this.namespace = namespace;
        var factory = new SimpleClientHttpRequestFactory() {
            @Override
            protected void prepareConnection(java.net.HttpURLConnection connection, String method)
                    throws java.io.IOException {
                super.prepareConnection(connection, method);
                connection.setInstanceFollowRedirects(false);
            }
        };
        factory.setConnectTimeout(1500);
        factory.setReadTimeout(3000);
        nacos = RestClient.builder().requestFactory(factory).baseUrl(nacosUrl).build();
        gateway = RestClient.builder().requestFactory(factory).baseUrl(gatewayUrl)
                .defaultHeader("X-Mercury-Key", gatewayKey).defaultHeader("X-Mercury-Identity", "admin").build();
    }

    @GetMapping(ROOT + "/servers")
    List<Server> servers() {
        List<Server> result = new ArrayList<>();
        int pages;
        int page = 1;
        do {
            final int number = page;
            var data = nacosData(nacos.get().uri(uri -> uri.path("/nacos/v3/admin/ai/mcp/list")
                    .queryParam("namespaceId", namespace).queryParam("pageNo", number)
                    .queryParam("pageSize", PAGE_SIZE).build()));
            for (var entry : data.path("pageItems")) {
                result.add(new Server(entry.path("id").asText(), namespace, entry.path("name").asText(),
                        entry.path("protocol").asText(), entry.path("description").asText(),
                        entry.path("versionDetail").path("version").asText()));
            }
            pages = data.path("pagesAvailable").asInt();
        } while (++page <= pages);
        return result;
    }

    @GetMapping(ROOT + "/servers/{serverId}/tools")
    List<Tool> tools(@PathVariable String serverId) {
        var server = server(serverId);
        var spec = server.path("toolSpec");
        JsonNode statuses = null;
        try {
            if (matchesGatewayNamespace()) {
                statuses = gatewayBody(gateway.get().uri(GATEWAY_TOOLS));
            }
        } catch (ResponseStatusException ignored) {
            // Nacos 目录仍可读，Gateway 不可达时禁用生命周期操作。
        }
        var result = new ArrayList<Tool>();
        for (var item : spec.path("tools")) {
            String name = item.path("name").asText();
            JsonNode status = null;
            if (statuses != null) {
                for (var candidate : statuses) {
                    if (name.equals(candidate.path("toolName").asText())
                            && server.path("name").asText().equals(candidate.path("mcpServer").asText())) {
                        status = candidate;
                        break;
                    }
                }
            }
            boolean enabled = status != null && status.path("published").asBoolean(false);
            result.add(new Tool(name, item.path("description").asText(), enabled, status, item.path("inputSchema"),
                    status == null ? item.get("outputSchema") : status.get("outputSchema")));
        }
        return result;
    }

    @PutMapping(ROOT + "/servers/{serverId}/tools/{toolName}/lifecycle")
    PermissionConfig lifecycle(@PathVariable String serverId, @PathVariable String toolName, @RequestBody Lifecycle body) {
        if (body.enabled() == null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "enabled is required");
        var target = status();
        if (!"ADMIN".equals(target.path("mode").asText()) || !namespace.equals(target.path("namespace").asText())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Gateway does not use this Admin scope");
        }
        var server = server(serverId);
        var key = new ToolAsset(target.path("environment").asText(), namespace, server.path("name").asText(), toolName);
        for (var tool : server.path("toolSpec").path("tools")) {
            if (toolName.equals(tool.path("name").asText())) return store.lifecycle(key, body.enabled());
        }
        throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Tool not found in Nacos");
    }

    @GetMapping(ROOT + "/gateway/status")
    JsonNode status() {
        return gatewayBody(gateway.get().uri("/admin/mcp/permission-status"));
    }

    private boolean matchesGatewayNamespace() {
        return namespace.equals(status().path("namespace").asText());
    }

    private JsonNode server(String id) {
        return nacosData(nacos.get().uri(uri -> uri.path("/nacos/v3/admin/ai/mcp").queryParam("namespaceId", namespace)
                .queryParam("mcpId", id).build()));
    }

    private JsonNode nacosData(RestClient.RequestHeadersSpec<?> request) {
        try {
            JsonNode body = request.retrieve().body(JsonNode.class);
            if (body != null && body.path("code").asInt(-1) == 0 && body.hasNonNull("data")) {
                return body.path("data");
            }
        } catch (RestClientResponseException error) {
            if (error.getStatusCode().value() == 404) {
                throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Server not found in Nacos");
            }
        } catch (RestClientException ignored) {
            // 返回统一可诊断错误。
        }
        throw new ResponseStatusException(HttpStatus.BAD_GATEWAY, "Nacos directory unavailable");
    }

    private JsonNode gatewayBody(RestClient.RequestHeadersSpec<?> request) {
        try {
            JsonNode body = request.retrieve().body(JsonNode.class);
            if (body != null) {
                return body;
            }
        } catch (RestClientResponseException error) {
            if (error.getStatusCode().value() == 404) {
                throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Tool is not managed by this Gateway");
            }
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Gateway did not confirm operation");
        } catch (RestClientException ignored) {
            // 连接失败与空响应都视为未确认。
        }
        throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Gateway unavailable");
    }

    record Server(String id, String namespace, String name, String protocol, String description, String version) {}
    record Tool(String name, String description, boolean enabled, JsonNode gateway,
                JsonNode inputSchema, JsonNode outputSchema) {}
    record Lifecycle(Boolean enabled) {}
}
