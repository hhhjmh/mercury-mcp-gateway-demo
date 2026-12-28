package demo.mercury.admin;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/** 管理端直接复用 Gateway 已校验的 Nacos 目录，离线不删除已有授权。 */
@Component
class DirectoryClient {
    private final RestClient client;
    private final AssetScope scope;

    DirectoryClient(@Value("${mercury.admin.gateway-url}") String url,
                    @Value("${mercury.admin.gateway-key}") String key, AssetScope scope) {
        this.scope = scope;
        var factory = new SimpleClientHttpRequestFactory() {
            @Override
            protected void prepareConnection(java.net.HttpURLConnection c, String method) throws java.io.IOException {
                super.prepareConnection(c, method);
                c.setInstanceFollowRedirects(false);
            }
        };
        factory.setConnectTimeout(1000);
        factory.setReadTimeout(3000);
        client = RestClient.builder().requestFactory(factory).baseUrl(url)
                .defaultHeader("X-Mercury-Catalog-Key", key).build();
    }

    JsonNode status() {
        var s = get("permission-status");
        if (!"ADMIN".equals(s.path("mode").asText()) ||
                !scope.environment().equals(s.path("environment").asText()) ||
                !scope.namespace().equals(s.path("namespace").asText())) {
            throw new IllegalArgumentException("WRONG_GATEWAY");
        }
        return s;
    }

    JsonNode tools() {
        status();
        var tools = get("tools");
        if (!tools.isArray()) throw new IllegalArgumentException("INVALID_DIRECTORY");
        return tools;
    }

    private JsonNode get(String path) {
        return client.get().uri("/admin/mcp/" + path).retrieve().body(JsonNode.class);
    }
}
