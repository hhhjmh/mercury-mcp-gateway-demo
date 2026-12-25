package demo.mercury.admin;

import java.util.ArrayList;
import java.util.List;
import com.fasterxml.jackson.databind.JsonNode;
import demo.mercury.permission.ToolAsset;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.*;
import org.springframework.web.server.ResponseStatusException;

@org.springframework.stereotype.Component
class DirectoryClient {
    private static final String GATEWAY_TOOLS = "/admin/mcp/tools";
    private static final int PAGE_SIZE = 100;
    private final RestClient nacos;
    private final RestClient gateway;
    private final String namespace;
    private final AssetScope scope;

    DirectoryClient(@Value("${mercury.admin.nacos-url}") String nacosUrl,
            @Value("${mercury.admin.nacos-namespace}") String namespace,
            @Value("${mercury.admin.gateway-url}") String gatewayUrl,
            @Value("${mercury.admin.gateway-key}") String gatewayKey, AssetScope scope) {
        this.scope = scope;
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
                .defaultHeader("X-Mercury-Catalog-Key", gatewayKey).build();
    }

    record Server(String id, String name, List<Tool> tools, String protocol, String description, String version) {}
    record Tool(ToolAsset asset, String description, String inputSchema, String outputSchema) {}

    List<Server> scan() {
        var names = new java.util.HashSet<String>();
        var ids = new java.util.HashSet<String>();
        List<Server> result = new ArrayList<>();
        int pages;
        int page = 1;
        do {
            final int number = page;
            var data = nacosData(nacos.get().uri(uri -> uri.path("/nacos/v3/admin/ai/mcp/list")
                    .queryParam("namespaceId", namespace).queryParam("pageNo", number)
                    .queryParam("pageSize", PAGE_SIZE).build()));
            if (!data.path("pageItems").isArray() || !data.path("pagesAvailable").canConvertToInt()) {
                throw new ResponseStatusException(HttpStatus.BAD_GATEWAY);
            }
            for (var entry : data.path("pageItems")) {
                String id = entry.path("id").asText("");
                String name = entry.path("name").asText("");
                if (id.isBlank() || !ids.add(id) || !names.add(name)) throw new IllegalArgumentException("CONFLICT");
                scope.asset(name, "check");
                var detail = server(id);
                if (!name.equals(detail.path("name").asText()) || !namespace.equals(detail.path("namespaceId").asText())) {
                    throw new IllegalArgumentException("INVALID_TARGET");
                }
                var spec = detail.path("toolSpec");
                var tools = new ArrayList<Tool>();
                var unique = new java.util.HashSet<String>();
                for (var item : spec.path("tools")) {
                    String tool = item.path("name").asText("");
                    if (!unique.add(tool) || !item.path("inputSchema").isObject()) throw new IllegalArgumentException();
                    var output = spec.path("toolsMeta").path(tool).path("invokeContext").path("mercury.outputSchema");
                    tools.add(new Tool(scope.asset(name, tool), item.path("description").asText(""),
                            item.path("inputSchema").toString(), output.isTextual() ? output.asText()
                                    : item.hasNonNull("outputSchema") ? item.get("outputSchema").toString() : null));
                }
                result.add(new Server(id, name, tools,
                        entry.path("protocol").asText(), entry.path("description").asText(),
                        entry.path("versionDetail").path("version").asText()));
            }
            pages = data.path("pagesAvailable").asInt();
        } while (++page <= pages);
        return result;
    }

    JsonNode audit(demo.mercury.permission.AuditQuery.Calls query) {
        return gatewayBody(gateway.post().uri("/admin/mcp/audits/query").body(query));
    }

    JsonNode journal() {
        return gatewayBody(gateway.get().uri("/admin/mcp/audits/status"));
    }

    JsonNode status() {
        return gatewayBody(gateway.get().uri("/admin/mcp/permission-status"));
    }

    boolean matches(JsonNode status) {
        return namespace.equals(status.path("namespace").asText())
                && scope.environment().equals(status.path("environment").asText());
    }

    String state(PermissionStore.PublicationStatus current, JsonNode gateway) {
        String sync = gateway.path("syncResult").asText();
        if (!gateway.hasNonNull("mode")) return "GATEWAY_DOWN";
        if (!"ADMIN".equals(gateway.path("mode").asText())) return "NOT_APPLICABLE";
        if (!matches(gateway)) return "FAILED";
        if ("EXPIRED".equals(sync) || "POLICY_EXPIRED".equals(sync)) return "EXPIRED";
        if ("ADMIN_UNAVAILABLE".equals(sync) || sync.startsWith("ADMIN_HTTP_5")) return "UNAVAILABLE";
        if ("WAITING".equals(sync) || "ADMIN_POLICY_NOT_PUBLISHED".equals(sync)) return "WAITING";
        if (!"IN_SYNC".equals(sync) || gateway.hasNonNull("lastFailure")) return "FAILED";
        long version = gateway.path("loadedVersion").isIntegralNumber() ? gateway.path("loadedVersion").asLong() : -1;
        if (version < 0) return "FAILED";
        if (version < current.version()) return "WAITING";
        if (version == 0 || version != current.version() || !current.tag().equals(gateway.path("validator").asText())
                || !gateway.path("effective").isBoolean() || !gateway.path("effective").asBoolean() || !gateway.hasNonNull("confirmedAt")
                || !gateway.hasNonNull("validUntil")) return "FAILED";
        try {
            var now = java.time.Instant.now();
            var confirmed = java.time.Instant.parse(gateway.path("confirmedAt").asText());
            var deadline = java.time.Instant.parse(gateway.path("validUntil").asText());
            if (confirmed.isAfter(now) || confirmed.isBefore(current.publishedAt())
                    || !current.publishedAt().equals(java.time.Instant.parse(gateway.path("publishedAt").asText()))) {
                return "FAILED";
            }
            return now.isBefore(deadline) ? "EFFECTIVE" : "EXPIRED";
        } catch (java.time.DateTimeException malformed) {
            return "FAILED";
        }
    }

    void confirmRevocation(PermissionStore.PublicationStatus publication) {
        String result;
        try {
            result = state(publication, status());
        } catch (ResponseStatusException unavailable) {
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "REVOCATION_GATEWAY_DOWN");
        }
        if (!"EFFECTIVE".equals(result)) throw PermissionStore.conflict("REVOCATION_" + result);
    }

    void requireOnline() {
        var status = status();
        if (!matches(status) || !"ADMIN".equals(status.path("mode").asText())) {
            throw PermissionStore.conflict("MODE_OR_SCOPE");
        }
    }

    java.util.Map<ToolAsset, JsonNode> live() {
        var result = new java.util.HashMap<ToolAsset, JsonNode>();
        try {
            for (var item : gatewayBody(gateway.get().uri(GATEWAY_TOOLS))) {
                var asset = item.path("asset");
                if (matches(asset)) result.put(scope.asset(asset.path("serverId").asText(),
                        asset.path("originalToolName").asText()), item);
            }
        } catch (ResponseStatusException ignored) {
            // An unavailable live view must not erase stored definitions.
        }
        return result;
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

}
