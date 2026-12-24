package demo.mercury.gateway;

import java.net.URI;

import demo.mercury.permission.PermissionConfig;
import demo.mercury.permission.PermissionConfigDocument;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/** 只读取已发布快照，激活和回退由 PermissionPolicy 处理。 */
final class AdminPermissionProvider implements PermissionProvider {
    private final RestClient client;
    private final URI endpoint;
    private final String key;
    private String tag;
    private PermissionConfig cached;

    AdminPermissionProvider(String url, String key) {
        URI base = URI.create(url);
        if (!("http".equals(base.getScheme()) || "https".equals(base.getScheme()))
                || base.getHost() == null || base.getUserInfo() != null || base.getQuery() != null
                || base.getFragment() != null || key.isBlank()) {
            throw new IllegalArgumentException("ADMIN requires an HTTP(S) base URL and a policy pull key");
        }
        endpoint = base.resolve("/internal/permissions/current");
        this.key = key;
        var requests = new SimpleClientHttpRequestFactory() {
            @Override
            protected void prepareConnection(java.net.HttpURLConnection connection, String method)
                    throws java.io.IOException {
                super.prepareConnection(connection, method);
                connection.setInstanceFollowRedirects(false);
            }
        };
        requests.setConnectTimeout(1000);
        requests.setReadTimeout(1000);
        client = RestClient.builder().requestFactory(requests).build();
    }

    @Override
    public synchronized String validator() { return tag; }

    @Override
    public synchronized PermissionConfig load() {
        try {
            return client.get().uri(endpoint).headers(headers -> {
                        headers.setBearerAuth(key);
                        headers.setCacheControl("no-cache");
                        if (tag != null) headers.setIfNoneMatch(tag);
                    })
                    .exchange((request, response) -> {
                        String returned = response.getHeaders().getETag();
                        if (response.getStatusCode().value() == 304) {
                            if (cached == null || tag == null || !tag.equals(returned)) {
                                tag = null;
                                throw new IllegalArgumentException("INVALID_SOURCE_CONFIRMATION");
                            }
                            return cached;
                        }
                        if (response.getStatusCode().value() == 404) {
                            throw new IllegalArgumentException("ADMIN_POLICY_NOT_PUBLISHED");
                        }
                        if (response.getStatusCode().value() != 200) {
                            throw new IllegalArgumentException("ADMIN_HTTP_" + response.getStatusCode().value());
                        }
                        byte[] bytes = response.getBody().readNBytes(PermissionConfigDocument.MAX_BYTES + 1);
                        if (returned != null && !returned.equals(PermissionConfigDocument.entityTag(bytes))) {
                            throw new IllegalArgumentException("INVALID_SOURCE_CONFIRMATION");
                        }
                        var parsed = PermissionConfigDocument.fromJson(new java.io.ByteArrayInputStream(bytes));
                        cached = parsed;
                        tag = returned;
                        return parsed;
                    });
        } catch (RestClientException exception) {
            throw new IllegalArgumentException("ADMIN_UNAVAILABLE");
        }
    }
}
